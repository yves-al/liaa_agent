"""Tests for the tools, with ESPN and Watchmode replaced by a fake server."""

from datetime import datetime, timedelta
from types import SimpleNamespace as Obj

import httpx2
import pytest

from tools import schedule
from tools.dma import find_market, find_user_market
from tools.tools import HybridTools, WatchmodeTools
from tools.viewing_options import get_options
from tools.watchmode import WatchmodeClient, WatchmodeError


# --- TV markets

@pytest.mark.parametrize('location, dma', [
    ('10001', '501'), (' 10001-1234 ', '501'), ('01001', '543'), ('Chicago', '602'), ('new york', '501'),
    ('San Jose', '807'), ('Washington, DC', '511'), ('Portland, OR', '820'), ('Austin', '635'),
])
def test_find_market(location, dma):
    assert find_market(location).dma == dma


@pytest.mark.parametrize('location', ['', '1001', '00000', 'Nowhere', 'Portland', 'Columbus'])
def test_unknown_or_unclear_market(location):
    with pytest.raises(ValueError):
        find_market(location)


# --- viewing options

NEW_YORK, LOS_ANGELES, CHICAGO = find_market('10001'), find_market('90210'), find_market('60601')


def source(service, channel=None, restriction='location_rules_unknown', options=(), kind='subscription'):
    return {
        'provider_id': service, 'provider_name': service, 'provider_type': kind, 'is_live_tv_bundle': False,
        'network': {'name': channel} if channel else None, 'availability_scope': 'national',
        'location_restriction': restriction,
        'channel_package_options': [
            {'dma': dma, 'channel': {'name': station}, 'package': {'name': plan}} for dma, station, plan in options],
        'links': [{'platform': 'web', 'type': 'channel', 'url': 'https://x.test', 'requires_subscription': True}],
    }


def event(sources=(), channels=(), **changes):
    return {
        'id': 7, 'name': 'New York Knicks at Cleveland Cavaliers', 'league': {'id': 1, 'name': 'NBA'}, 'venue': None,
        'start_time': '2026-12-22T00:00:00Z', 'status': 'scheduled', 'sources': list(sources),
        'broadcasts': [{'network_name': c, 'channel_name': c, 'dma': None} for c in channels], **changes,
    }


def availability(options):
    return {option['service']: option['availability'] for option in options['streaming']}


def test_regional_channels_and_blackouts_depend_on_the_market():
    game = event([
        source('YouTube TV', 'MSG', 'in_market_only', [('501', 'MSG', 'Local Overlay - New York')]),
        source('League Pass', restriction='out_of_market_only'),
        source('Peacock', 'Peacock'),
    ], ['MSG', 'Peacock'])

    options = get_options(game, NEW_YORK)
    assert availability(options) == {'YouTube TV': 'available', 'League Pass': 'not available', 'Peacock': 'available'}
    assert [c['name'] for c in options['tv_channels']] == ['MSG']

    options = get_options(game, LOS_ANGELES)
    assert availability(options) == {'YouTube TV': 'not available', 'League Pass': 'check', 'Peacock': 'available'}
    assert options['tv_channels'] == []


def test_local_station_and_plans_for_the_market():
    hulu = source('Hulu', 'ABC', options=[
        ('501', 'WABC-TV', 'Local Overlay - New York'), ('602', 'WLS-TV', 'Local Overlay - Chicago'),
        (None, 'ABC', 'Hulu + Live TV')])
    options = get_options(event([hulu], ['ABC']), CHICAGO)
    assert options['streaming'][0]['local_station'] == 'WLS-TV'
    assert options['streaming'][0]['plans'] == ['Hulu + Live TV']
    assert options['tv_channels'] == [{'name': 'ABC', 'local_station': 'WLS-TV', 'free_with_antenna': True}]


def test_entry_without_a_channel_does_not_hide_a_restriction():
    fubo = [source('fubo'), source('fubo', 'NBCSP', 'in_market_only', [('504', 'NBCSP', 'Local Overlay')])]
    assert availability(get_options(event(fubo), LOS_ANGELES)) == {'fubo': 'not available'}


def test_free_service_that_needs_a_subscription_is_not_called_free():
    assert get_options(event([source('Peacock', kind='free')]), NEW_YORK)['streaming'][0]['type'] == 'subscription'


# --- searching

def espn_game(away, home, time):
    sides = [{'team': {'displayName': name, 'location': name.rsplit(' ', 1)[0]}, 'score': '1'} for name in (home, away)]
    return {
        'id': '401', 'name': f'{away} at {home}', 'date': time, 'status': {'type': {'description': 'Scheduled'}},
        'competitions': [{'competitors': sides, 'venue': {'fullName': 'Arena', 'address': {'city': 'Akron'}},
                          'broadcasts': [{'market': 'national', 'names': ['NBC']}]}],
    }


@pytest.fixture
def server(monkeypatch):
    """Fake ESPN and Watchmode. Change its attributes to change what they return."""
    fake = Obj(espn=[espn_game('New York Knicks', 'Cleveland Cavaliers', '2026-12-22T00:00Z')], espn_status=200,
               pages=[[event()]], plan='business', watchmode_errors=[], requests=[])

    def respond(request):
        fake.requests.append(request)
        if 'espn' in request.url.host:
            return httpx2.Response(fake.espn_status, json={'events': fake.espn})
        if fake.watchmode_errors:
            return httpx2.Response(fake.watchmode_errors.pop(0), text='problem')
        if request.url.path.endswith('/live-coverage'):
            return httpx2.Response(200, json={'access_level': fake.plan})
        page = int(request.url.params['page'])
        return httpx2.Response(200, json={'events': fake.pages[page - 1], 'total_pages': len(fake.pages)},
                               headers={'X-Watchmode-Request-Cost': '1'})

    monkeypatch.setenv('WATCHMODE_API_KEY', 'secret')
    monkeypatch.setattr(schedule, 'http', httpx2.Client(transport=httpx2.MockTransport(respond)))
    fake.client = WatchmodeClient(httpx2.MockTransport(respond), min_interval=0)
    fake.watchmode, fake.hybrid = WatchmodeTools(fake.client), HybridTools(fake.client)
    return fake


DAY = {'start_date': '2026-12-21'}


def test_watchmode_search(server):
    games = server.watchmode.search_games(league='NBA', teams=['Knicks', 'Cavaliers'], **DAY)['games']
    assert games[0]['start'] == 'Mon Dec 21 2026, 07:00 PM ET'
    request = server.requests[0]
    assert request.url.params['date_from'] == '2026-12-21T00:00:00-05:00'
    assert request.url.params['date_to'] == '2026-12-22T00:00:00-05:00'
    assert request.url.params['league_ids'] == '1' and request.url.params['search'] == 'Knicks'
    assert request.headers['X-API-Key'] == 'secret' and 'secret' not in str(request.url)
    assert server.watchmode.search_games(teams=['Knicks', 'Bulls'], **DAY)['games'] == []


def test_watchmode_reads_every_page(server):
    server.pages = [[event()], [event(id=8)]]
    assert len(server.watchmode.search_games(**DAY)['games']) == 2
    assert server.client.credits_used == 2


def test_watchmode_free_plan_never_says_there_are_no_games(server):
    server.plan, server.pages = 'free', [[]]
    result = server.watchmode.search_games(**DAY)
    assert result['status'] == 'NO_DATA' and 'games' not in result


def test_watchmode_retries_server_errors_only(server):
    server.watchmode_errors = [500]
    assert server.client.get_json('/live-coverage')
    server.requests.clear()
    server.watchmode_errors = [429]
    with pytest.raises(WatchmodeError, match='429 problem'):
        server.client.get_json('/live-coverage')
    assert len(server.requests) == 1


def test_viewing_options_need_a_found_game_and_a_valid_location(server):
    with pytest.raises(ValueError, match='game_id'):
        server.watchmode.get_viewing_options(7, '10001')
    server.watchmode.search_games(**DAY)
    server.requests.clear()
    with pytest.raises(ValueError):
        server.watchmode.get_viewing_options(7, '123')
    assert server.requests == []  # no credits spent
    assert server.watchmode.get_viewing_options(7, 'Elgin', 'Chicago')['tv_market'] == 'CHICAGO'


def test_hybrid_search_uses_espn_only(server):
    game = server.hybrid.search_games(league='nba', teams=['knicks'], **DAY)['games'][0]
    assert game['start'] == 'Mon Dec 21 2026, 07:00 PM ET' and game['channels'] == {'national': ['NBC']}
    assert server.client.credits_used == 0


def test_hybrid_viewing_options_come_from_watchmode_if_it_has_the_game(server):
    server.pages = [[event([source('Peacock', 'Peacock')])]]
    server.hybrid.search_games(league='NBA', **DAY)
    result = server.hybrid.get_viewing_options(401, '10001')
    assert result['streaming'][0]['service'] == 'Peacock' and 'needs_web_search' not in result


@pytest.mark.parametrize('problem', ['other game', 'error'])
def test_hybrid_viewing_options_need_the_web_otherwise(server, problem):
    server.hybrid.search_games(league='NBA', **DAY)
    if problem == 'other game':
        server.pages = [[event(name='Utah Jazz at Miami Heat')]]
    else:
        server.watchmode_errors = [429]
    result = server.hybrid.get_viewing_options(401, '10001')
    assert result['needs_web_search'] and result['tv_market'] == 'NEW YORK' and 'League Pass' in result['tip']


def test_hybrid_search_works_without_espn(server):
    server.espn_status = 500
    assert server.hybrid.search_games(league='NBA', **DAY)['games'][0]['game_id'] == 7
    assert server.hybrid.get_viewing_options(7, '10001')['tv_market'] == 'NEW YORK'


@pytest.mark.parametrize('teams, count', [(['Cleveland'], 1), (['Akron'], 1), (['Bulls'], 0), (['Knicks', 'Bulls'], 0)])
def test_hybrid_finds_teams_and_cities(server, teams, count):
    assert len(server.hybrid.search_games(league='NBA', teams=teams, **DAY)['games']) == count


def test_hybrid_without_a_league_searches_all_but_college_basketball(server):
    result = server.hybrid.search_games(**DAY)
    assert {g['league'] for g in result['games']} == set(schedule.LEAGUES) - set(schedule.COLLEGE_BASKETBALL)
    assert 'College basketball' in result['notes'][0]


def test_hybrid_long_ranges_are_read_by_month(server):
    server.hybrid.search_games(league='NBA', start_date='2026-12-01', end_date='2027-01-31')
    assert sorted(r.url.params['dates'] for r in server.requests if 'espn' in r.url.host) == ['202612', '202701']
    assert server.hybrid.search_games(league='NBA', start_date='2026-12-22')['games'] == []


def test_bad_date_ranges(server):
    with pytest.raises(ValueError):
        server.hybrid.search_games(start_date='2026-12-21', end_date='2026-12-20')
    with pytest.raises(ValueError):
        server.hybrid.search_games(league='NCAAM', start_date='2026-12-01', end_date='2027-03-01')


@pytest.mark.parametrize('city, state, market', [
    ('Portland', 'OR', 'PORTLAND, OR'), ('Columbus', 'OH', 'COLUMBUS, OH'), ('Chicago', 'IL', 'CHICAGO'),
])
def test_state_decides_between_cities_with_the_same_name(city, state, market):
    assert find_market(city, state).name == market


@pytest.mark.parametrize('city, state', [('Springfield', 'IL'), ('Wilmington', 'DE'), ('Bowling Green', 'Ohio')])
def test_never_uses_a_city_in_another_state(city, state):
    with pytest.raises(ValueError, match='No TV market'):
        find_market(city, state)


@pytest.mark.parametrize('location, market, state, name', [
    ('Portland', 'Portland', 'ME', 'PORTLAND - AUBURN'), ('Portland, Maine', None, None, 'PORTLAND - AUBURN'),
    ('New York', 'New York', 'NY', 'NEW YORK'), ('Elgin', 'Chicago', 'Illinois', 'CHICAGO'),
    ('Vancouver', 'Portland', 'WA', 'PORTLAND, OR'),  # a market can cover parts of several states
])
def test_market_for_the_users_words(location, market, state, name):
    assert find_user_market(location, market, state).name == name


@pytest.mark.parametrize('location', ['Texas', 'tx', 'Ohio'])
def test_a_state_alone_is_not_enough(location):
    with pytest.raises(ValueError, match='Ask the user for their city'):
        find_user_market(location, 'Dallas', 'TX')


def test_finished_games_say_that_there_is_no_score(server):
    server.pages = [[event(status='final')]]
    assert 'never say who won' in server.watchmode.search_games(**DAY)['games'][0]['score']


def test_says_which_market_was_used_for_a_city(server):
    server.watchmode.search_games(**DAY)
    assert 'Chicago TV market' in server.watchmode.get_viewing_options(7, 'Elgin', 'Chicago', 'IL')['note']
    assert 'note' not in server.watchmode.get_viewing_options(7, '60123')


def test_leagues_from_other_countries_are_left_out(server):
    server.pages = [[event(name='Ipswich Town at Coventry City', league={'id': 110166, 'name': 'English Premier League'}),
                     event(id=8, league=None), event(id=9)]]
    assert [game['game_id'] for game in server.watchmode.search_games(**DAY)['games']] == [9]


@pytest.mark.parametrize('league', ['Premier League', 'soccer', 'UFC'])
def test_only_us_leagues_can_be_searched(server, league):
    for agent_tools in (server.watchmode, server.hybrid):
        with pytest.raises(ValueError, match='only cover these US leagues'):
            agent_tools.search_games(league=league, **DAY)
    assert server.requests == []  # no credits spent


@pytest.mark.parametrize('location', ['00000', '1234', '123456'])
def test_zip_code_that_does_not_exist(location):
    with pytest.raises(ValueError, match='ZIP code'):
        find_user_market(location, 'Detroit', 'MI')  # even if the model picks a market


@pytest.mark.parametrize('location', ['33101', '33101-1234', 'Miami 33101'])
def test_zip_code_decides_over_the_models_market(location):
    assert find_user_market(location, 'Charlotte', 'NC').name == 'MIAMI - FT. LAUDERDALE'


@pytest.mark.parametrize('location, market, state', [
    ('Washington, DC', 'Washington, D.C.', 'DC'), ('Washington, D.C.', 'Washington', 'D.C.'),
    ('Washington, D.C.', None, None), ('washington d.c.', None, None), ('Washington DC', 'Washington DC', None),
])
def test_spellings_of_washington_dc(location, market, state):
    assert find_user_market(location, market, state).name == 'WASHINGTON, DC (HAGRSTWN)'


def test_state_with_periods():
    assert find_market('Portland', 'M.E.').name == 'PORTLAND - AUBURN'


@pytest.mark.parametrize('start, end, first, last', [
    (-10, None, -10, -10), (45, None, 45, 45), (0, None, 0, 0),  # one day, past or future
    (-14, 0, -14, 0), (0, 10, 0, 10), (None, 10, 0, 10),  # a period
])
def test_days_from_today(server, start, end, first, last):
    today = datetime.now(schedule.EASTERN).date()
    first, last = today + timedelta(days=first), today + timedelta(days=last)
    for agent_tools, date_format in (server.watchmode, '%A %Y-%m-%d'), (server.hybrid, '%Y-%m-%d'):
        result = agent_tools.search_games(league='NBA', days_from_today=start, end_days_from_today=end)
        assert result['dates'] == f'{first:{date_format}} to {last:{date_format}}'


def test_days_from_today_works_without_espn(server):
    server.espn_status = 500
    day = datetime.now(schedule.EASTERN).date() + timedelta(days=21)
    assert str(day) in server.hybrid.search_games(league='NBA', days_from_today=21)['dates']


def test_date_and_days_from_today_must_agree(server):
    with pytest.raises(ValueError, match='not 2020-01-01'):
        server.watchmode.search_games(start_date='2020-01-01', days_from_today=-10)
