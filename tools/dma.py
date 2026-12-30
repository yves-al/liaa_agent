"""Find the TV market (Nielsen DMA) for a ZIP code or city, using the zip_to_dma file."""

import csv
import re
from pathlib import Path
from typing import NamedTuple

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


def find_market(location: str, state: str | None = None) -> Market:
    """Look up "10001", "Chicago" or "Portland, OR". Raises ValueError if there's no clear match."""
    zip_code = re.fullmatch(r'(\d{5})(-\d{4})?', location.strip())
    if zip_code:
        market = MARKET_BY_ZIP.get(zip_code[1])
        if not market:
            raise ValueError(f'No TV market for ZIP code {zip_code[1]}. Ask the user for a nearby one.')
        return market

    # Market names look like "DALLAS - FT. WORTH". Try the whole name, then one of its cities.
    city = _letters_only(location)
    markets = [Market(dma, name) for dma, name in NAME_BY_DMA.items()]
    matches = [m for m in markets if city == _letters_only(m.name)] or [
        m for m in markets if city in map(_letters_only, re.split(r' - |[,(&]', m.name))
    ] or [m for m in markets if city and f' {city} ' in f' {_letters_only(m.name)} ']

    if len(matches) > 1 and state:
        # Only some names have a state, e.g. "PORTLAND, OR" but "PORTLAND - AUBURN". Without one, ask.
        matches = [m for m in matches if re.search(rf'\b{re.escape(state.upper())}\b', m.name)] or matches

    if len(matches) == 1:
        return matches[0]
    if matches:
        names = '; '.join(m.name for m in matches)
        raise ValueError(f'"{location}" could be: {names}. Ask which one, or for a ZIP code.')
    raise ValueError(f'No TV market called "{location}". Try the nearest big city, or ask for a ZIP code.')


def _letters_only(text: str) -> str:
    return ' '.join(re.findall('[a-z]+', text.lower()))
