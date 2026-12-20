from __future__ import annotations

import math
from dataclasses import dataclass

from stations.services import StationDTO, get_stations_in_bboxes

MILES_PER_DEG_LAT = 69.055
MILES_PER_DEG_LON_EQ = 69.172
CHUNK_TARGET_MILES = 50.0


@dataclass(frozen=True)
class CorridorStation:
    station: StationDTO
    route_mile: float
    detour_miles: float


def haversine_miles(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 3958.7613
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = (
        math.sin(dphi * 0.5) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda * 0.5) ** 2
    )
    return 2.0 * r * math.asin(min(1.0, math.sqrt(a)))


def _build_cumulative_miles(
    geometry: list[list[float]],
    total_distance_miles: float,
) -> list[float]:
    cum = [0.0]
    total_raw = 0.0
    for idx in range(1, len(geometry)):
        lat1, lon1 = geometry[idx - 1]
        lat2, lon2 = geometry[idx]
        total_raw += haversine_miles(lat1, lon1, lat2, lon2)
        cum.append(total_raw)

    if total_raw > 1e-6 and total_distance_miles > 0:
        scale = total_distance_miles / total_raw
        return [m * scale for m in cum]
    return cum


def _build_chunk_bboxes(
    geometry: list[list[float]],
    cum_miles: list[float],
    corridor_miles: float,
) -> list[tuple[float, float, float, float]]:
    n_pts = len(geometry)
    bboxes: list[tuple[float, float, float, float]] = []

    start_idx = 0
    chunk_start_mile = 0.0
    for idx in range(1, n_pts):
        mile = cum_miles[idx]
        is_last = idx == n_pts - 1
        if (mile - chunk_start_mile) >= CHUNK_TARGET_MILES or is_last:
            seg_pts = geometry[start_idx : idx + 1]
            min_lat = min(p[0] for p in seg_pts)
            max_lat = max(p[0] for p in seg_pts)
            min_lon = min(p[1] for p in seg_pts)
            max_lon = max(p[1] for p in seg_pts)
            mid_lat = 0.5 * (min_lat + max_lat)
            cos_lat = max(0.2, math.cos(math.radians(mid_lat)))
            lat_pad = corridor_miles / MILES_PER_DEG_LAT
            lon_pad = corridor_miles / (MILES_PER_DEG_LON_EQ * cos_lat)
            bboxes.append((
                min_lat - lat_pad,
                max_lat + lat_pad,
                min_lon - lon_pad,
                max_lon + lon_pad,
            ))
            start_idx = idx
            chunk_start_mile = mile

    return bboxes


def match_corridor_stations(
    geometry: list[list[float]],
    total_distance_miles: float,
    corridor_miles: float = 5.0,
    bucket_miles: float = 0.5,
    stations_override: list[StationDTO] | None = None,
) -> list[CorridorStation]:
    """Project active fuel stations within `corridor_miles` onto the route polyline."""
    if len(geometry) < 2 or total_distance_miles <= 0 or corridor_miles <= 0:
        return []

    cum_miles = _build_cumulative_miles(geometry, total_distance_miles)
    bboxes = _build_chunk_bboxes(geometry, cum_miles, corridor_miles)

    if stations_override is not None:
        all_min_lat = min(b[0] for b in bboxes)
        all_max_lat = max(b[1] for b in bboxes)
        all_min_lon = min(b[2] for b in bboxes)
        all_max_lon = max(b[3] for b in bboxes)
        candidates = [
            st
            for st in stations_override
            if all_min_lat <= st.latitude <= all_max_lat
            and all_min_lon <= st.longitude <= all_max_lon
        ]
    else:
        candidates = get_stations_in_bboxes(bboxes)

    if not candidates:
        return []

    # Precompute segment planar vectors relative to each segment's start latitude
    n_segs = len(geometry) - 1
    seg_ax = [0.0] * n_segs
    seg_ay = [0.0] * n_segs
    seg_dx = [0.0] * n_segs
    seg_dy = [0.0] * n_segs
    seg_len2 = [0.0] * n_segs
    seg_cos = [1.0] * n_segs
    seg_ref_lon = [0.0] * n_segs
    seg_ref_lat = [0.0] * n_segs
    seg_miles = [0.0] * n_segs
    seg_min_lat = [0.0] * n_segs
    seg_max_lat = [0.0] * n_segs
    seg_min_lon = [0.0] * n_segs
    seg_max_lon = [0.0] * n_segs

    for i in range(n_segs):
        lat1, lon1 = geometry[i]
        lat2, lon2 = geometry[i + 1]
        cos_lat = max(0.2, math.cos(math.radians(0.5 * (lat1 + lat2))))
        ax = 0.0
        ay = 0.0
        dx = (lon2 - lon1) * MILES_PER_DEG_LON_EQ * cos_lat
        dy = (lat2 - lat1) * MILES_PER_DEG_LAT
        seg_ref_lat[i] = lat1
        seg_ref_lon[i] = lon1
        seg_cos[i] = cos_lat
        seg_dx[i] = dx
        seg_dy[i] = dy
        seg_len2[i] = dx * dx + dy * dy
        seg_miles[i] = cum_miles[i + 1] - cum_miles[i]
        pad_lat = corridor_miles / MILES_PER_DEG_LAT
        pad_lon = corridor_miles / (MILES_PER_DEG_LON_EQ * cos_lat)
        seg_min_lat[i] = min(lat1, lat2) - pad_lat
        seg_max_lat[i] = max(lat1, lat2) + pad_lat
        seg_min_lon[i] = min(lon1, lon2) - pad_lon
        seg_max_lon[i] = max(lon1, lon2) + pad_lon

    # Index segments by chunk so each candidate only tests nearby segments
    chunk_ranges: list[tuple[int, int, float, float, float, float]] = []
    seg_start = 0
    chunk_start_mile = 0.0
    for i in range(n_segs):
        mile = cum_miles[i + 1]
        is_last = i == n_segs - 1
        if (mile - chunk_start_mile) >= CHUNK_TARGET_MILES or is_last:
            c_min_lat = min(seg_min_lat[k] for k in range(seg_start, i + 1))
            c_max_lat = max(seg_max_lat[k] for k in range(seg_start, i + 1))
            c_min_lon = min(seg_min_lon[k] for k in range(seg_start, i + 1))
            c_max_lon = max(seg_max_lon[k] for k in range(seg_start, i + 1))
            chunk_ranges.append((seg_start, i + 1, c_min_lat, c_max_lat, c_min_lon, c_max_lon))
            seg_start = i + 1
            chunk_start_mile = mile

    corridor_sq = corridor_miles * corridor_miles
    matched: list[CorridorStation] = []

    for st in candidates:
        slat = st.latitude
        slon = st.longitude
        best_d2 = corridor_sq + 1e-9
        best_mile = -1.0

        for seg_start, seg_end, c_min_lat, c_max_lat, c_min_lon, c_max_lon in chunk_ranges:
            if slat < c_min_lat or slat > c_max_lat or slon < c_min_lon or slon > c_max_lon:
                continue
            for i in range(seg_start, seg_end):
                if (
                    slat < seg_min_lat[i]
                    or slat > seg_max_lat[i]
                    or slon < seg_min_lon[i]
                    or slon > seg_max_lon[i]
                ):
                    continue
                px = (slon - seg_ref_lon[i]) * MILES_PER_DEG_LON_EQ * seg_cos[i]
                py = (slat - seg_ref_lat[i]) * MILES_PER_DEG_LAT
                l2 = seg_len2[i]
                if l2 <= 1e-12:
                    t = 0.0
                else:
                    t = (px * seg_dx[i] + py * seg_dy[i]) / l2
                    if t < 0.0:
                        t = 0.0
                    elif t > 1.0:
                        t = 1.0
                proj_x = t * seg_dx[i]
                proj_y = t * seg_dy[i]
                d2 = (px - proj_x) ** 2 + (py - proj_y) ** 2
                if d2 < best_d2:
                    best_d2 = d2
                    best_mile = cum_miles[i] + t * seg_miles[i]

        if best_mile >= 0.0 and best_d2 <= corridor_sq:
            detour = math.sqrt(best_d2)
            if 0.0 < best_mile < total_distance_miles:
                matched.append(
                    CorridorStation(
                        station=st,
                        route_mile=best_mile,
                        detour_miles=detour,
                    )
                )

    matched.sort(key=lambda c: (c.route_mile, c.station.retail_price, c.detour_miles, c.station.opis_id))

    if bucket_miles > 0 and len(matched) > 1:
        thinned: list[CorridorStation] = []
        best_in_bucket: CorridorStation = matched[0]
        best_bucket = int(best_in_bucket.route_mile // bucket_miles)
        for item in matched[1:]:
            bucket = int(item.route_mile // bucket_miles)
            if bucket == best_bucket:
                if (item.station.retail_price, item.detour_miles, item.station.opis_id) < (
                    best_in_bucket.station.retail_price,
                    best_in_bucket.detour_miles,
                    best_in_bucket.station.opis_id,
                ):
                    best_in_bucket = item
            else:
                thinned.append(best_in_bucket)
                best_in_bucket = item
                best_bucket = bucket
        thinned.append(best_in_bucket)
        return thinned

    return matched
