"""Client for the Watchmode live sports API. Docs: https://api.watchmode.com/docs"""

import os
import time
from datetime import date, datetime, timedelta
from functools import cached_property

import httpx2
from dotenv import load_dotenv

from tools.schedule import EASTERN

load_dotenv()

WATCHMODE_API_ENDPOINT = 'https://api.watchmode.com/v1'
MAX_PAGES = 10

# From /live-leagues, which costs a credit each time.
LEAGUE_IDS = {
    'NFL': 465, 'NBA': 1, 'WNBA': 195, 'NHL': 190, 'MLB': 6, 'MLS': 470, 'NWSL': 55115,
    'NCAAF': 471, 'NCAAM': 472, 'NCAAW': 473,
}


class WatchmodeError(Exception):
    pass


class WatchmodeClient:

    def __init__(
        self,
        transport: httpx2.BaseTransport | None = None,
        timeout: float = 15.0,
        max_retries: int = 2,
        min_interval: float = 0.5,  # seconds between requests: the free plan allows 120 per minute
    ):
        api_key = os.getenv('WATCHMODE_API_KEY')
        if not api_key:
            raise WatchmodeError('WATCHMODE_API_KEY is not set. Add it to the .env file.')
        self._http = httpx2.Client(
            base_url=WATCHMODE_API_ENDPOINT, headers={'X-API-Key': api_key}, timeout=timeout, transport=transport)
        self._max_retries = max_retries
        self._min_interval = min_interval
        self._next_request = 0.0
        self.credits_used = 0

    def get_json(self, path: str, **params) -> dict:
        for _ in range(self._max_retries + 1):
            time.sleep(max(0, self._next_request - time.monotonic()))
            self._next_request = time.monotonic() + self._min_interval
            try:
                response = self._http.get(path, params=params)
            except httpx2.TransportError as e:
                error = type(e).__name__
                continue
            self.credits_used += int(response.headers.get('X-Watchmode-Request-Cost') or 0)
            if response.is_success:
                return response.json()
            error = f'{response.status_code} {response.text[:300]}'
            if response.status_code < 500:
                break  # our request is the problem, so trying again won't help
        raise WatchmodeError(f'Watchmode request failed: {error}')

    @cached_property
    def is_free_plan(self) -> bool:
        return self.get_json('/live-coverage')['access_level'] == 'free'  # costs no credits

    def search_events(self, first: date, last: date, league: str | None, teams: list[str]) -> list[dict]:
        """Games from first to last (Eastern dates) in one US league or all of them, involving every one of `teams`."""
        filters = {}
        if league:
            filters['league_ids'] = LEAGUE_IDS[league]
        if teams:
            filters['search'] = teams[0]  # the API takes one phrase; the rest are checked below

        end = last + timedelta(days=1)
        events = self._get_events(
            date_from=datetime(first.year, first.month, first.day, tzinfo=EASTERN).isoformat(),
            date_to=datetime(end.year, end.month, end.day, tzinfo=EASTERN).isoformat(),
            **filters,
        )

        def matches(event: dict) -> bool:
            # Watchmode also has leagues from other countries.
            is_us_league = event['league'] and event['league']['id'] in LEAGUE_IDS.values()
            return is_us_league and all(team.lower() in event['name'].lower() for team in teams[1:])

        return [event for event in events if matches(event)]

    def get_event(self, event_id: int) -> dict:
        """One game with its TV channels and streaming sources."""
        # The API only looks ahead by default, which would miss games that have started.
        year = timedelta(days=365)
        events = self._get_events(
            date_from=(date.today() - year).isoformat(), date_to=(date.today() + year).isoformat(),
            event_ids=event_id, include_sources='true',
        )
        if not events:
            raise WatchmodeError(f'No event with id {event_id}.')
        return events[0]

    def _get_events(self, **filters) -> list[dict]:
        events = []
        for page in range(1, MAX_PAGES + 1):
            body = self.get_json('/live-events', region='US', types='sport', limit=250, page=page, **filters)
            events += body['events']
            if page >= body['total_pages']:
                break
        return events
