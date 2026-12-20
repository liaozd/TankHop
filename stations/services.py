from __future__ import annotations

import csv
import math
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Iterable

from django.db import transaction

from stations.gazetteer import CONTIGUOUS_US_STATES, lookup_city_coords
from stations.models import FuelStation

VALID_PRICE_STRATEGIES = ('min', 'mean', 'last')
PRICE_QUANT = Decimal('0.0001')


@dataclass(frozen=True)
class StationDTO:
    opis_id: int
    name: str
    address: str
    city: str
    state: str
    retail_price: float
    latitude: float
    longitude: float
    geocode_precision: str


@dataclass
class ImportSummary:
    total_rows: int = 0
    skipped_non_us: int = 0
    skipped_invalid: int = 0
    skipped_unresolved: int = 0
    merged_duplicates: int = 0
    imported_stations: int = 0
    unresolved_locations: list[tuple[str, str]] = field(default_factory=list)


@dataclass
class _StationAccumulator:
    opis_id: int
    name: str
    address: str
    city: str
    state: str
    rack_id: int | None
    prices: list[Decimal]


def _quantize_price(value: Decimal) -> Decimal:
    return value.quantize(PRICE_QUANT, rounding=ROUND_HALF_UP)


def _aggregate_prices(prices: list[Decimal], strategy: str) -> Decimal:
    if strategy == 'min':
        return _quantize_price(min(prices))
    if strategy == 'last':
        return _quantize_price(prices[-1])
    if strategy == 'mean':
        return _quantize_price(sum(prices) / Decimal(len(prices)))
    raise ValueError(f'Unsupported price strategy: {strategy!r}')


def import_fuel_prices_csv(
    csv_path: str | Path,
    price_strategy: str = 'min',
) -> ImportSummary:
    if price_strategy not in VALID_PRICE_STRATEGIES:
        raise ValueError(
            f'Invalid price_strategy {price_strategy!r}; '
            f'expected one of {VALID_PRICE_STRATEGIES}'
        )

    path = Path(csv_path)
    if not path.is_file():
        raise FileNotFoundError(f'Fuel prices CSV not found: {path}')

    summary = ImportSummary()
    grouped: dict[int, _StationAccumulator] = {}
    unresolved_set: set[tuple[str, str]] = set()

    with path.open('r', newline='', encoding='utf-8-sig') as fh:
        reader = csv.DictReader(fh)
        for row in reader:
            summary.total_rows += 1

            state = (row.get('State') or '').strip().upper()
            if state not in CONTIGUOUS_US_STATES:
                summary.skipped_non_us += 1
                continue

            raw_id = (row.get('OPIS Truckstop ID') or '').strip()
            raw_price = (row.get('Retail Price') or '').strip()
            raw_name = ' '.join((row.get('Truckstop Name') or '').strip().split())
            raw_address = ' '.join((row.get('Address') or '').strip().split())
            raw_city = ' '.join((row.get('City') or '').strip().split())
            raw_rack = (row.get('Rack ID') or '').strip()

            try:
                opis_id = int(raw_id)
                price = Decimal(raw_price)
                if not math.isfinite(float(price)) or price <= 0:
                    raise ValueError('non-positive price')
            except (ValueError, InvalidOperation):
                summary.skipped_invalid += 1
                continue

            if not raw_name or not raw_city:
                summary.skipped_invalid += 1
                continue

            rack_id: int | None = None
            if raw_rack:
                try:
                    rack_id = int(raw_rack)
                except ValueError:
                    rack_id = None

            existing = grouped.get(opis_id)
            if existing is not None:
                existing.prices.append(price)
                summary.merged_duplicates += 1
            else:
                grouped[opis_id] = _StationAccumulator(
                    opis_id=opis_id,
                    name=raw_name[:255],
                    address=raw_address[:255],
                    city=raw_city[:128],
                    state=state,
                    rack_id=rack_id,
                    prices=[price],
                )

    coord_cache: dict[tuple[str, str], tuple[float, float] | None] = {}
    to_upsert: list[FuelStation] = []

    for acc in grouped.values():
        loc_key = (acc.city.lower(), acc.state)
        if loc_key not in coord_cache:
            coord_cache[loc_key] = lookup_city_coords(acc.city, acc.state)
        coords = coord_cache[loc_key]
        if coords is None:
            summary.skipped_unresolved += 1
            unresolved_set.add((acc.city, acc.state))
            continue

        lat, lon = coords
        chosen_price = _aggregate_prices(acc.prices, price_strategy)
        to_upsert.append(
            FuelStation(
                opis_id=acc.opis_id,
                name=acc.name,
                address=acc.address,
                city=acc.city,
                state=acc.state,
                rack_id=acc.rack_id,
                retail_price=chosen_price,
                min_price=_quantize_price(min(acc.prices)),
                max_price=_quantize_price(max(acc.prices)),
                source_row_count=len(acc.prices),
                latitude=lat,
                longitude=lon,
                geocode_precision='city_centroid',
                is_active=True,
            )
        )

    batch_size = 1000
    with transaction.atomic():
        for idx in range(0, len(to_upsert), batch_size):
            batch = to_upsert[idx : idx + batch_size]
            FuelStation.objects.bulk_create(
                batch,
                update_conflicts=True,
                unique_fields=['opis_id'],
                update_fields=[
                    'name',
                    'address',
                    'city',
                    'state',
                    'rack_id',
                    'retail_price',
                    'min_price',
                    'max_price',
                    'source_row_count',
                    'latitude',
                    'longitude',
                    'geocode_precision',
                    'is_active',
                ],
            )

    summary.imported_stations = len(to_upsert)
    summary.unresolved_locations = sorted(unresolved_set)
    return summary


def _to_dto(station: FuelStation) -> StationDTO:
    return StationDTO(
        opis_id=station.opis_id,
        name=station.name,
        address=station.address,
        city=station.city,
        state=station.state,
        retail_price=float(station.retail_price),
        latitude=station.latitude,
        longitude=station.longitude,
        geocode_precision=station.geocode_precision,
    )


def get_stations_in_bbox(
    min_lat: float,
    max_lat: float,
    min_lon: float,
    max_lon: float,
) -> list[StationDTO]:
    qs = FuelStation.objects.filter(
        is_active=True,
        latitude__gte=min_lat,
        latitude__lte=max_lat,
        longitude__gte=min_lon,
        longitude__lte=max_lon,
    ).only(
        'opis_id',
        'name',
        'address',
        'city',
        'state',
        'retail_price',
        'latitude',
        'longitude',
        'geocode_precision',
    )
    return [_to_dto(s) for s in qs]


def get_stations_in_bboxes(
    bboxes: Iterable[tuple[float, float, float, float]],
) -> list[StationDTO]:
    from django.db.models import Q

    query = Q()
    has_any = False
    for min_lat, max_lat, min_lon, max_lon in bboxes:
        has_any = True
        query |= Q(
            is_active=True,
            latitude__gte=min_lat,
            latitude__lte=max_lat,
            longitude__gte=min_lon,
            longitude__lte=max_lon,
        )
    if not has_any:
        return []

    qs = FuelStation.objects.filter(query).only(
        'opis_id',
        'name',
        'address',
        'city',
        'state',
        'retail_price',
        'latitude',
        'longitude',
        'geocode_precision',
    )
    return [_to_dto(s) for s in qs]


def get_stations_near_point(
    lat: float,
    lon: float,
    radius_miles: float,
) -> list[tuple[StationDTO, float]]:
    lat_delta = radius_miles / 69.0
    cos_lat = max(0.2, math.cos(math.radians(lat)))
    lon_delta = radius_miles / (69.0 * cos_lat)
    candidates = get_stations_in_bbox(
        min_lat=lat - lat_delta,
        max_lat=lat + lat_delta,
        min_lon=lon - lon_delta,
        max_lon=lon + lon_delta,
    )
    results: list[tuple[StationDTO, float]] = []
    for st in candidates:
        dx = (st.longitude - lon) * 69.172 * cos_lat
        dy = (st.latitude - lat) * 69.055
        dist = math.hypot(dx, dy)
        if dist <= radius_miles:
            results.append((st, dist))
    results.sort(key=lambda item: item[1])
    return results
