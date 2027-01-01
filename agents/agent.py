"""The agent: a loop that lets the model call tools until it can answer."""

import json
import logging
import re
from collections.abc import Callable
from datetime import date, datetime, timedelta

from agents import prompts
from llm.client import DEFAULT_MODEL, call_llm
from tools import tools
from tools.schedule import EASTERN
from tools.watchmode import WatchmodeError

logger = logging.getLogger(__name__)

AGENT_NAMES = ('hybrid', 'watchmode', 'web')
MAX_STEPS = 8


class Agent:
    """One conversation with a user."""

    def __init__(self, prompt: str, tools: dict[Callable | None, dict], zip_code: str | None, model: str):
        self.prompt = prompt
        self.tool_definitions = list(tools.values())
        self.functions = {definition['name']: f for f, definition in tools.items() if f}
        self.location = zip_code  # updated when the user gives another one
        self.model = model
        self.messages = []
        self.tool_calls = []  # a log of every call, for --verbose and compare.py
        self.tokens = 0

    def ask(self, question: str) -> str:
        # Work on a copy, so that a failed question leaves the conversation as it was.
        messages = [*self.messages, {'role': 'user', 'content': question}]
        tool_choice = 'auto'
        for step in range(1, MAX_STEPS + 1):
            response = call_llm(
                self._instructions(), messages, self.tool_definitions, self.model,
                tool_choice='none' if step == MAX_STEPS else tool_choice,  # on the last step it has to answer
            )
            self.tokens += response.usage.total_tokens
            messages += response.output
            self._log_web_searches(response)

            calls = [item for item in response.output if item.type == 'function_call']
            if not calls:
                break
            tool_choice = 'auto'
            for call in calls:
                result = self._run_tool(call.name, call.arguments, messages)
                if result.pop('needs_web_search', False):
                    # Without this, models often stop at the first channel they know of.
                    tool_choice = {'type': 'web_search'}
                messages.append({'type': 'function_call_output', 'call_id': call.call_id, 'output': json.dumps(result)})

        self.messages = messages
        return _final_text(response) or 'Sorry, I could not find an answer. Please try again.'

    def _instructions(self) -> str:
        now = datetime.now(EASTERN)
        return self.prompt.format(
            now=now.strftime('%A, %B %d, %Y, %I:%M %p ET'),
            weekend=weekend_of(now.date()),
            calendar=days_around(now.date()),
            location=self.location or 'not given yet. If they ask how to watch a game, ask for their ZIP code or city',
        )

    def _run_tool(self, name: str, arguments: str, messages: list) -> dict:
        self._log(f'{name}({arguments})')
        try:
            # Some models write "null" instead of null.
            arguments = {k: None if v == 'null' else v for k, v in json.loads(arguments).items()}
            if 'location' in arguments:
                self._check_location(arguments['location'], messages)
            result = self.functions[name](**arguments)
            result.update(self._check_year(arguments.get('start_date'), messages))
            if 'location' in arguments:
                self.location = arguments['location']  # it worked, so remember it for the next questions
            return result
        except (ValueError, WatchmodeError) as e:
            logger.info('%s failed: %s', name, e)
            return {'error': str(e)}

    def _check_location(self, location: str | None, messages: list) -> None:
        """Models sometimes make up a location, which would give channels for the wrong place."""
        city_or_zip = (location or '').split(',')[0].strip().lower()
        if not city_or_zip or city_or_zip not in f'{self.location} {_user_text(messages)}'.lower():
            raise ValueError("This is not a location the user gave. If they gave one, call this again with it, exactly "
                             'as they wrote it. If not, ask for their ZIP code or city.')

    def _check_year(self, start_date: str | None, messages: list) -> dict:
        """Models sometimes pick a wrong year when the user gave none, and then find no games."""
        today = datetime.now(EASTERN).date()
        if not start_date or abs((date.fromisoformat(start_date) - today).days) <= 183:
            return {}
        if start_date[:4] in _user_text(messages):
            return {}
        return {'check_the_year': f"Today is {today}, and the user didn't say {start_date[:4]}. Unless they meant that "
                                  'year, search again with the same date nearest to today.'}

    def _log_web_searches(self, response) -> None:
        for item in response.output:
            if item.type == 'web_search_call':
                self._log(f"web_search({getattr(item.action, 'query', None) or ''})")

    def _log(self, call: str) -> None:
        self.tool_calls.append(call)
        logger.info(call)


def create_agent(name: str, zip_code: str | None = None, model: str = DEFAULT_MODEL) -> Agent:
    if name == 'web':
        prompt = prompts.WEB_AGENT
        agent_tools = {None: tools.WEB_SEARCH, tools.lookup_tv_market: tools.LOOKUP_TV_MARKET}
    elif name == 'watchmode':
        watchmode = tools.WatchmodeTools()
        prompt = prompts.WATCHMODE_AGENT
        agent_tools = {
            watchmode.search_games: tools.SEARCH_GAMES,
            watchmode.get_viewing_options: tools.GET_VIEWING_OPTIONS,
        }
    elif name == 'hybrid':
        hybrid = tools.HybridTools()
        prompt = prompts.HYBRID_AGENT
        agent_tools = {
            hybrid.search_games: tools.SEARCH_GAMES,
            hybrid.get_viewing_options: tools.GET_VIEWING_OPTIONS,
            None: tools.WEB_SEARCH,  # OpenAI runs this one, so there is no function
        }
    else:
        raise ValueError(f'Unknown agent "{name}". Choose from {", ".join(AGENT_NAMES)}.')
    return Agent(prompt, agent_tools, zip_code, model)


def weekend_of(today: date) -> str:
    """This weekend's dates. Models get this wrong on their own."""
    sunday = today + timedelta(days=6 - today.weekday())
    friday = sunday - timedelta(days=2)
    return f'{max(today, friday)} to {sunday}'


def days_around(today: date) -> str:
    """The dates from a week ago to a week ahead. Models get weekdays wrong on their own."""
    def dates(first, last):
        return ', '.join(f'{today + timedelta(days=n):%A %Y-%m-%d}' for n in range(first, last + 1))
    return f'Last 7 days: {dates(-7, -1)}. Today: {dates(0, 0)}. Next 7 days: {dates(1, 7)}'


def _user_text(messages: list) -> str:
    return ' '.join(m['content'] for m in messages if isinstance(m, dict) and m.get('role') == 'user')


def _final_text(response) -> str:
    """The last message. Models sometimes write drafts before it, between web searches."""
    messages = [item for item in response.output if item.type == 'message']
    if not messages:
        return ''
    text = ''.join(getattr(part, 'text', '') for part in messages[-1].content)
    # Remove citation codes that sometimes leak into the text, e.g. "citeturn0search0".
    return re.sub(r'[\ue000-\uf8ff]*cite([\ue000-\uf8ff]*turn\d+[a-z]+\d+)+[\ue000-\uf8ff]*', '', text).strip()
