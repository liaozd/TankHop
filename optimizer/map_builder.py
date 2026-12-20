from __future__ import annotations

from typing import Any

import polyline as polyline_lib

from optimizer.planner import FuelPlanResult
from routing.geocoder import ResolvedLocation
from routing.services import RouteResult


def build_route_geojson(
    start: ResolvedLocation,
    finish: ResolvedLocation,
    route_geometry: list[list[float]],
    fuel_plan: FuelPlanResult,
) -> dict[str, Any]:
    """Build an RFC 7946 GeoJSON FeatureCollection ([lon, lat] coordinate order)."""
    line_coords: list[list[float]] = []
    for pt in route_geometry:
        coord = [round(pt[1], 5), round(pt[0], 5)]
        if not line_coords or line_coords[-1] != coord:
            line_coords.append(coord)
    features: list[dict[str, Any]] = [
        {
            'type': 'Feature',
            'geometry': {
                'type': 'LineString',
                'coordinates': line_coords,
            },
            'properties': {
                'role': 'route',
                'total_distance_miles': fuel_plan.total_distance_miles,
                'total_fuel_cost_usd': fuel_plan.total_fuel_cost_usd,
            },
        },
        {
            'type': 'Feature',
            'geometry': {
                'type': 'Point',
                'coordinates': [start.longitude, start.latitude],
            },
            'properties': {
                'role': 'start',
                'label': start.label,
                'state': start.state,
            },
        },
        {
            'type': 'Feature',
            'geometry': {
                'type': 'Point',
                'coordinates': [finish.longitude, finish.latitude],
            },
            'properties': {
                'role': 'finish',
                'label': finish.label,
                'state': finish.state,
            },
        },
    ]

    for idx, stop in enumerate(fuel_plan.fuel_stops, start=1):
        features.append({
            'type': 'Feature',
            'geometry': {
                'type': 'Point',
                'coordinates': [stop.longitude, stop.latitude],
            },
            'properties': {
                'role': 'fuel_stop',
                'stop_number': idx,
                'station_id': stop.station_id,
                'name': stop.name,
                'address': stop.address,
                'city': stop.city,
                'state': stop.state,
                'route_mile': stop.route_mile,
                'distance_from_route_miles': stop.distance_from_route_miles,
                'retail_price_usd': stop.retail_price_usd,
                'gallons_to_buy': stop.gallons_to_buy,
                'stop_cost_usd': stop.stop_cost_usd,
            },
        })

    return {
        'type': 'FeatureCollection',
        'features': features,
    }


def encode_route_polyline(route_geometry: list[list[float]]) -> str:
    if not route_geometry:
        return ''
    return polyline_lib.encode([(pt[0], pt[1]) for pt in route_geometry])


def build_route_fuel_payload(
    start_query: str,
    finish_query: str,
    start: ResolvedLocation,
    finish: ResolvedLocation,
    route_result: RouteResult,
    fuel_plan: FuelPlanResult,
    response_time_ms: float,
) -> dict[str, Any]:
    encoded_polyline = encode_route_polyline(route_result.geometry)
    geojson = build_route_geojson(
        start=start,
        finish=finish,
        route_geometry=route_result.geometry,
        fuel_plan=fuel_plan,
    )

    fuel_stops = [
        {
            'station_id': s.station_id,
            'name': s.name,
            'address': s.address,
            'city': s.city,
            'state': s.state,
            'latitude': s.latitude,
            'longitude': s.longitude,
            'geocode_precision': s.geocode_precision,
            'route_mile': s.route_mile,
            'distance_from_route_miles': s.distance_from_route_miles,
            'retail_price_usd': s.retail_price_usd,
            'gallons_to_buy': s.gallons_to_buy,
            'stop_cost_usd': s.stop_cost_usd,
        }
        for s in fuel_plan.fuel_stops
    ]

    return {
        'start': {
            'query': start_query,
            'label': start.label,
            'latitude': start.latitude,
            'longitude': start.longitude,
            'state': start.state,
        },
        'finish': {
            'query': finish_query,
            'label': finish.label,
            'latitude': finish.latitude,
            'longitude': finish.longitude,
            'state': finish.state,
        },
        'route': {
            'total_distance_miles': fuel_plan.total_distance_miles,
            'estimated_duration_minutes': round(route_result.duration_seconds / 60.0, 1),
            'encoded_polyline': encoded_polyline,
        },
        'fuel_stops': fuel_stops,
        'summary': {
            'total_fuel_cost_usd': fuel_plan.total_fuel_cost_usd,
            'total_gallons_consumed': fuel_plan.total_gallons_consumed,
            'total_gallons_purchased': fuel_plan.total_gallons_purchased,
            'initial_fuel_gallons': fuel_plan.initial_fuel_gallons,
            'initial_fuel_price_usd': fuel_plan.initial_fuel_price_usd,
            'initial_fuel_cost_usd': fuel_plan.initial_fuel_cost_usd,
            'stop_count': len(fuel_stops),
            'vehicle_max_range_miles': fuel_plan.vehicle_max_range_miles,
            'vehicle_mpg': fuel_plan.vehicle_mpg,
        },
        'route_map': {
            'geojson': geojson,
        },
        'metadata': {
            'routing_provider': route_result.provider,
            'external_routing_calls': route_result.external_calls,
            'cache_hit': route_result.cache_hit,
            'response_time_ms': round(response_time_ms, 2),
        },
    }
