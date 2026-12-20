from __future__ import annotations

import gzip
import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

GAZETTEER_PATH = Path(__file__).resolve().parent / 'data' / 'us_gazetteer.json.gz'

CONTIGUOUS_US_STATES: frozenset[str] = frozenset({
    'AL', 'AZ', 'AR', 'CA', 'CO', 'CT', 'DE', 'FL', 'GA',
    'ID', 'IL', 'IN', 'IA', 'KS', 'KY', 'LA', 'ME', 'MD',
    'MA', 'MI', 'MN', 'MS', 'MO', 'MT', 'NE', 'NV', 'NH',
    'NJ', 'NM', 'NY', 'NC', 'ND', 'OH', 'OK', 'OR', 'PA',
    'RI', 'SC', 'SD', 'TN', 'TX', 'UT', 'VT', 'VA', 'WA',
    'WV', 'WI', 'WY', 'DC',
})

US_STATE_NAME_TO_CODE: dict[str, str] = {
    'alabama': 'AL', 'arizona': 'AZ', 'arkansas': 'AR', 'california': 'CA',
    'colorado': 'CO', 'connecticut': 'CT', 'delaware': 'DE',
    'district of columbia': 'DC', 'florida': 'FL', 'georgia': 'GA',
    'idaho': 'ID', 'illinois': 'IL', 'indiana': 'IN', 'iowa': 'IA',
    'kansas': 'KS', 'kentucky': 'KY', 'louisiana': 'LA', 'maine': 'ME',
    'maryland': 'MD', 'massachusetts': 'MA', 'michigan': 'MI',
    'minnesota': 'MN', 'mississippi': 'MS', 'missouri': 'MO',
    'montana': 'MT', 'nebraska': 'NE', 'nevada': 'NV',
    'new hampshire': 'NH', 'new jersey': 'NJ', 'new mexico': 'NM',
    'new york': 'NY', 'north carolina': 'NC', 'north dakota': 'ND',
    'ohio': 'OH', 'oklahoma': 'OK', 'oregon': 'OR', 'pennsylvania': 'PA',
    'rhode island': 'RI', 'south carolina': 'SC', 'south dakota': 'SD',
    'tennessee': 'TN', 'texas': 'TX', 'utah': 'UT', 'vermont': 'VT',
    'virginia': 'VA', 'washington': 'WA', 'west virginia': 'WV',
    'wisconsin': 'WI', 'wyoming': 'WY',
}

_NON_US_STATES_AND_PROVINCES: frozenset[str] = frozenset({
    'AK', 'HI', 'PR', 'GU', 'VI', 'AS', 'MP',
    'AB', 'BC', 'MB', 'NB', 'NL', 'NS', 'NT', 'NU', 'ON', 'PE', 'QC', 'SK', 'YT',
})


def normalize_city_name(name: str) -> str:
    s = name.strip().lower()
    s = re.sub(r"[.'`]", '', s)
    s = re.sub(r'[-/]', ' ', s)
    s = re.sub(r'\s+', ' ', s)
    s = re.sub(r'\bst\b', 'saint', s)
    s = re.sub(r'\bste\b', 'saint', s)
    s = re.sub(r'\bmt\b', 'mount', s)
    s = re.sub(r'\bft\b', 'fort', s)
    s = re.sub(r'\bn\b', 'north', s)
    s = re.sub(r'\bs\b', 'south', s)
    s = re.sub(r'\be\b', 'east', s)
    s = re.sub(r'\bw\b', 'west', s)
    return s.strip()


def compact_city_key(norm_name: str) -> str:
    return re.sub(r'[^a-z0-9]', '', norm_name)


@lru_cache(maxsize=1)
def load_gazetteer() -> dict[str, Any]:
    if not GAZETTEER_PATH.is_file():
        raise FileNotFoundError(f'Offline US gazetteer not found at {GAZETTEER_PATH}')
    with gzip.open(GAZETTEER_PATH, 'rt', encoding='utf-8') as fh:
        return json.load(fh)


def lookup_city_coords(city: str, state: str) -> tuple[float, float] | None:
    data = load_gazetteer()
    norm = normalize_city_name(city)
    st = state.strip().upper()
    coords = data['cities'].get(f'{norm}|{st}')
    if coords is None:
        coords = data['compact'].get(f'{compact_city_key(norm)}|{st}')
    if coords is None:
        return None
    return float(coords[0]), float(coords[1])


def lookup_zip(postal_code: str) -> tuple[float, float, str, str] | None:
    data = load_gazetteer()
    entry = data['zips'].get(postal_code.strip())
    if entry is None:
        return None
    return float(entry[0]), float(entry[1]), str(entry[2]), str(entry[3])
