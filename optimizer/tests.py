import math
import random
import time

from django.test import TestCase

from optimizer.corridor import CorridorStation, match_corridor_stations
from optimizer.planner import InfeasibleRouteError, plan_optimal_fuel_stops
from stations.services import StationDTO


def _make_station(
    opis_id: int,
    mile: float,
    price: float,
    lat: float = 35.0,
    lon: float = -100.0,
    detour: float = 0.2,
) -> CorridorStation:
    return CorridorStation(
        station=StationDTO(
            opis_id=opis_id,
            name=f'STATION #{opis_id}',
            address=f'I-40, EXIT {int(mile)}',
            city='TestCity',
            state='OK',
            retail_price=price,
            latitude=lat,
            longitude=lon,
            geocode_precision='city_centroid',
        ),
        route_mile=mile,
        detour_miles=detour,
    )


def _brute_force_optimal_cost(
    total_distance: float,
    corridor_stations: list[CorridorStation],
    start_price: float,
    max_range: float = 500.0,
    mpg: float = 10.0,
) -> float:
    """Exact reference solver: shortest path over all valid station subsets
    (exact forward greedy refill per sequence) on small graphs for ground-truth verification.
    """
    ordered = sorted(corridor_stations, key=lambda c: c.route_mile)
    nodes = [(0.0, start_price)] + [(c.route_mile, c.station.retail_price) for c in ordered]
    dest_idx = len(nodes)
    nodes.append((total_distance, 0.0))
    tank_cap = max_range / mpg

    def seq_cost(seq: list[int]) -> float:
        full = [0] + seq + [dest_idx]
        tank = 0.0
        cost = 0.0
        for pos, cur in enumerate(full[:-1]):
            m_cur, p_cur = nodes[cur]
            nxt = full[pos + 1]
            m_nxt, _ = nodes[nxt]
            cheaper = None
            for fut in full[pos + 1 : -1]:
                if nodes[fut][0] - m_cur > max_range + 1e-9:
                    break
                if nodes[fut][1] < p_cur - 1e-12:
                    cheaper = fut
                    break
            if cheaper is not None:
                target = (nodes[cheaper][0] - m_cur) / mpg
            else:
                target = min(tank_cap, (total_distance - m_cur) / mpg)
            buy = max(0.0, target - tank)
            cost += buy * p_cur
            tank = tank + buy - (m_nxt - m_cur) / mpg
            if tank < -1e-6:
                return float('inf')
        return cost

    best = float('inf')

    def dfs(last_idx: int, path: list[int]) -> None:
        nonlocal best
        last_mile = nodes[last_idx][0]
        if total_distance - last_mile <= max_range + 1e-9:
            best = min(best, seq_cost(path))
        for nxt in range(last_idx + 1, dest_idx):
            if nodes[nxt][0] - last_mile > max_range + 1e-9:
                break
            path.append(nxt)
            dfs(nxt, path)
            path.pop()

    dfs(0, [])
    return best


class CorridorMatchingTests(TestCase):
    def test_projects_stations_accurately_and_excludes_outside_corridor(self):
        geometry = [[35.0, -100.0 + i * 0.1] for i in range(61)]
        total_dist = 341.0

        near_st = StationDTO(1, 'ON ROUTE', 'I-40', 'TownA', 'OK', 3.10, 35.04, -98.5, 'city_centroid')
        edge_st = StationDTO(2, 'CORRIDOR EDGE', 'I-40', 'TownB', 'OK', 3.20, 35.06, -97.5, 'city_centroid')
        far_st = StationDTO(3, 'TOO FAR', 'US-99', 'TownC', 'OK', 2.50, 35.50, -98.5, 'city_centroid')

        matched = match_corridor_stations(
            geometry=geometry,
            total_distance_miles=total_dist,
            corridor_miles=5.0,
            stations_override=[near_st, edge_st, far_st],
        )
        self.assertEqual([c.station.opis_id for c in matched], [1, 2])
        self.assertGreater(matched[0].route_mile, 50.0)
        self.assertLess(matched[0].route_mile, matched[1].route_mile)
        self.assertAlmostEqual(matched[0].detour_miles, 2.76, delta=0.3)
        self.assertAlmostEqual(matched[1].detour_miles, 4.14, delta=0.3)

    def test_fast_corridor_matching_on_coast_to_coast_polyline(self):
        steps = 5600
        geometry = [
            [34.05 + (40.71 - 34.05) * (i / steps), -118.24 + (-74.00 + 118.24) * (i / steps)]
            for i in range(steps + 1)
        ]
        stations = [
            StationDTO(
                opis_id=i + 1,
                name=f'S{i}',
                address='I-40',
                city='City',
                state='TX',
                retail_price=2.8 + (i % 10) * 0.1,
                latitude=34.05 + (40.71 - 34.05) * (i / 400.0) + ((i % 3) - 1) * 0.02,
                longitude=-118.24 + (-74.00 + 118.24) * (i / 400.0),
                geocode_precision='city_centroid',
            )
            for i in range(401)
        ]

        t0 = time.perf_counter()
        matched = match_corridor_stations(
            geometry=geometry,
            total_distance_miles=2790.0,
            corridor_miles=5.0,
            stations_override=stations,
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        self.assertGreater(len(matched), 300)
        self.assertLess(elapsed_ms, 250.0, f'Corridor matching too slow: {elapsed_ms:.1f} ms')


class FuelPlannerOptimalityTests(TestCase):
    def test_short_trip_zero_stops(self):
        plan = plan_optimal_fuel_stops(
            total_distance_miles=320.0,
            corridor_stations=[_make_station(1, 200.0, 4.00)],
            start_price_usd=3.25,
            max_range_miles=500.0,
            mpg=10.0,
        )
        self.assertEqual(plan.fuel_stops, [])
        self.assertAlmostEqual(plan.total_gallons_consumed, 32.0, places=3)
        self.assertAlmostEqual(plan.total_fuel_cost_usd, 32.0 * 3.25, places=2)

    def test_cheap_expensive_cheap_mandatory_stop_counterexample(self):
        # 0 ($2.00) -> 300 ($4.50, MUST stop because 550 > 500) -> 550 ($2.00) -> 1000
        # Optimal: buy 50 gal @ 0 ($100), 5 gal @ 300 ($22.50), 45 gal @ 550 ($90) => $212.50
        stations = [
            _make_station(1, 300.0, 4.50),
            _make_station(2, 550.0, 2.00),
        ]
        plan = plan_optimal_fuel_stops(
            total_distance_miles=1000.0,
            corridor_stations=stations,
            start_price_usd=2.00,
        )
        self.assertAlmostEqual(plan.total_fuel_cost_usd, 212.50, places=2)
        self.assertAlmostEqual(plan.total_gallons_purchased, 100.0, places=3)
        self.assertEqual([s.station_id for s in plan.fuel_stops], [1, 2])
        self.assertAlmostEqual(plan.fuel_stops[0].gallons_to_buy, 5.0, places=2)
        self.assertAlmostEqual(plan.fuel_stops[1].gallons_to_buy, 45.0, places=2)

    def test_expensive_cheap_expensive_dest_counterexample(self):
        # 0 ($4.00) -> 250 ($2.50) -> 550 ($4.00) -> 900
        # Optimal: buy 25 gal @ 0 ($100), fill 50 gal @ 250 ($125), buy 15 gal @ 550 ($60) => $285.00
        stations = [
            _make_station(1, 250.0, 2.50),
            _make_station(2, 550.0, 4.00),
        ]
        plan = plan_optimal_fuel_stops(
            total_distance_miles=900.0,
            corridor_stations=stations,
            start_price_usd=4.00,
        )
        self.assertAlmostEqual(plan.total_fuel_cost_usd, 285.00, places=2)
        self.assertAlmostEqual(plan.total_gallons_purchased, 90.0, places=3)

    def test_infeasible_route_gap_raises_error(self):
        stations = [
            _make_station(1, 200.0, 3.10),
            _make_station(2, 710.0, 3.20),
            _make_station(3, 1000.0, 3.00),
        ]
        with self.assertRaises(InfeasibleRouteError):
            plan_optimal_fuel_stops(
                total_distance_miles=1200.0,
                corridor_stations=stations,
                start_price_usd=3.15,
                max_range_miles=500.0,
            )

    def test_deterministic_tie_breaking_prefers_fewer_stops_and_lower_detour(self):
        # Station 1 at 200 is expensive ($3.80); stations 2 and 3 at 400 are tied at $3.00.
        # Single stop at 400 costs $260 (1 stop); stopping at 200+400 costs $280+ (2 stops).
        # Between tied stations 2 (detour=2.0) and 3 (detour=0.3), station 3 wins.
        stations = [
            _make_station(1, 200.0, 3.80, detour=0.5),
            _make_station(2, 400.0, 3.00, detour=2.0),
            _make_station(3, 400.0, 3.00, detour=0.3),
        ]
        plan = plan_optimal_fuel_stops(
            total_distance_miles=800.0,
            corridor_stations=stations,
            start_price_usd=3.50,
        )
        self.assertEqual(len(plan.fuel_stops), 1)
        self.assertEqual(plan.fuel_stops[0].station_id, 3)
        self.assertAlmostEqual(plan.total_fuel_cost_usd, 260.00, places=2)

    def test_matches_brute_force_optimal_solver_on_50_random_trips(self):
        rng = random.Random(20261220)
        for trial in range(50):
            n_stations = rng.randint(6, 13)
            miles = []
            cur = 0.0
            for _ in range(n_stations):
                cur += rng.uniform(120.0, 360.0)
                miles.append(round(cur, 1))
            total_dist = round(miles[-1] + rng.uniform(150.0, 420.0), 1)
            stations = [
                _make_station(idx + 1, m, round(rng.uniform(2.20, 5.50), 3))
                for idx, m in enumerate(miles)
            ]
            start_price = round(rng.uniform(2.20, 5.50), 3)

            expected = _brute_force_optimal_cost(
                total_distance=total_dist,
                corridor_stations=stations,
                start_price=start_price,
                max_range=500.0,
                mpg=10.0,
            )
            if not math.isfinite(expected):
                with self.assertRaises(InfeasibleRouteError, msg=f'trial={trial}'):
                    plan_optimal_fuel_stops(total_dist, stations, start_price)
            else:
                plan = plan_optimal_fuel_stops(total_dist, stations, start_price)
                self.assertAlmostEqual(
                    plan.total_fuel_cost_usd,
                    expected,
                    places=1,
                    msg=f'trial={trial} dist={total_dist} expected={expected:.4f} got={plan.total_fuel_cost_usd:.4f}',
                )
                self.assertAlmostEqual(
                    plan.total_gallons_purchased,
                    total_dist / 10.0,
                    places=2,
                    msg=f'trial={trial} gallons mismatch',
                )
