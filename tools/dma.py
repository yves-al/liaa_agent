"""Find the TV market (Nielsen DMA) for a ZIP code or city, using the zip_to_dma file."""

import csv
import re
from pathlib import Path
from typing import NamedTuple

from tools.states import STATES, find_state, state_of_zip

ZIP_TO_DMA_PATH = Path(__file__).resolve().parent.parent / 'zip_to_dma'


class Market(NamedTuple):
    dma: str
    name: str


with ZIP_TO_DMA_PATH.open(newline='') as f:
    MARKET_BY_ZIP = {
        row['zip_code']: Market(row['dma_code'], row['dma_description'].strip())
        for row in csv.DictReader(f, delimiter='\t')
    }
NAME_BY_DMA = {market.dma: market.name for market in MARKET_BY_ZIP.values()}
STATES_BY_DMA = {dma: set() for dma in NAME_BY_DMA}  # a market can cover parts of several states
for _zip_code, _market in MARKET_BY_ZIP.items():
    STATES_BY_DMA[_market.dma].add(state_of_zip(_zip_code))


def find_user_market(location: str, market: str | None = None, state: str | None = None) -> Market:
    """The TV market for a location in the user's words, given the market city that the model picked for it."""
    if re.search(r'\d', location):
        zip_code = re.search(r'\b\d{5}\b', location)
        if not zip_code:
            raise ValueError(f'"{location}" is not a ZIP code. Ask the user for a 5-digit one, or for their city.')
        return find_market(zip_code[0])  # the ZIP code decides, whatever market the model picked
    only_state = find_state(location)
    # "New York" and "Washington" are also cities.
    if only_state and not any(_letters_only(location) in _cities(name) for name in NAME_BY_DMA.values()):
        raise ValueError(f'{STATES[only_state][0]} has more than one TV market. Ask the user for their city or ZIP '
                         "code. Don't pick a city for them.")
    return find_market(market or location, state)


def find_market(location: str, state: str | None = None) -> Market:
    """Look up "10001", "Chicago" or "Portland, OR". Raises ValueError if there's no clear match."""
    zip_code = re.fullmatch(r'(\d{5})(-\d{4})?', location.strip())
    if zip_code:
        market = MARKET_BY_ZIP.get(zip_code[1])
        if not market:
            raise ValueError(f'No TV market for ZIP code {zip_code[1]}. Ask the user to check it, or for their city.')
        return market

    # Market names look like "DALLAS - FT. WORTH". Try the whole name, then one of its cities.
    city = _letters_only(location)
    state = find_state(state)
    markets = [Market(dma, name) for dma, name in NAME_BY_DMA.items()]
    matches = [m for m in markets if city == _letters_only(m.name)] or [
        m for m in markets if city in _cities(m.name)
    ] or [m for m in markets if city and f' {city} ' in f' {_letters_only(m.name)} ']

    if not matches and ',' in location:  # "Portland, Maine"
        city, _, state_name = location.rpartition(',')
        if find_state(state_name):
            return find_market(city, state_name)
    if state:
        matches = [m for m in matches if state in STATES_BY_DMA[m.dma]]

    if len(matches) == 1:
        return matches[0]
    if matches:
        names = '; '.join(m.name for m in matches)
        raise ValueError(f'"{location}" could be: {names}. Ask which one, or for a ZIP code.')
    in_state = f' in {STATES[state][0]}' if state else ''
    raise ValueError(f'No TV market called "{location}"{in_state}. Try the nearest big city, or ask for a ZIP code.')


def _cities(market_name: str) -> list[str]:
    return [_letters_only(part) for part in re.split(r' - |[,(&]', market_name)]


def _letters_only(text: str) -> str:
    text = re.sub(r'\b([a-z])\.', r'\1', text.lower())  # "D.C." is "dc"
    return ' '.join(re.findall('[a-z]+', text))
