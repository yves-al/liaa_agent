"""Lets promptfoo talk to the real watchmode agent, with Watchmode's data and today's date fixed.

Only two things are replaced: Watchmode's server, by the games recorded in watchmode_events.json,
and the clock. Otherwise "10 days ago" would mean another day tomorrow, and the free plan's sample
games would change, so the right answers would too.
"""

import json
import os
import sys
from datetime import date, datetime
from pathlib import Path

import httpx2

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault('WATCHMODE_API_KEY', 'not-used')

from agents import agent as agent_module  # noqa: E402
from tools import tools as tools_module  # noqa: E402
from tools import watchmode as watchmode_module  # noqa: E402

NOW = None  # set by call_api: 6 PM ET on the test case's `today`
EVENTS = json.loads((ROOT / 'evals' / 'watchmode_events.json').read_text())


class FixedDatetime(datetime):
    @classmethod
    def now(cls, tz=None):
        return NOW.astimezone(tz)


class FixedDate(date):
    @classmethod
    def today(cls):
        return NOW.date()


def fake_watchmode(request: httpx2.Request) -> httpx2.Response:
    """Answers like Watchmode's free plan. Compared with the real API on 25 searches in December 2026."""
    if request.url.path.endswith('/live-coverage'):
        return httpx2.Response(200, json={'access_level': 'free'})
    params = request.url.params
    first, last = (_as_time(params[key]) for key in ('date_from', 'date_to'))
    events = [event for event in EVENTS if first <= datetime.fromisoformat(event['start_time']) < last]
    if 'league_ids' in params:
        events = [e for e in events if e['league'] and str(e['league']['id']) == params['league_ids']]
    if 'search' in params:
        text = params['search'].lower()
        events = [e for e in events if text in e['name'].lower() or text in (e['league'] or {}).get('name', '').lower()]
    if 'event_ids' in params:
        events = [e for e in events if str(e['id']) == params['event_ids']]
    # All recorded games are over, but some test cases take place before them.
    events = [e if datetime.fromisoformat(e['start_time']) < NOW else {**e, 'status': 'scheduled'} for e in events]
    return httpx2.Response(200, json={'events': events, 'total_pages': 1})


def _as_time(text: str) -> datetime:
    time = datetime.fromisoformat(text)
    return time if time.tzinfo else time.replace(tzinfo=tools_module.EASTERN)


agent_module.datetime = tools_module.datetime = FixedDatetime
watchmode_module.date = FixedDate
RealClient = watchmode_module.WatchmodeClient
tools_module.WatchmodeClient = lambda: RealClient(httpx2.MockTransport(fake_watchmode), min_interval=0)


def call_api(prompt: str, options: dict, context: dict) -> dict:
    """Have one conversation: each line of the prompt is one message from the user."""
    global NOW
    NOW = datetime.fromisoformat(f"{context['vars']['today']}T18:00").replace(tzinfo=tools_module.EASTERN)
    try:
        agent = agent_module.create_agent('watchmode', model=options['config']['model'])
        answers = [agent.ask(question) for question in prompt.strip().splitlines()]
    except Exception as e:
        return {'error': f'{type(e).__name__}: {e}'}
    return {
        'output': answers[-1],
        'tokenUsage': {'total': agent.tokens},
        'metadata': {'answers': answers, 'tool_calls': agent.tool_calls, 'tool_results': _tool_results(agent)},
    }


def _tool_results(agent) -> list[dict]:
    """Every tool the agent called, with what it got back."""
    names = {m.call_id: m.name for m in agent.messages if getattr(m, 'type', None) == 'function_call'}
    return [
        {'tool': names[m['call_id']], 'result': json.loads(m['output'])}
        for m in agent.messages if isinstance(m, dict) and m.get('type') == 'function_call_output'
    ]
