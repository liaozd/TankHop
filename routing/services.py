from __future__ import annotations

import math
from dataclasses import dataclass

from django.conf import settings

from routing.models import RouteCache, make_route_cache_key
from routing.providers import (
    BaseRoutingProvider,
    OpenRouteServiceRoutingProvider,
    OSRMRoutingProvider,
    ProviderRouteResponse,
    UnroutableTripError,
)


@dataclass(frozen=True)
class RouteResult:
    distance_miles: float
    duration_seconds: float
    geometry: list[list[float]]  # [[lat, lon], ...]
    provider: str
    external_calls: int
    cache_hit: bool


def build_routing_provider(
    provider_name: str | None = None,
    transport=None,
) -> BaseRoutingProvider:
    selected = (
        provider_name
        if provider_name is not None
        else getattr(settings, 'ROUTING_PROVIDER', '')
    ).strip().lower()
    ors_key = getattr(settings, 'ORS_API_KEY', '').strip()
    timeout = float(getattr(settings, 'ROUTING_TIMEOUT_SECONDS', 10.0))

    if not selected:
        selected = 'ors' if ors_key else 'osrm'

    if selected == 'ors':
        return OpenRouteServiceRoutingProvider(
            api_key=ors_key,
            base_url=getattr(
                settings, 'ORS_BASE_URL', 'https://api.openrouteservice.org'
            ),
            timeout_seconds=timeout,
            transport=transport,
        )
    if selected == 'osrm':
        return OSRMRoutingProvider(
            base_url=getattr(
                settings, 'OSRM_BASE_URL', 'https://router.project-osrm.org'
            ),
            timeout_seconds=timeout,
            transport=transport,
        )
    raise ValueError(f'Unsupported ROUTING_PROVIDER: {selected!r}')


class RoutingService:
    """Single-call routing service backed by deterministic SQLite route caching."""

    def __init__(self, provider: BaseRoutingProvider | None = None) -> None:
        self._provider = provider

    @property
    def provider(self) -> BaseRoutingProvider:
        if self._provider is None:
            self._provider = build_routing_provider()
        return self._provider

    def get_route(
        self,
        start_lat: float,
        start_lon: float,
        finish_lat: float,
        finish_lon: float,
    ) -> RouteResult:
        if (
            abs(start_lat - finish_lat) < 1e-4
            and abs(start_lon - finish_lon) < 1e-4
        ):
            return RouteResult(
                distance_miles=0.0,
                duration_seconds=0.0,
                geometry=[[start_lat, start_lon], [finish_lat, finish_lon]],
                provider=self.provider.name,
                external_calls=0,
                cache_hit=True,
            )

        cache_key = make_route_cache_key(
            self.provider.name,
            start_lat,
            start_lon,
            finish_lat,
            finish_lon,
        )
        cached = RouteCache.objects.filter(cache_key=cache_key).first()
        if cached is not None:
            return RouteResult(
                distance_miles=cached.distance_miles,
                duration_seconds=cached.duration_seconds,
                geometry=cached.geometry,
                provider=cached.provider,
                external_calls=0,
                cache_hit=True,
            )

        fetched: ProviderRouteResponse = self.provider.fetch_route(
            start_lat=start_lat,
            start_lon=start_lon,
            finish_lat=finish_lat,
            finish_lon=finish_lon,
        )
        if not math.isfinite(fetched.distance_miles) or fetched.distance_miles <= 0:
            raise UnroutableTripError('Route distance must be positive.')

        RouteCache.objects.update_or_create(
            cache_key=cache_key,
            defaults={
                'provider': fetched.provider,
                'start_lat': start_lat,
                'start_lon': start_lon,
                'finish_lat': finish_lat,
                'finish_lon': finish_lon,
                'distance_miles': fetched.distance_miles,
                'duration_seconds': fetched.duration_seconds,
                'geometry': fetched.geometry,
            },
        )
        return RouteResult(
            distance_miles=fetched.distance_miles,
            duration_seconds=fetched.duration_seconds,
            geometry=fetched.geometry,
            provider=fetched.provider,
            external_calls=1,
            cache_hit=False,
        )
