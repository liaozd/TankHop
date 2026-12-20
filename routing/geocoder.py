from __future__ import annotations

import re
from dataclasses import dataclass

from stations.gazetteer import (
    CONTIGUOUS_US_STATES,
    US_STATE_NAME_TO_CODE,
    compact_city_key,
    load_gazetteer,
    lookup_zip,
    normalize_city_name,
)

# Simplified contiguous USA (48 states + DC) outline polygon as (lon, lat) pairs
# used for fast local rejection of non-US points (e.g., Toronto, Montreal, Tijuana).
_CONUS_POLYGON: tuple[tuple[float, float], ...] = (
    (-124.75, 48.40),
    (-117.05, 49.00),
    (-104.05, 49.00),
    (-95.15, 49.00),
    (-94.60, 48.60),
    (-89.50, 48.00),
    (-84.80, 46.50),
    (-82.45, 43.00),
    (-82.95, 41.70),
    (-78.90, 42.90),
    (-76.20, 44.20),
    (-74.75, 45.00),
    (-71.50, 45.01),
    (-69.20, 47.45),
    (-67.80, 47.20),
    (-66.95, 44.80),
    (-70.00, 43.50),
    (-70.60, 41.60),
    (-73.90, 40.55),
    (-74.90, 38.95),
    (-75.55, 37.10),
    (-75.50, 35.20),
    (-78.50, 33.85),
    (-80.80, 32.05),
    (-81.45, 30.70),
    (-80.05, 25.15),
    (-81.15, 25.10),
    (-82.75, 27.60),
    (-84.00, 30.10),
    (-88.40, 30.25),
    (-89.50, 29.15),
    (-93.85, 29.70),
    (-97.15, 25.95),
    (-99.20, 26.45),
    (-100.00, 28.10),
    (-103.30, 29.00),
    (-106.55, 31.78),
    (-111.05, 31.33),
    (-114.80, 32.50),
    (-117.12, 32.53),
    (-118.50, 34.00),
    (-120.65, 34.55),
    (-122.50, 37.80),
    (-124.45, 40.45),
    (-124.55, 42.85),
)

_ALIASES: dict[str, tuple[str, float, float, str]] = {
    'nyc': ('New York, NY', 40.7128, -74.0060, 'NY'),
    'new york': ('New York, NY', 40.7128, -74.0060, 'NY'),
    'new york city': ('New York, NY', 40.7128, -74.0060, 'NY'),
    'la': ('Los Angeles, CA', 34.0522, -118.2437, 'CA'),
    'sf': ('San Francisco, CA', 37.7749, -122.4194, 'CA'),
    'dc': ('Washington, DC', 38.9072, -77.0369, 'DC'),
    'washington dc': ('Washington, DC', 38.9072, -77.0369, 'DC'),
    'washington, dc': ('Washington, DC', 38.9072, -77.0369, 'DC'),
    'vegas': ('Las Vegas, NV', 36.1699, -115.1398, 'NV'),
    'philly': ('Philadelphia, PA', 39.9526, -75.1652, 'PA'),
    'nola': ('New Orleans, LA', 29.9511, -90.0715, 'LA'),
    'slc': ('Salt Lake City, UT', 40.7608, -111.8910, 'UT'),
    'okc': ('Oklahoma City, OK', 35.4676, -97.5164, 'OK'),
}

_COORD_RE = re.compile(
    r'^\s*([+-]?\d+(?:\.\d+)?)\s*,\s*([+-]?\d+(?:\.\d+)?)\s*$'
)
_ZIP_ONLY_RE = re.compile(r'^\s*(\d{5})(?:-\d{4})?\s*$')
_TRAILING_ZIP_RE = re.compile(r'(?:\s+(\d{5})(?:-\d{4})?)\s*$')


class LocationError(ValueError):
    """Base error for invalid or unsupported user locations."""


class InvalidLocationError(LocationError):
    """Raised when a location cannot be parsed or resolved."""


class NonContiguousUSLocationError(LocationError):
    """Raised when a location lies outside the road-connected contiguous USA."""


@dataclass(frozen=True)
class ResolvedLocation:
    label: str
    latitude: float
    longitude: float
    state: str
    source: str


def _point_in_polygon(lon: float, lat: float, polygon: tuple[tuple[float, float], ...]) -> bool:
    inside = False
    n = len(polygon)
    j = n - 1
    for i in range(n):
        xi, yi = polygon[i]
        xj, yj = polygon[j]
        intersects = ((yi > lat) != (yj > lat)) and (
            lon < (xj - xi) * (lat - yi) / ((yj - yi) or 1e-12) + xi
        )
        if intersects:
            inside = not inside
        j = i
    return inside


def is_within_contiguous_us(lat: float, lon: float) -> bool:
    if not (24.4 <= lat <= 49.4 and -125.0 <= lon <= -66.9):
        return False
    return _point_in_polygon(lon, lat, _CONUS_POLYGON)


_POPULAR_US_CITIES: tuple[tuple[str, str], ...] = (
    ('New York', 'NY'), ('Los Angeles', 'CA'), ('Chicago', 'IL'), ('Houston', 'TX'),
    ('Phoenix', 'AZ'), ('Philadelphia', 'PA'), ('San Antonio', 'TX'), ('San Diego', 'CA'),
    ('Dallas', 'TX'), ('Austin', 'TX'), ('San Francisco', 'CA'), ('Seattle', 'WA'),
    ('Denver', 'CO'), ('Boston', 'MA'), ('Miami', 'FL'), ('Atlanta', 'GA'),
    ('Las Vegas', 'NV'), ('Portland', 'OR'), ('Nashville', 'TN'), ('New Orleans', 'LA'),
    ('Salt Lake City', 'UT'), ('Oklahoma City', 'OK'), ('Washington', 'DC'),
    ('Minneapolis', 'MN'), ('Detroit', 'MI'), ('Charlotte', 'NC'), ('Indianapolis', 'IN'),
    ('Columbus', 'OH'), ('El Paso', 'TX'), ('Albuquerque', 'NM'), ('Tucson', 'AZ'),
    ('Kansas City', 'MO'), ('Sacramento', 'CA'), ('Orlando', 'FL'), ('Tampa', 'FL'),
    ('Pittsburgh', 'PA'), ('Cleveland', 'OH'), ('St. Louis', 'MO'), ('Memphis', 'TN'),
    ('Omaha', 'NE'), ('Boise', 'ID'), ('Reno', 'NV'), ('Savannah', 'GA'),
    ('Charleston', 'SC'), ('Jacksonville', 'FL'), ('Milwaukee', 'WI'), ('Tulsa', 'OK'),
    ('Wichita', 'KS'), ('Des Moines', 'IA'), ('Little Rock', 'AR'), ('Cheyenne', 'WY'),
    ('Billings', 'MT'), ('Fargo', 'ND'), ('Sioux Falls', 'SD'), ('Anchorage', 'AK'),
)
_CONTIGUOUS_POPULAR_CITIES: tuple[tuple[str, str], ...] = tuple(
    (city, st) for city, st in _POPULAR_US_CITIES if st in CONTIGUOUS_US_STATES
)


def suggest_us_locations(query: str, limit: int = 12) -> list[dict[str, str]]:
    """Fast offline autocomplete across bundled contiguous USA cities & popular hubs."""
    safe_limit = max(1, min(int(limit), 25))
    q = ' '.join((query or '').strip().split())
    q_lower = q.lower()
    results: list[dict[str, str]] = []
    seen: set[str] = set()

    def _add(label: str, state: str) -> None:
        key = label.lower()
        if key not in seen and len(results) < safe_limit:
            seen.add(key)
            results.append({'label': label, 'value': label, 'state': state})

    # When empty, return popular contiguous USA hubs
    if not q_lower:
        for city, st in _CONTIGUOUS_POPULAR_CITIES:
            _add(f'{city}, {st}', st)
        return results

    # Direct 5-digit ZIP suggestion if prefix is numeric
    if q_lower.isdigit() and len(q_lower) <= 5:
        zips = load_gazetteer()['zips']
        for zcode, entry in zips.items():
            if zcode.startswith(q_lower):
                _add(f'{entry[2]}, {entry[3]} {zcode}', entry[3])
                if len(results) >= safe_limit:
                    return results
        return results

    norm_q = normalize_city_name(q)
    prefix_matches: list[tuple[str, str]] = []
    contains_matches: list[tuple[str, str]] = []

    for city, st in _CONTIGUOUS_POPULAR_CITIES:
        c_low = city.lower()
        if c_low.startswith(q_lower):
            prefix_matches.append((f'{city}, {st}', st))
        elif q_lower in c_low or q_lower == st.lower():
            contains_matches.append((f'{city}, {st}', st))

    if len(norm_q) >= 2:
        cities_map = load_gazetteer()['cities']
        for key in cities_map:
            city_norm, st = key.split('|', 1)
            if city_norm.startswith(norm_q):
                prefix_matches.append((f'{city_norm.title()}, {st}', st))
            elif norm_q in city_norm:
                if len(contains_matches) < 40:
                    contains_matches.append((f'{city_norm.title()}, {st}', st))
            elif st.lower() == q_lower and len(prefix_matches) < 24:
                prefix_matches.append((f'{city_norm.title()}, {st}', st))

    for label, st in prefix_matches:
        _add(label, st)
    for label, st in contains_matches:
        _add(label, st)
    return results


class LocationResolver:
    """Offline resolver for contiguous USA locations (zero external network calls)."""

    def resolve(self, raw_input: str) -> ResolvedLocation:
        if not isinstance(raw_input, str) or not raw_input.strip():
            raise InvalidLocationError('Location must be a non-empty string.')

        query = ' '.join(raw_input.strip().split())
        lower = query.lower()

        # 1. Direct "lat,lon" coordinate pair
        coord_match = _COORD_RE.match(query)
        if coord_match:
            lat = float(coord_match.group(1))
            lon = float(coord_match.group(2))
            if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
                raise InvalidLocationError(
                    f'Coordinates out of valid range: ({lat}, {lon}).'
                )
            if not is_within_contiguous_us(lat, lon):
                raise NonContiguousUSLocationError(
                    f'Coordinates ({lat}, {lon}) lie outside the road-connected contiguous USA.'
                )
            return ResolvedLocation(
                label=f'{lat:.4f},{lon:.4f}',
                latitude=lat,
                longitude=lon,
                state='',
                source='coordinates',
            )

        # 2. Major metro aliases
        alias_key = lower.rstrip('.')
        if alias_key in _ALIASES:
            label, lat, lon, state = _ALIASES[alias_key]
            return ResolvedLocation(
                label=label,
                latitude=lat,
                longitude=lon,
                state=state,
                source='alias',
            )

        # 3. Standalone 5-digit USA ZIP code
        zip_match = _ZIP_ONLY_RE.match(query)
        if zip_match:
            return self._resolve_zip(zip_match.group(1))

        # 4. "City, ST", "City, State", "City ST", or "City, ST 12345"
        return self._resolve_city_state(query)

    def _resolve_zip(self, postal_code: str) -> ResolvedLocation:
        entry = lookup_zip(postal_code)
        if entry is None:
            raise InvalidLocationError(
                f'Unknown or non-contiguous USA ZIP code: {postal_code!r}.'
            )
        lat, lon, city, state = entry
        if not is_within_contiguous_us(lat, lon):
            raise NonContiguousUSLocationError(
                f'ZIP code {postal_code!r} lies outside the contiguous USA.'
            )
        return ResolvedLocation(
            label=f'{city}, {state} {postal_code}',
            latitude=lat,
            longitude=lon,
            state=state,
            source='zip',
        )

    def _resolve_city_state(self, query: str) -> ResolvedLocation:
        postal: str | None = None
        zip_match = _TRAILING_ZIP_RE.search(query)
        if zip_match:
            postal = zip_match.group(1)
            query_no_zip = query[: zip_match.start()].strip().rstrip(',').strip()
        else:
            query_no_zip = query.strip()

        city_part = ''
        state_part = ''

        if ',' in query_no_zip:
            parts = [p.strip() for p in query_no_zip.split(',') if p.strip()]
            if len(parts) < 2:
                raise InvalidLocationError(
                    f'Could not parse location {query!r}. Use "City, ST", a 5-digit ZIP, or "lat,lon".'
                )
            city_part = parts[0]
            state_part = parts[-1]
        else:
            tokens = query_no_zip.split()
            if len(tokens) < 2:
                raise InvalidLocationError(
                    f'Could not parse location {query!r}. Use "City, ST", a 5-digit ZIP, or "lat,lon".'
                )
            # Check two-word full state names first (e.g., "New York", "North Carolina")
            if len(tokens) >= 3:
                two_word_state = f'{tokens[-2]} {tokens[-1]}'.lower()
                if two_word_state in US_STATE_NAME_TO_CODE:
                    city_part = ' '.join(tokens[:-2])
                    state_part = two_word_state
                else:
                    city_part = ' '.join(tokens[:-1])
                    state_part = tokens[-1]
            else:
                city_part = tokens[0]
                state_part = tokens[1]

        state_upper = state_part.strip().upper()
        if state_upper in {'AK', 'ALASKA', 'HI', 'HAWAII'}:
            raise NonContiguousUSLocationError(
                f'Location {query!r} is in Alaska or Hawaii; only road-connected contiguous USA routes are supported.'
            )
        if state_upper in {
            'AB', 'BC', 'MB', 'NB', 'NL', 'NS', 'NT', 'NU', 'ON', 'PE', 'QC', 'SK', 'YT',
            'CANADA', 'ALBERTA', 'ONTARIO', 'QUEBEC', 'BRITISH COLUMBIA', 'MANITOBA',
            'SASKATCHEWAN', 'NOVA SCOTIA', 'NEW BRUNSWICK',
        }:
            raise NonContiguousUSLocationError(
                f'Location {query!r} is in Canada; only USA locations are supported.'
            )

        state_code = (
            state_upper
            if state_upper in CONTIGUOUS_US_STATES
            else US_STATE_NAME_TO_CODE.get(state_part.strip().lower())
        )
        if state_code is None:
            raise InvalidLocationError(
                f'Unrecognized USA state {state_part!r} in location {query!r}.'
            )

        if postal is not None:
            zip_entry = lookup_zip(postal)
            if zip_entry is not None and zip_entry[3] == state_code:
                lat, lon, zip_city, zip_state = zip_entry
                return ResolvedLocation(
                    label=f'{zip_city}, {zip_state} {postal}',
                    latitude=lat,
                    longitude=lon,
                    state=zip_state,
                    source='zip',
                )

        gazetteer = load_gazetteer()
        norm = normalize_city_name(city_part)
        coords = gazetteer['cities'].get(f'{norm}|{state_code}')
        if coords is None:
            coords = gazetteer['compact'].get(f'{compact_city_key(norm)}|{state_code}')
        if coords is None:
            raise InvalidLocationError(
                f'Unknown USA city {city_part!r}, {state_code}. '
                'Provide a recognized US city ("City, ST"), 5-digit ZIP, or "lat,lon".'
            )
        lat, lon = float(coords[0]), float(coords[1])
        display_city = ' '.join(city_part.strip().split())
        return ResolvedLocation(
            label=f'{display_city}, {state_code}',
            latitude=lat,
            longitude=lon,
            state=state_code,
            source='city',
        )
