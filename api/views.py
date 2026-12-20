from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from django.conf import settings
from django.http import FileResponse, HttpResponse
from django.shortcuts import render
from rest_framework import status
from rest_framework.decorators import api_view, renderer_classes
from rest_framework.renderers import JSONRenderer, TemplateHTMLRenderer
from rest_framework.request import Request
from rest_framework.response import Response

from api.serializers import RouteFuelRequestSerializer
from optimizer.corridor import match_corridor_stations
from optimizer.planner import InfeasibleRouteError, plan_optimal_fuel_stops
from routing.geocoder import LocationResolver, LocationError, suggest_us_locations
from routing.providers import (
    RoutingUpstreamError,
    UnroutableTripError,
)
from routing.services import RoutingService
from stations.models import FuelStation
from stations.services import get_stations_near_point

_DEFAULT_START = 'New York, NY'
_DEFAULT_FINISH = 'Chicago, IL'

_POPULAR_ROUTES = [
    {'label': 'NYC -> Chicago', 'start': 'New York, NY', 'finish': 'Chicago, IL'},
    {'label': 'Chicago -> LA', 'start': 'Chicago, IL', 'finish': 'Los Angeles, CA'},
    {'label': 'NYC -> SF', 'start': 'New York, NY', 'finish': 'San Francisco, CA'},
    {'label': 'Austin -> Denver', 'start': 'Austin, TX', 'finish': 'Denver, CO'},
]


def _base_map_context(
    start: str = _DEFAULT_START,
    finish: str = _DEFAULT_FINISH,
    max_range_miles: float = settings.DEFAULT_MAX_RANGE_MILES,
    mpg: float = settings.DEFAULT_VEHICLE_MPG,
    corridor_miles: float = settings.DEFAULT_CORRIDOR_MILES,
) -> dict[str, Any]:
    return {
        'stations_loaded': FuelStation.objects.filter(is_active=True).count(),
        'form_start': start,
        'form_finish': finish,
        'form_max_range': max_range_miles,
        'form_mpg': mpg,
        'form_corridor': corridor_miles,
        'maptiler_api_key': getattr(settings, 'MAPTILER_API_KEY', ''),
        'popular_routes': _POPULAR_ROUTES,
        'payload': None,
    }

_DEFAULT_FALLBACK_PRICE_USD = 3.50
_START_FUEL_SEARCH_RADIUS_MILES = 25.0


def _determine_start_fuel_price(
    start_lat: float,
    start_lon: float,
    corridor_stations,
    max_range_miles: float,
) -> float:
    # Prefer the cheapest active fuel station within 25 miles of start
    near_start = get_stations_near_point(
        lat=start_lat,
        lon=start_lon,
        radius_miles=_START_FUEL_SEARCH_RADIUS_MILES,
    )
    if near_start:
        cheapest_station = min(
            near_start,
            key=lambda item: (item[0].retail_price, item[1], item[0].opis_id),
        )[0]
        return cheapest_station.retail_price

    # Fallback: cheapest station within the initial vehicle-range leg along the corridor
    first_leg = [c for c in corridor_stations if c.route_mile <= max_range_miles]
    if first_leg:
        return min(
            first_leg,
            key=lambda c: (c.station.retail_price, c.detour_miles, c.station.opis_id),
        ).station.retail_price

    # Fallback for short/sparse corridors: nearest station within 100 miles
    wider = get_stations_near_point(
        lat=start_lat,
        lon=start_lon,
        radius_miles=100.0,
    )
    if wider:
        return wider[0][0].retail_price

    return _DEFAULT_FALLBACK_PRICE_USD


def _execute_route_fuel_plan(validated_data: dict[str, Any]) -> dict[str, Any]:
    t0 = time.perf_counter()

    start_query: str = validated_data['start']
    finish_query: str = validated_data['finish']
    max_range_miles: float = float(validated_data['max_range_miles'])
    mpg: float = float(validated_data['mpg'])
    corridor_miles: float = float(validated_data['corridor_miles'])

    resolver = LocationResolver()
    start_loc = resolver.resolve(start_query)
    finish_loc = resolver.resolve(finish_query)

    routing_service = RoutingService()
    route_result = routing_service.get_route(
        start_lat=start_loc.latitude,
        start_lon=start_loc.longitude,
        finish_lat=finish_loc.latitude,
        finish_lon=finish_loc.longitude,
    )

    corridor_stations = match_corridor_stations(
        geometry=route_result.geometry,
        total_distance_miles=route_result.distance_miles,
        corridor_miles=corridor_miles,
    )
    start_price = _determine_start_fuel_price(
        start_lat=start_loc.latitude,
        start_lon=start_loc.longitude,
        corridor_stations=corridor_stations,
        max_range_miles=max_range_miles,
    )

    fuel_plan = plan_optimal_fuel_stops(
        total_distance_miles=route_result.distance_miles,
        corridor_stations=corridor_stations,
        start_price_usd=start_price,
        max_range_miles=max_range_miles,
        mpg=mpg,
    )

    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    return {
        'start': start_loc,
        'finish': finish_loc,
        'route_result': route_result,
        'fuel_plan': fuel_plan,
        'elapsed_ms': elapsed_ms,
    }


_LEAFLET_DIR = Path(__file__).resolve().parent / 'static' / 'api' / 'vendor' / 'leaflet'


def _serve_leaflet_asset(filename: str, content_type: str) -> HttpResponse:
    path = _LEAFLET_DIR / filename
    resp = FileResponse(path.open('rb'), content_type=content_type)
    resp['Cache-Control'] = 'public, max-age=604800'
    return resp


def leaflet_css_view(_request):
    return _serve_leaflet_asset('leaflet.css', 'text/css; charset=utf-8')


def leaflet_js_view(_request):
    return _serve_leaflet_asset('leaflet.js', 'application/javascript; charset=utf-8')


@api_view(['GET'])
def locations_view(request: Request) -> Response:
    query = (request.query_params.get('q') or '').strip()
    try:
        limit = int(request.query_params.get('limit') or 12)
    except ValueError:
        limit = 12
    return Response({'results': suggest_us_locations(query, limit=limit)})


@api_view(['GET'])
def health_view(request: Request) -> Response:
    return Response(
        {
            'status': 'ok',
            'stations_loaded': FuelStation.objects.filter(is_active=True).count(),
        }
    )


@api_view(['GET', 'POST'])
def route_fuel_view(request: Request) -> Response:
    input_data = request.data if request.method == 'POST' else request.query_params
    serializer = RouteFuelRequestSerializer(data=input_data)
    if not serializer.is_valid():
        return Response(
            {
                'error': 'Invalid request parameters.',
                'details': serializer.errors,
            },
            status=status.HTTP_400_BAD_REQUEST,
        )

    try:
        result = _execute_route_fuel_plan(serializer.validated_data)
    except LocationError as exc:
        return Response(
            {'error': str(exc)},
            status=status.HTTP_422_UNPROCESSABLE_ENTITY,
        )
    except (UnroutableTripError, InfeasibleRouteError) as exc:
        return Response(
            {'error': str(exc)},
            status=status.HTTP_422_UNPROCESSABLE_ENTITY,
        )
    except RoutingUpstreamError as exc:
        msg = str(exc)
        code = (
            status.HTTP_504_GATEWAY_TIMEOUT
            if 'timed out' in msg.lower()
            else status.HTTP_502_BAD_GATEWAY
        )
        return Response({'error': msg}, status=code)

    from optimizer.map_builder import build_route_fuel_payload

    payload = build_route_fuel_payload(
        start_query=serializer.validated_data['start'],
        finish_query=serializer.validated_data['finish'],
        start=result['start'],
        finish=result['finish'],
        route_result=result['route_result'],
        fuel_plan=result['fuel_plan'],
        response_time_ms=result['elapsed_ms'],
    )
    return Response(payload, status=status.HTTP_200_OK)


@api_view(['GET'])
@renderer_classes([TemplateHTMLRenderer, JSONRenderer])
def route_fuel_map_view(request: Request):
    has_start = bool((request.query_params.get('start') or '').strip())
    has_finish = bool((request.query_params.get('finish') or '').strip())

    # Landing / interactive planner mode when neither start nor finish is provided
    if not has_start and not has_finish:
        ctx = _base_map_context()
        return Response(
            ctx,
            template_name='api/route_map.html',
            status=status.HTTP_200_OK,
        )

    serializer = RouteFuelRequestSerializer(data=request.query_params)
    if not serializer.is_valid():
        return Response(
            {
                'error_title': 'Invalid Request Parameters',
                'error_message': str(serializer.errors),
                'stations_loaded': FuelStation.objects.filter(is_active=True).count(),
            },
            template_name='api/route_map_error.html',
            status=status.HTTP_400_BAD_REQUEST,
        )

    try:
        result = _execute_route_fuel_plan(serializer.validated_data)
    except (LocationError, UnroutableTripError, InfeasibleRouteError) as exc:
        return Response(
            {
                'error_title': 'Unable to Plan Route',
                'error_message': str(exc),
                'stations_loaded': FuelStation.objects.filter(is_active=True).count(),
            },
            template_name='api/route_map_error.html',
            status=status.HTTP_422_UNPROCESSABLE_ENTITY,
        )
    except RoutingUpstreamError as exc:
        msg = str(exc)
        code = (
            status.HTTP_504_GATEWAY_TIMEOUT
            if 'timed out' in msg.lower()
            else status.HTTP_502_BAD_GATEWAY
        )
        return Response(
            {
                'error_title': 'Routing Provider Unavailable',
                'error_message': msg,
                'stations_loaded': FuelStation.objects.filter(is_active=True).count(),
            },
            template_name='api/route_map_error.html',
            status=code,
        )

    from optimizer.map_builder import build_route_fuel_payload

    payload = build_route_fuel_payload(
        start_query=serializer.validated_data['start'],
        finish_query=serializer.validated_data['finish'],
        start=result['start'],
        finish=result['finish'],
        route_result=result['route_result'],
        fuel_plan=result['fuel_plan'],
        response_time_ms=result['elapsed_ms'],
    )
    ctx = _base_map_context(
        start=serializer.validated_data['start'],
        finish=serializer.validated_data['finish'],
        max_range_miles=serializer.validated_data['max_range_miles'],
        mpg=serializer.validated_data['mpg'],
        corridor_miles=serializer.validated_data['corridor_miles'],
    )
    ctx['payload'] = payload
    return Response(
        ctx,
        template_name='api/route_map.html',
        status=status.HTTP_200_OK,
    )
