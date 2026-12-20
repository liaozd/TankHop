from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass

import httpx

METERS_PER_MILE = 1609.344


class RoutingError(RuntimeError):
    """Base error for road routing failures."""


class UnroutableTripError(RoutingError):
    """Raised when no drivable route exists between start and finish."""


class RoutingUpstreamError(RoutingError):
    """Raised when the external routing provider fails, rate-limits, or times out."""


@dataclass(frozen=True)
class ProviderRouteResponse:
    distance_miles: float
    duration_seconds: float
    geometry: list[list[float]]  # [[lat, lon], ...]
    provider: str


class BaseRoutingProvider(ABC):
    name: str = 'base'

    def __init__(self, timeout_seconds: float = 10.0) -> None:
        self.timeout_seconds = timeout_seconds

    @abstractmethod
    def fetch_route(
        self,
        start_lat: float,
        start_lon: float,
        finish_lat: float,
        finish_lon: float,
    ) -> ProviderRouteResponse:
        """Fetch driving route geometry and summary in one external API call."""


class OSRMRoutingProvider(BaseRoutingProvider):
    name = 'osrm'

    def __init__(
        self,
        base_url: str = 'https://router.project-osrm.org',
        timeout_seconds: float = 10.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        super().__init__(timeout_seconds=timeout_seconds)
        self.base_url = base_url.rstrip('/')
        self._transport = transport

    def fetch_route(
        self,
        start_lat: float,
        start_lon: float,
        finish_lat: float,
        finish_lon: float,
    ) -> ProviderRouteResponse:
        coords = f'{start_lon:.6f},{start_lat:.6f};{finish_lon:.6f},{finish_lat:.6f}'
        url = f'{self.base_url}/route/v1/driving/{coords}'
        params = {
            'overview': 'full',
            'geometries': 'geojson',
            'steps': 'false',
        }
        try:
            with httpx.Client(
                timeout=self.timeout_seconds,
                transport=self._transport,
            ) as client:
                response = client.get(url, params=params)
        except httpx.TimeoutException as exc:
            raise RoutingUpstreamError('OSRM routing request timed out.') from exc
        except httpx.HTTPError as exc:
            raise RoutingUpstreamError(f'OSRM HTTP error: {exc}') from exc

        if response.status_code == 429:
            raise RoutingUpstreamError('OSRM rate limit exceeded (HTTP 429).')
        if response.status_code >= 400:
            raise RoutingUpstreamError(
                f'OSRM returned HTTP {response.status_code}.'
            )

        try:
            payload = response.json()
        except ValueError as exc:
            raise RoutingUpstreamError('OSRM returned invalid JSON payload.') from exc

        code = payload.get('code')
        if code == 'NoRoute':
            raise UnroutableTripError('No drivable road route found between start and finish.')
        if code != 'Ok':
            raise RoutingUpstreamError(f'OSRM returned unexpected code: {code!r}.')

        routes = payload.get('routes') or []
        if not routes:
            raise UnroutableTripError('OSRM returned no routes between start and finish.')

        route = routes[0]
        raw_coords = (route.get('geometry') or {}).get('coordinates') or []
        geometry = [[float(pt[1]), float(pt[0])] for pt in raw_coords if len(pt) >= 2]
        if len(geometry) < 2:
            raise UnroutableTripError('OSRM returned an empty route geometry.')

        distance_miles = float(route.get('distance', 0.0)) / METERS_PER_MILE
        duration_seconds = float(route.get('duration', 0.0))
        return ProviderRouteResponse(
            distance_miles=distance_miles,
            duration_seconds=duration_seconds,
            geometry=geometry,
            provider=self.name,
        )


class OpenRouteServiceRoutingProvider(BaseRoutingProvider):
    name = 'ors'

    def __init__(
        self,
        api_key: str,
        base_url: str = 'https://api.openrouteservice.org',
        timeout_seconds: float = 10.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        super().__init__(timeout_seconds=timeout_seconds)
        if not api_key:
            raise ValueError('ORS_API_KEY is required for OpenRouteServiceRoutingProvider.')
        self.api_key = api_key
        self.base_url = base_url.rstrip('/')
        self._transport = transport

    def fetch_route(
        self,
        start_lat: float,
        start_lon: float,
        finish_lat: float,
        finish_lon: float,
    ) -> ProviderRouteResponse:
        url = f'{self.base_url}/v2/directions/driving-car/geojson'
        headers = {
            'Authorization': self.api_key,
            'Content-Type': 'application/json',
        }
        body = {
            'coordinates': [
                [round(start_lon, 6), round(start_lat, 6)],
                [round(finish_lon, 6), round(finish_lat, 6)],
            ]
        }
        try:
            with httpx.Client(
                timeout=self.timeout_seconds,
                transport=self._transport,
            ) as client:
                response = client.post(url, json=body, headers=headers)
        except httpx.TimeoutException as exc:
            raise RoutingUpstreamError('OpenRouteService routing request timed out.') from exc
        except httpx.HTTPError as exc:
            raise RoutingUpstreamError(f'OpenRouteService HTTP error: {exc}') from exc

        if response.status_code == 429:
            raise RoutingUpstreamError('OpenRouteService rate limit exceeded (HTTP 429).')
        if response.status_code >= 400:
            raise RoutingUpstreamError(
                f'OpenRouteService returned HTTP {response.status_code}.'
            )

        try:
            payload = response.json()
        except ValueError as exc:
            raise RoutingUpstreamError('OpenRouteService returned invalid JSON payload.') from exc

        features = payload.get('features') or []
        if not features:
            raise UnroutableTripError(
                'OpenRouteService returned no routes between start and finish.'
            )

        feature = features[0]
        raw_coords = (feature.get('geometry') or {}).get('coordinates') or []
        geometry = [[float(pt[1]), float(pt[0])] for pt in raw_coords if len(pt) >= 2]
        if len(geometry) < 2:
            raise UnroutableTripError('OpenRouteService returned an empty route geometry.')

        summary = (feature.get('properties') or {}).get('summary') or {}
        distance_miles = float(summary.get('distance', 0.0)) / METERS_PER_MILE
        duration_seconds = float(summary.get('duration', 0.0))
        return ProviderRouteResponse(
            distance_miles=distance_miles,
            duration_seconds=duration_seconds,
            geometry=geometry,
            provider=self.name,
        )
