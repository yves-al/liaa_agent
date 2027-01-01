"""The tools the model can call.

Every tool returns a dict, which the model sees as JSON. Raising ValueError tells the model what
it did wrong, so it can fix the call or ask the user. A result with needs_web_search makes the
agent search the web next (see agent.py).
"""

from datetime import date, datetime, timedelta

import httpx2

from tools import schedule
from tools.dma import Market, find_user_market
from tools.schedule import COLLEGE_BASKETBALL, EASTERN, LEAGUES, format_time
from tools.viewing_options import get_options
from tools.watchmode import WatchmodeClient, WatchmodeError

MAX_GAMES_LISTED = 100

# Extra advice for the web search on how to watch a league's games.
WATCH_TIPS = {
    'NFL': 'Also check NFL+ (phones and tablets only). Sunday afternoon games on CBS and FOX are often shown '
           "only in some markets: check the coverage map, and if you can't confirm the user's market, say so.",
    'NBA': "Also check NBA League Pass (blacked out in both teams' local markets).",
    'WNBA': "Also check WNBA League Pass (blacked out in both teams' local markets).",
    'NHL': "Also check ESPN+ (blacked out in both teams' local markets).",
    'MLB': "Also check MLB.TV (blacked out in both teams' local markets).",
    'MLS': 'Also check Apple TV.',
    'NWSL': 'Also check NWSL+.',
}


class WatchmodeTools:
    """Schedules and viewing options from Watchmode."""

    def __init__(self, client: WatchmodeClient | None = None):
        self.client = client or WatchmodeClient()
        self.watchmode_ids = set()  # every game found so far; models sometimes make up an id

    def search_games(self, league=None, teams=None, start_date=None, end_date=None,
                     days_from_today=None, end_days_from_today=None) -> dict:
        league = _us_league(league)
        start_date = _from_today(days_from_today, start_date)
        end_date = _from_today(end_days_from_today, end_date)
        first, last = _dates(start_date, end_date, default_days=7)
        events = self.client.search_events(first, last, league, teams or [])
        dates = f'{first:%A %Y-%m-%d} to {last:%A %Y-%m-%d}'  # with weekdays, so the model can spot a wrong date
        if not events and self.client.is_free_plan:
            # An empty list would make the model say that no games are scheduled.
            return {
                'dates': dates,
                'status': 'NO_DATA',
                'meaning': 'This Watchmode plan only includes about 25 sample games, so it is unknown whether any games '
                           'are scheduled.',
            }
        self.watchmode_ids.update(event['id'] for event in events)
        result = {
            'dates': dates,
            'games': [_summary(event) for event in sorted(events, key=lambda e: e['start_time'])],
            'how_to_watch': 'Not listed here. Only get_viewing_options has it, also for finished games.',
        }
        if self.client.is_free_plan:
            result['note'] = 'This list may be missing games. Say so when you list games.'
        return result

    def get_viewing_options(self, game_id, location, market=None, state=None) -> dict:
        if game_id not in self.watchmode_ids:
            raise ValueError('Unknown game_id. Only use one that search_games returned.')
        tv_market = find_user_market(location, market, state)
        event = self.client.get_event(game_id)
        return {'game': _summary(event), **get_options(event, tv_market), **_market_note(location, tv_market)}


class HybridTools(WatchmodeTools):
    """Schedules from ESPN. Viewing options from Watchmode if it has the game, otherwise the web."""

    def __init__(self, client: WatchmodeClient | None = None):
        super().__init__(client)
        self.espn_games = {}  # every game found so far, by id

    def search_games(self, league=None, teams=None, start_date=None, end_date=None,
                     days_from_today=None, end_days_from_today=None) -> dict:
        league = _us_league(league)
        start_date = _from_today(days_from_today, start_date)
        end_date = _from_today(end_days_from_today, end_date)
        leagues = [league] if league else [x for x in LEAGUES if teams or x not in COLLEGE_BASKETBALL]
        # College basketball has to be fetched day by day, so it can't cover long ranges.
        max_days = 31 if set(leagues) & set(COLLEGE_BASKETBALL) else 366
        finding_next_game = teams and not start_date and not end_date
        first, last = _dates(start_date, end_date, default_days=min(200, max_days) if teams else 7)
        if (last - first).days >= max_days:
            raise ValueError(f'Search at most {max_days} days at a time.')

        try:
            games = schedule.get_games(leagues, first, last, teams or [])
        except httpx2.HTTPError:
            result = super().search_games(league, teams, start_date, end_date)
            if not result.get('games') or self.client.is_free_plan:  # the free plan misses most games
                result['needs_web_search'] = True
            return result
        self.espn_games.update({game['game_id']: game for game in games})

        listed = games[:5 if finding_next_game else MAX_GAMES_LISTED]
        notes = []
        if len(games) > len(listed):
            notes.append(f'Only the first {len(listed)} of {len(games)} games are listed.')
        if teams and not games and not finding_next_game:
            notes.append('Nothing on these dates. Check that you used official nicknames, not short forms. If they asked about a game that should exist, search a week '
                         'either side. To find the next game, search without dates.')
        if teams and games:
            notes.append('The channels are incomplete. If they asked how to watch, call get_viewing_options next.')
        if not league and not teams:
            notes.append('College basketball is not included. Say so; search NCAAM or NCAAW to list it.')
        return {'dates': f'{first} to {last}', 'games': [_public(game) for game in listed], 'notes': notes}

    def get_viewing_options(self, game_id, location, market=None, state=None) -> dict:
        if game_id not in self.espn_games:
            return super().get_viewing_options(game_id, location, market, state)
        game = self.espn_games[game_id]
        tv_market = find_user_market(location, market, state)
        event = self._find_on_watchmode(game)
        if event:
            return {'game': _summary(event), **get_options(event, tv_market), **_market_note(location, tv_market)}
        return {
            'game': _public(game),
            'tv_market': tv_market.name,
            **_market_note(location, tv_market),
            'tip': WATCH_TIPS.get(game['league']),
            'needs_web_search': True,
        }

    def _find_on_watchmode(self, game: dict) -> dict | None:
        day = game['time'].date()
        try:
            for event in self.client.search_events(day, day, game['league'], []):
                # Both sources write names as "Away Team at Home Team".
                if event['name'].lower() == game['name'].lower():
                    return self.client.get_event(event['id'])
        except WatchmodeError:
            pass  # the web can still answer
        return None


def lookup_tv_market(location, market=None, state=None) -> dict:
    return {'tv_market': find_user_market(location, market, state).name, 'needs_web_search': True}


def _us_league(league: str | None) -> str | None:
    if league and league.upper() not in LEAGUES:
        raise ValueError(f'"{league}" is not covered. If they asked about it, say that you only cover these US '
                         f'leagues: {", ".join(LEAGUES)}. If not, use one of these, or null for all of them.')
    return league.upper() if league else None


def _from_today(days: int | None, day: str | None) -> str | None:
    """The date that many days from today, so that the model doesn't have to count. `day` if there is no number."""
    if days is None:
        return day
    counted = (datetime.now(EASTERN).date() + timedelta(days=days)).isoformat()
    if day and day != counted:
        raise ValueError(f'{days} days from today is {counted}, not {day}. Give only the one that the user gave.')
    return counted


def _dates(start_date: str | None, end_date: str | None, default_days: int) -> tuple[date, date]:
    first = date.fromisoformat(start_date) if start_date else datetime.now(EASTERN).date()
    if end_date:
        last = date.fromisoformat(end_date)
    else:
        last = first if start_date else first + timedelta(days=default_days - 1)
    if last < first:
        raise ValueError('end_date is before start_date.')
    return first, last


def _public(game: dict) -> dict:
    """An ESPN game without the fields that only our code needs."""
    return {key: value for key, value in game.items() if key not in ('time', 'search_text')}


def _market_note(location: str, market: Market) -> dict:
    if any(character.isdigit() for character in location):
        return {}  # a ZIP code is in exactly one market, so nothing was assumed
    return {'note': f'Tell the user that you used the {market.name.title()} TV market.'}


def _summary(event: dict) -> dict:
    """The main facts of a Watchmode event."""
    summary = {
        'game_id': event['id'],
        'name': event['name'],
        'league': event['league']['name'] if event['league'] else None,
        'start': format_time(datetime.fromisoformat(event['start_time'])),
        'status': event['status'],
        'venue': event['venue'],
    }
    if event['status'] == 'final':
        # Without this, models make up a winner.
        summary['score'] = 'Not in this data. Say that you do not have the result; never say who won.'
    return summary


# --- Descriptions of the tools for the model

def _describe(name: str, description: str, **parameters: tuple) -> dict:
    """Build a tool definition. Each parameter is (type, description), and any can be null."""
    properties = {}
    for parameter, (kind, text) in parameters.items():
        properties[parameter] = {'type': [kind, 'null'], 'description': text}
        if kind == 'array':
            properties[parameter]['items'] = {'type': 'string'}
    return {
        'type': 'function', 'name': name, 'description': description, 'strict': True,
        'parameters': {
            'type': 'object', 'properties': properties, 'required': list(properties), 'additionalProperties': False,
        },
    }


LOCATION = {
    'location': ('string', "The user's ZIP code or city, exactly as they wrote it."),
    'market': ('string', 'Null for a ZIP code. For a city, the main city of its TV market, e.g. "Chicago" for '
                         'Elgin, Illinois.'),
    'state': ('string', 'Null for a ZIP code. For a city, its state, e.g. "OR". If they only named the city, work '
                        'it out from the conversation or take the best-known city.'),
}

SEARCH_GAMES = _describe(
    'search_games',
    "Find games. Leave out the dates to find a team's next games, or all games in the next 7 days.",
    league=('string', f'One of {", ".join(LEAGUES)}, or null if they named none.'),
    teams=('array', 'Official team nicknames, e.g. "Cavaliers", not "Cavs". Two teams finds games between them. '
                    'A single city, e.g. "Chicago", finds its teams and games played there.'),
    start_date=('string', 'YYYY-MM-DD, in US Eastern time. For one day, set only this. If they gave no year, '
                           'use the date nearest to today.'),
    end_date=('string', 'YYYY-MM-DD, inclusive.'),
    days_from_today=('integer', 'Use this instead of start_date when they count from today, past or future, so that you '
                                'never count days yourself: -10 for "10 days ago", 21 for "in 3 weeks". Null otherwise.'),
    end_days_from_today=('integer', 'The same for the end of a period. "The next 10 days" is 0 to 10, "the last two '
                                    'weeks" is -14 to 0. Null for a single day.'),
)
GET_VIEWING_OPTIONS = _describe(
    'get_viewing_options',
    "Get the TV channels and streaming services for one game in the user's TV market.",
    game_id=('integer', 'The game_id from search_games.'),
    **LOCATION,
)
LOOKUP_TV_MARKET = _describe(
    'lookup_tv_market',
    "Get the user's TV market, which decides their local channels and blackouts. Only for how to watch a game.",
    **LOCATION,
)
WEB_SEARCH = {
    'type': 'web_search',  # run by OpenAI
    'user_location': {'type': 'approximate', 'country': 'US', 'timezone': 'America/New_York'},
}
