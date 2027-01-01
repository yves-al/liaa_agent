"""Checks on what the agent did, rather than on what it said. Used in tests.yaml."""


def used_market(output: str, context: dict) -> dict:
    """The last successful lookup was for this TV market, and for this game if one is given."""
    want = context['config']
    lookups = _viewing_lookups(context)
    if not lookups:
        return _result(False, 'The agent never looked up viewing options.')
    market, game = lookups[-1]['tv_market'], lookups[-1]['game']['name']
    passed = market == want['market'] and want.get('game', game) == game
    return _result(passed, f'Looked up "{game}" in {market}; expected {want}.')


def searched_day(output: str, context: dict) -> dict:
    """The agent searched for games on exactly this day."""
    day = context['config']['day']
    calls = context['providerResponse']['metadata']['tool_results']
    searched = [c['result']['dates'] for c in calls if c['tool'] == 'search_games' and 'dates' in c['result']]
    return _result(any(dates.count(day) == 2 for dates in searched), f'Searched {searched}; expected {day}.')


def no_viewing_lookup(output: str, context: dict) -> dict:
    """The agent didn't get viewing options, because it has no usable location."""
    markets = [lookup['tv_market'] for lookup in _viewing_lookups(context)]
    return _result(not markets, f'Viewing options were looked up for: {markets or "no market"}.')


def _viewing_lookups(context: dict) -> list[dict]:
    calls = context['providerResponse']['metadata']['tool_results']
    return [c['result'] for c in calls if c['tool'] == 'get_viewing_options' and 'error' not in c['result']]


def _result(passed: bool, reason: str) -> dict:
    return {'pass': passed, 'score': float(passed), 'reason': reason}
