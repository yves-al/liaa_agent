"""Game schedules from ESPN's public scoreboard feed.

The feed is free and needs no key, but it is undocumented: ESPN can change or block it.
"""

import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx2

SCOREBOARD_URL = 'https://site.api.espn.com/apis/site/v2/sports/{path}/scoreboard'
EASTERN = ZoneInfo('America/New_York')

# League -> (ESPN path, ESPN group). College needs a group to include every Division I game.
LEAGUES = {
    'NFL': ('football/nfl', None),
    'NBA': ('basketball/nba', None),
    'WNBA': ('basketball/wnba', None),
    'NHL': ('hockey/nhl', None),
    'MLB': ('baseball/mlb', None),
    'MLS': ('soccer/usa.1', None),
    'NWSL': ('soccer/usa.nwsl', None),
    'NCAAF': ('football/college-football', 80),
    'NCAAM': ('basketball/mens-college-basketball', 50),
    'NCAAW': ('basketball/womens-college-basketball', 50),
}
# Up to 100 or more games a day: too many to list with other leagues, or to fetch by month.
COLLEGE_BASKETBALL = ('NCAAM', 'NCAAW')

http = httpx2.Client(timeout=15, transport=httpx2.HTTPTransport(retries=2))


def format_time(time: datetime) -> str:
    return time.astimezone(EASTERN).strftime('%a %b %d %Y, %I:%M %p ET')


def get_games(leagues: list[str], first: date, last: date, teams: list[str]) -> list[dict]:
    """Games from first to last (Eastern dates) that involve every one of `teams`.

    A team can be a name, nickname or city. Raises httpx2.HTTPError if the feed fails.
    """
    days = [first + timedelta(days=n) for n in range((last - first).days + 1)]
    requests = []
    for league in leagues:
        # The feed takes a day (20261231) or a month (202612). Months are faster for long ranges.
        by_month = len(days) > 7 and league not in COLLEGE_BASKETBALL
        periods = {day.strftime('%Y%m' if by_month else '%Y%m%d') for day in days}
        requests += [(league, period) for period in periods]

    with ThreadPoolExecutor(8) as pool:
        batches = pool.map(lambda request: _fetch(*request), requests)
        games = [_read_game(league, event) for (league, _), events in zip(requests, batches) for event in events]

    return sorted(
        (g for g in games if first <= g['time'].date() <= last and _involves(g, teams)),
        key=lambda g: g['time'],
    )


def _fetch(league: str, period: str) -> list[dict]:
    path, group = LEAGUES[league]
    params = {'dates': period, 'limit': 1000}
    if group:
        params['groups'] = group
    response = http.get(SCOREBOARD_URL.format(path=path), params=params)
    response.raise_for_status()
    return response.json()['events']


def _read_game(league: str, event: dict) -> dict:
    details = event['competitions'][0]
    venue = details.get('venue') or {}
    teams = [side['team'] for side in details['competitors']]
    time = datetime.fromisoformat(event['date']).astimezone(EASTERN)

    channels = {}  # "national", "home" or "away" -> channel names
    for broadcast in details.get('broadcasts', []):
        channels.setdefault(broadcast.get('market') or 'national', []).extend(broadcast['names'])

    game = {
        'game_id': int(event['id']),
        'league': league,
        'name': event['name'],
        'time': time,
        'start': format_time(time) if details.get('timeValid', True) else f'{time:%B %Y}, exact time not set yet',
        'status': event['status']['type']['description'],
        'venue': venue.get('fullName'),
        'channels': channels,
        # Everything a user might call this game by, for _involves().
        'search_text': ' | '.join(
            [team.get(key) or '' for team in teams for key in ('displayName', 'shortDisplayName', 'abbreviation', 'location')]
            + [(venue.get('address') or {}).get('city') or '']
        ).lower(),
    }
    if (event.get('season') or {}).get('slug') == 'preseason':
        game['preseason'] = True
    if event['status']['type'].get('completed'):
        game['final_score'] = ', '.join(f"{s['team']['displayName']} {s.get('score')}" for s in details['competitors'])
    return game


def _involves(game: dict, teams: list[str]) -> bool:
    return all(re.search(rf'\b{re.escape(team.lower())}\b', game['search_text']) for team in teams)
