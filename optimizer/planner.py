from __future__ import annotations

import math
from dataclasses import dataclass

from optimizer.corridor import CorridorStation

EPS = 1e-9
COST_TIE_TOLERANCE_USD = 0.01


class InfeasibleRouteError(ValueError):
    """Raised when the vehicle cannot complete the route within its max range."""


@dataclass(frozen=True)
class PlannedFuelStop:
    station_id: int
    name: str
    address: str
    city: str
    state: str
    latitude: float
    longitude: float
    geocode_precision: str
    route_mile: float
    distance_from_route_miles: float
    retail_price_usd: float
    gallons_to_buy: float
    stop_cost_usd: float


@dataclass(frozen=True)
class FuelPlanResult:
    total_distance_miles: float
    vehicle_max_range_miles: float
    vehicle_mpg: float
    initial_fuel_gallons: float
    initial_fuel_price_usd: float
    initial_fuel_cost_usd: float
    fuel_stops: list[PlannedFuelStop]
    total_gallons_purchased: float
    total_gallons_consumed: float
    total_fuel_cost_usd: float


class _SparseTableMin:
    """O(N log N) build, O(1) range-minimum query over station prices."""

    def __init__(self, values: list[float]) -> None:
        self.n = len(values)
        self.table: list[list[int]] = []
        if self.n == 0:
            return
        # Store indices so tie-breaking on lower detour/index is deterministic
        self.values = values
        k_max = self.n.bit_length()
        self.table = [list(range(self.n))]
        step = 1
        while (1 << step) <= self.n:
            prev = self.table[step - 1]
            half = 1 << (step - 1)
            row = [
                prev[i] if values[prev[i]] <= values[prev[i + half]] else prev[i + half]
                for i in range(self.n - (1 << step) + 1)
            ]
            self.table.append(row)
            step += 1

    def argmin(self, left: int, right_inclusive: int) -> int:
        length = right_inclusive - left + 1
        k = length.bit_length() - 1
        row = self.table[k]
        i1 = row[left]
        i2 = row[right_inclusive - (1 << k) + 1]
        return i1 if self.values[i1] <= self.values[i2] else i2


@dataclass
class _Node:
    mile: float
    price: float
    candidate: CorridorStation | None  # None for start (0) and destination (D)
    detour: float


def _reconstruct_exact_plan(
    nodes: list[_Node],
    stop_indices: list[int],
    dest_idx: int,
    max_range_miles: float,
    mpg: float,
    tank_capacity: float,
) -> tuple[float, list[tuple[int, float]], float]:
    """Given a valid sequence of visited station indices from start to dest,
    compute the exact minimum-cost physical refueling quantities with 0 leftover fuel.
    Returns (total_cost_usd, [(node_idx, gallons_bought), ...], total_gallons).
    """
    seq = [0] + stop_indices + [dest_idx]
    tank = 0.0
    purchases: list[tuple[int, float]] = []
    total_cost = 0.0
    total_gallons = 0.0

    for pos, cur_idx in enumerate(seq[:-1]):
        cur_node = nodes[cur_idx]
        next_idx = seq[pos + 1]
        next_node = nodes[next_idx]

        # Look ahead for the first strictly cheaper station directly reachable on one tank
        cheaper_idx: int | None = None
        for future_idx in seq[pos + 1 : -1]:
            if nodes[future_idx].mile - cur_node.mile > max_range_miles + EPS:
                break
            if nodes[future_idx].price < cur_node.price - 1e-12:
                cheaper_idx = future_idx
                break

        if cheaper_idx is not None:
            target_fuel = (nodes[cheaper_idx].mile - cur_node.mile) / mpg
        else:
            target_fuel = min(
                tank_capacity,
                (nodes[dest_idx].mile - cur_node.mile) / mpg,
            )

        buy = max(0.0, target_fuel - tank)
        if buy > 1e-7:
            purchases.append((cur_idx, buy))
            total_cost += buy * cur_node.price
            total_gallons += buy
            tank += buy

        leg_fuel = (next_node.mile - cur_node.mile) / mpg
        tank -= leg_fuel
        if tank < -1e-4:
            raise InfeasibleRouteError('Reconstructed plan ran out of fuel.')

    return total_cost, purchases, total_gallons


def plan_optimal_fuel_stops(
    total_distance_miles: float,
    corridor_stations: list[CorridorStation],
    start_price_usd: float,
    max_range_miles: float = 500.0,
    mpg: float = 10.0,
    bucket_miles: float = 0.0,
) -> FuelPlanResult:
    """Compute the globally cost-optimal multi-stop fuel plan under tank capacity."""
    if total_distance_miles < 0:
        raise ValueError('total_distance_miles must be non-negative.')
    if max_range_miles <= 0:
        raise ValueError('max_range_miles must be positive.')
    if mpg <= 0:
        raise ValueError('mpg must be positive.')

    total_consumed = total_distance_miles / mpg
    if total_distance_miles <= EPS:
        return FuelPlanResult(
            total_distance_miles=0.0,
            vehicle_max_range_miles=max_range_miles,
            vehicle_mpg=mpg,
            initial_fuel_gallons=0.0,
            initial_fuel_price_usd=start_price_usd,
            initial_fuel_cost_usd=0.0,
            fuel_stops=[],
            total_gallons_purchased=0.0,
            total_gallons_consumed=0.0,
            total_fuel_cost_usd=0.0,
        )

    tank_capacity = max_range_miles / mpg

    # Short trip completable on a single starting fill (0 intermediate stops)
    if total_distance_miles <= max_range_miles + EPS:
        # Check if stopping at an even cheaper station along the short route saves money
        best_cost = total_consumed * start_price_usd
        best_stops: list[PlannedFuelStop] = []
        best_init_gal = total_consumed
        best_init_cost = best_cost

        cheaper_candidates = [
            c for c in corridor_stations if c.station.retail_price < start_price_usd - 1e-9
        ]
        if cheaper_candidates:
            cheapest = min(
                cheaper_candidates,
                key=lambda c: (c.station.retail_price, c.detour_miles, c.station.opis_id),
            )
            to_station_gal = cheapest.route_mile / mpg
            from_station_gal = (total_distance_miles - cheapest.route_mile) / mpg
            split_cost = (
                to_station_gal * start_price_usd
                + from_station_gal * cheapest.station.retail_price
            )
            if split_cost + COST_TIE_TOLERANCE_USD < best_cost:
                best_cost = split_cost
                best_init_gal = to_station_gal
                best_init_cost = to_station_gal * start_price_usd
                best_stops = [
                    PlannedFuelStop(
                        station_id=cheapest.station.opis_id,
                        name=cheapest.station.name,
                        address=cheapest.station.address,
                        city=cheapest.station.city,
                        state=cheapest.station.state,
                        latitude=cheapest.station.latitude,
                        longitude=cheapest.station.longitude,
                        geocode_precision=cheapest.station.geocode_precision,
                        route_mile=round(cheapest.route_mile, 2),
                        distance_from_route_miles=round(cheapest.detour_miles, 2),
                        retail_price_usd=round(cheapest.station.retail_price, 4),
                        gallons_to_buy=round(from_station_gal, 3),
                        stop_cost_usd=round(
                            from_station_gal * cheapest.station.retail_price, 2
                        ),
                    )
                ]

        return FuelPlanResult(
            total_distance_miles=round(total_distance_miles, 2),
            vehicle_max_range_miles=max_range_miles,
            vehicle_mpg=mpg,
            initial_fuel_gallons=round(best_init_gal, 3),
            initial_fuel_price_usd=round(start_price_usd, 4),
            initial_fuel_cost_usd=round(best_init_cost, 2),
            fuel_stops=best_stops,
            total_gallons_purchased=round(best_init_gal + sum(s.gallons_to_buy for s in best_stops), 3),
            total_gallons_consumed=round(total_consumed, 3),
            total_fuel_cost_usd=round(best_cost, 2),
        )

    # Optional thinning for huge candidate lists while preserving cheapest per bucket
    ordered = sorted(
        corridor_stations,
        key=lambda c: (c.route_mile, c.station.retail_price, c.detour_miles, c.station.opis_id),
    )
    if bucket_miles > 0 and len(ordered) > 1:
        thinned: list[CorridorStation] = []
        best = ordered[0]
        best_b = int(best.route_mile // bucket_miles)
        for item in ordered[1:]:
            b = int(item.route_mile // bucket_miles)
            if b == best_b:
                if (item.station.retail_price, item.detour_miles, item.station.opis_id) < (
                    best.station.retail_price,
                    best.detour_miles,
                    best.station.opis_id,
                ):
                    best = item
            else:
                thinned.append(best)
                best = item
                best_b = b
        thinned.append(best)
        ordered = thinned

    # Filter strictly to (0, total_distance_miles)
    stations = [
        c for c in ordered if EPS < c.route_mile < total_distance_miles - EPS
    ]
    if not stations:
        raise InfeasibleRouteError(
            f'No fuel stations found along the {total_distance_miles:.1f}-mile route corridor.'
        )

    # Build node list: 0 = start, 1..N = corridor stations, N+1 = destination
    nodes: list[_Node] = [_Node(mile=0.0, price=start_price_usd, candidate=None, detour=0.0)]
    for c in stations:
        nodes.append(
            _Node(
                mile=c.route_mile,
                price=c.station.retail_price,
                candidate=c,
                detour=c.detour_miles,
            )
        )
    dest_idx = len(nodes)
    nodes.append(_Node(mile=total_distance_miles, price=0.0, candidate=None, detour=0.0))

    n_stations = len(stations)  # indices 1..n_stations
    miles = [node.mile for node in nodes]
    prices = [node.price for node in nodes]

    # Verify max gap across all nodes doesn't exceed max_range_miles
    for i in range(dest_idx):
        if miles[i + 1] - miles[i] > max_range_miles + EPS:
            raise InfeasibleRouteError(
                f'No reachable fuel station within {max_range_miles:.0f} miles '
                f'after mile {miles[i]:.1f} (next point at mile {miles[i + 1]:.1f}).'
            )

    # RMQ over station prices (indices 1..n_stations)
    station_prices = [prices[i] for i in range(1, n_stations + 1)]
    rmq = _SparseTableMin(station_prices)

    # Precompute reachable station window [reach_left[i], reach_right[i]] for every station i
    # Two-pointer sweep in O(N)
    from bisect import bisect_left, bisect_right

    # Exact two-state DP for station nodes 0..n_stations:
    # dp_full[i]: min cost to reach node i and depart i with a FULL tank (tank_capacity)
    # dp_empty[i]: min cost to reach node i with 0 gallons remaining
    inf = float('inf')
    dp_full = [inf] * (n_stations + 1)
    dp_empty = [inf] * (n_stations + 1)
    stops_full = [10**9] * (n_stations + 1)
    stops_empty = [10**9] * (n_stations + 1)
    detour_full = [inf] * (n_stations + 1)
    detour_empty = [inf] * (n_stations + 1)
    parent_full: list[tuple[str, int, int | None] | None] = [None] * (n_stations + 1)
    parent_empty: list[tuple[str, int, int | None] | None] = [None] * (n_stations + 1)

    dp_full[0] = tank_capacity * start_price_usd
    dp_empty[0] = 0.0
    stops_full[0] = 0
    stops_empty[0] = 0
    detour_full[0] = 0.0
    detour_empty[0] = 0.0
    parent_full[0] = ('start', -1, None)
    parent_empty[0] = ('start', -1, None)

    def _is_better(
        cand_cost: float,
        cand_stops: int,
        cand_detour: float,
        cur_cost: float,
        cur_stops: int,
        cur_detour: float,
    ) -> bool:
        if cand_cost < cur_cost - 1e-7:
            return True
        if abs(cand_cost - cur_cost) <= 1e-7:
            if cand_stops < cur_stops:
                return True
            if cand_stops == cur_stops and cand_detour < cur_detour - 1e-9:
                return True
        return False

    for i in range(n_stations + 1):
        mi = miles[i]
        pi = prices[i]
        dfi = dp_full[i]
        dei = dp_empty[i]

        # 1. Direct edges i -> j (for stations j > i within max_range_miles)
        j = i + 1
        while j <= n_stations and miles[j] - mi <= max_range_miles + EPS:
            need = (miles[j] - mi) / mpg
            pj = prices[j]
            dj = nodes[j].detour

            if pi <= pj + 1e-12:
                # Depart i with FULL tank, arrive at j with (C - need), top up `need` at j
                if dfi < inf:
                    cand_cost = dfi + need * pj
                    cand_stops = stops_full[i] + 1
                    cand_detour = detour_full[i] + dj
                    if _is_better(
                        cand_cost, cand_stops, cand_detour,
                        dp_full[j], stops_full[j], detour_full[j],
                    ):
                        dp_full[j] = cand_cost
                        stops_full[j] = cand_stops
                        detour_full[j] = cand_detour
                        parent_full[j] = ('full_to_full', i, None)
            else:
                # pi > pj: depart i with exact `need`, arrive EMPTY at cheaper j
                if dei < inf:
                    # 1a. Arrive empty at j (so j can depart with partial/exact fuel)
                    cand_empty_cost = dei + need * pi
                    cand_empty_stops = stops_empty[i] + 1
                    cand_empty_detour = detour_empty[i] + dj
                    if _is_better(
                        cand_empty_cost, cand_empty_stops, cand_empty_detour,
                        dp_empty[j], stops_empty[j], detour_empty[j],
                    ):
                        dp_empty[j] = cand_empty_cost
                        stops_empty[j] = cand_empty_stops
                        detour_empty[j] = cand_empty_detour
                        parent_empty[j] = ('empty_to_empty', i, None)

                    # 1b. Or fill FULL at cheaper j after arriving empty
                    cand_full_cost = cand_empty_cost + tank_capacity * pj
                    if _is_better(
                        cand_full_cost, cand_empty_stops, cand_empty_detour,
                        dp_full[j], stops_full[j], detour_full[j],
                    ):
                        dp_full[j] = cand_full_cost
                        stops_full[j] = cand_empty_stops
                        detour_full[j] = cand_empty_detour
                        parent_full[j] = ('empty_to_full', i, None)

            j += 1

        # 2. Bridged transitions i -> mid -> k where dist(i, k) > R and dist(mid, k) <= R
        # When departing i FULL and buying ONLY enough at expensive intermediate stop `mid`
        # to arrive EMPTY at cheaper k, fuel bought at `mid` is identically (dist(i, k)/mpg - C),
        # independent of `mid` in [miles[k] - R, miles[i] + R]. Minimized by cheapest `mid`.
        if dfi < inf and i < n_stations:
            # k must satisfy miles[k] - miles[i] > max_range_miles
            k = bisect_right(miles, mi + max_range_miles + EPS, lo=i + 1, hi=n_stations + 1)
            # Reachable upper bound from i is right_i = k - 1; maintain right_k as k increases
            right_k = k - 1
            while k <= n_stations and right_k >= i + 1:
                mk = miles[k]
                pk = prices[k]
                dk = nodes[k].detour
                # Advance left pointer for stations that can reach k
                # Valid mid indices satisfy mid >= i + 1 and miles[mid] >= mk - max_range_miles
                left_mid = bisect_left(miles, mk - max_range_miles - EPS, lo=i + 1, hi=right_k + 1)
                if left_mid <= right_k:
                    # Query cheapest station in [left_mid, right_k] (1-based -> 0-based for rmq)
                    best_mid = rmq.argmin(left_mid - 1, right_k - 1) + 1
                    pmid = prices[best_mid]
                    if pmid > pk + 1e-12:
                        extra_at_mid = (mk - mi) / mpg - tank_capacity
                        if extra_at_mid > EPS:
                            cand_empty_k = dfi + extra_at_mid * pmid
                            cand_stops_k = stops_full[i] + 1
                            cand_detour_k = detour_full[i] + dk
                            if _is_better(
                                cand_empty_k, cand_stops_k, cand_detour_k,
                                dp_empty[k], stops_empty[k], detour_empty[k],
                            ):
                                dp_empty[k] = cand_empty_k
                                stops_empty[k] = cand_stops_k
                                detour_empty[k] = cand_detour_k
                                parent_empty[k] = ('bridge_to_empty', i, best_mid)

                            cand_full_k = cand_empty_k + tank_capacity * pk
                            if _is_better(
                                cand_full_k, cand_stops_k, cand_detour_k,
                                dp_full[k], stops_full[k], detour_full[k],
                            ):
                                dp_full[k] = cand_full_k
                                stops_full[k] = cand_stops_k
                                detour_full[k] = cand_detour_k
                                parent_full[k] = ('bridge_to_full', i, best_mid)
                k += 1
                if k <= n_stations:
                    while right_k >= i + 1 and miles[k] - miles[right_k] > max_range_miles + EPS:
                        right_k -= 1

    # Finalize at destination T (index = dest_idx) with exact 0 leftover fuel.
    # Complete cases for the final leg to T:
    #   A1: Arrive empty at last stop i (dp_empty[i]), buy exact need(i, T) at i.
    #   B : Single-stop bridge 0 -> mid -> T when R < D <= 2R (leaving 0 full, buying extra at mid).
    #   C : Bridged last leg i -> mid -> T when R < dist(i, T) <= 2R (leaving i full, buying extra at mid).
    best_total_cost = inf
    best_total_stops = 10**9
    best_total_detour = inf
    best_stop_path: list[int] = []

    for i in range(1, n_stations + 1):
        dist_to_dest = total_distance_miles - miles[i]
        if dist_to_dest > max_range_miles + EPS:
            continue
        need_final = dist_to_dest / mpg
        pi = prices[i]
        di = nodes[i].detour

        if dp_empty[i] < inf:
            cand_cost = dp_empty[i] + need_final * pi
            cand_stops = stops_empty[i]
            cand_detour = detour_empty[i]
            if _is_better(
                cand_cost, cand_stops, cand_detour,
                best_total_cost, best_total_stops, best_total_detour,
            ):
                best_total_cost = cand_cost
                best_total_stops = cand_stops
                best_total_detour = cand_detour
                best_stop_path = _trace_path(parent_full, parent_empty, i, use_full=False)

    # Candidate B: Bridged last leg 0 -> mid -> T (when R < D <= 2*R)
    if total_distance_miles <= 2.0 * max_range_miles + EPS and n_stations >= 1:
        left_mid = bisect_left(miles, total_distance_miles - max_range_miles - EPS, lo=1, hi=n_stations + 1)
        right_mid = bisect_right(miles, max_range_miles + EPS, lo=1, hi=n_stations + 1) - 1
        if left_mid <= right_mid:
            best_mid = rmq.argmin(left_mid - 1, right_mid - 1) + 1
            extra = (total_distance_miles / mpg) - tank_capacity
            if extra > EPS:
                cand_cost = dp_full[0] + extra * prices[best_mid]
                cand_stops = 1
                cand_detour = nodes[best_mid].detour
                if _is_better(
                    cand_cost, cand_stops, cand_detour,
                    best_total_cost, best_total_stops, best_total_detour,
                ):
                    best_total_cost = cand_cost
                    best_total_stops = cand_stops
                    best_total_detour = cand_detour
                    best_stop_path = [best_mid]

    # Candidate C: Bridged last leg i -> mid -> T (for stations i >= 1 with dist(i, T) > R)
    for i in range(1, n_stations + 1):
        dfi = dp_full[i]
        if dfi >= inf:
            continue
        mi = miles[i]
        if total_distance_miles - mi > 2.0 * max_range_miles + EPS:
            continue
        left_mid = bisect_left(
            miles, total_distance_miles - max_range_miles - EPS, lo=i + 1, hi=n_stations + 1
        )
        right_mid = bisect_right(
            miles, mi + max_range_miles + EPS, lo=i + 1, hi=n_stations + 1
        ) - 1
        if left_mid <= right_mid:
            best_mid = rmq.argmin(left_mid - 1, right_mid - 1) + 1
            extra = (total_distance_miles - mi) / mpg - tank_capacity
            if extra > EPS:
                cand_cost = dfi + extra * prices[best_mid]
                cand_stops = stops_full[i] + 1
                cand_detour = detour_full[i] + nodes[best_mid].detour
                if _is_better(
                    cand_cost, cand_stops, cand_detour,
                    best_total_cost, best_total_stops, best_total_detour,
                ):
                    best_total_cost = cand_cost
                    best_total_stops = cand_stops
                    best_total_detour = cand_detour
                    best_stop_path = _trace_path(parent_full, parent_empty, i, use_full=True) + [best_mid]

    if best_stop_path == [] or best_total_cost >= inf:
        raise InfeasibleRouteError(
            f'No feasible fueling plan found for {total_distance_miles:.1f} miles '
            f'with {max_range_miles:.0f}-mile vehicle range.'
        )

    # Deduplicate and sort stop path strictly by mile, then compute exact physical refills
    clean_path = sorted(set(best_stop_path))
    exact_cost, purchases, total_gallons = _reconstruct_exact_plan(
        nodes=nodes,
        stop_indices=clean_path,
        dest_idx=dest_idx,
        max_range_miles=max_range_miles,
        mpg=mpg,
        tank_capacity=tank_capacity,
    )

    initial_gallons = 0.0
    initial_cost = 0.0
    planned_stops: list[PlannedFuelStop] = []

    for node_idx, gallons in purchases:
        gallons_r = round(gallons, 4)
        if node_idx == 0:
            initial_gallons = gallons_r
            initial_cost = round(gallons * start_price_usd, 2)
        else:
            cand = nodes[node_idx].candidate
            assert cand is not None
            planned_stops.append(
                PlannedFuelStop(
                    station_id=cand.station.opis_id,
                    name=cand.station.name,
                    address=cand.station.address,
                    city=cand.station.city,
                    state=cand.station.state,
                    latitude=cand.station.latitude,
                    longitude=cand.station.longitude,
                    geocode_precision=cand.station.geocode_precision,
                    route_mile=round(cand.route_mile, 2),
                    distance_from_route_miles=round(cand.detour_miles, 2),
                    retail_price_usd=round(cand.station.retail_price, 4),
                    gallons_to_buy=round(gallons, 3),
                    stop_cost_usd=round(gallons * cand.station.retail_price, 2),
                )
            )

    return FuelPlanResult(
        total_distance_miles=round(total_distance_miles, 2),
        vehicle_max_range_miles=max_range_miles,
        vehicle_mpg=mpg,
        initial_fuel_gallons=round(initial_gallons, 3),
        initial_fuel_price_usd=round(start_price_usd, 4),
        initial_fuel_cost_usd=round(initial_cost, 2),
        fuel_stops=planned_stops,
        total_gallons_purchased=round(total_gallons, 3),
        total_gallons_consumed=round(total_consumed, 3),
        total_fuel_cost_usd=round(exact_cost, 2),
    )


def _trace_path(
    parent_full: list[tuple[str, int, int | None] | None],
    parent_empty: list[tuple[str, int, int | None] | None],
    idx: int,
    use_full: bool,
) -> list[int]:
    path: list[int] = []
    cur = idx
    guard = 0
    while cur > 0 and guard < 10000:
        path.append(cur)
        entry = parent_full[cur] if use_full else parent_empty[cur]
        if entry is None:
            break
        kind, prev_idx, mid_idx = entry
        if kind == 'full_to_full':
            cur = prev_idx
            use_full = True
        elif kind in ('empty_to_empty', 'empty_to_full'):
            cur = prev_idx
            use_full = False
        elif kind in ('bridge_to_empty', 'bridge_to_full'):
            if mid_idx is not None:
                path.append(mid_idx)
            cur = prev_idx
            use_full = True
        else:
            break
        guard += 1
    path.reverse()
    return path
