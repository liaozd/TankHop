import json

import httpx
from django.test import TestCase, override_settings

from routing.geocoder import (
    InvalidLocationError,
    LocationResolver,
    NonContiguousUSLocationError,
)
from routing.models import RouteCache, make_route_cache_key
from routing.providers import (
    OpenRouteServiceRoutingProvider,
    OSRMRoutingProvider,
    RoutingUpstreamError,
    UnroutableTripError,
)
from routing.services import RoutingService


class LocationResolverTests(TestCase):
    def setUp(self):
        self.resolver = LocationResolver()

    def test_resolves_city_state_and_full_state_name(self):
        austin = self.resolver.resolve('Austin, TX')
        self.assertEqual(austin.state, 'TX')
        self.assertAlmostEqual(austin.latitude, 30.27, delta=0.2)
        self.assertAlmostEqual(austin.longitude, -97.74, delta=0.2)

        denver = self.resolver.resolve('Denver, Colorado')
        self.assertEqual(denver.state, 'CO')
        self.assertAlmostEqual(denver.latitude, 39.74, delta=0.2)

        no_comma = self.resolver.resolve('Chicago IL')
        self.assertEqual(no_comma.state, 'IL')

        alias = self.resolver.resolve('NYC')
        self.assertEqual(alias.state, 'NY')
        self.assertEqual(alias.source, 'alias')

    def test_resolves_zip_and_coordinates(self):
        z = self.resolver.resolve('90210')
        self.assertEqual(z.state, 'CA')
        self.assertEqual(z.source, 'zip')

        c = self.resolver.resolve('30.2672, -97.7431')
        self.assertEqual(c.source, 'coordinates')
        self.assertAlmostEqual(c.latitude, 30.2672, places=4)

    def test_rejects_non_us_alaska_hawaii_and_invalid_inputs(self):
        for non_us in [
            'Toronto, ON',
            'Calgary, AB',
            'Anchorage, AK',
            'Honolulu, HI',
            '43.6532, -79.3832',  # Toronto coordinates
            '21.3069, -157.8583',  # Honolulu coordinates
            '61.2181, -149.9003',  # Anchorage coordinates
        ]:
            with self.assertRaises(NonContiguousUSLocationError, msg=non_us):
                self.resolver.resolve(non_us)

        for bad in ['', '   ', 'NotARealPlace', '99999', 'Mars, XX', '95.0, -100.0']:
            with self.assertRaises(InvalidLocationError, msg=bad):
                self.resolver.resolve(bad)


class RouteCacheModelTests(TestCase):
    def test_cache_key_quantizes_coordinates(self):
        k1 = make_route_cache_key('osrm', 30.26721, -97.74311, 39.73921, -104.99031)
        k2 = make_route_cache_key('osrm', 30.26724, -97.74314, 39.73924, -104.99034)
        self.assertEqual(k1, k2)

        k3 = make_route_cache_key('ors', 30.26721, -97.74311, 39.73921, -104.99031)
        self.assertNotEqual(k1, k3)

    def test_route_cache_persists_geometry(self):
        cache = RouteCache.objects.create(
            cache_key='osrm:30.2672,-97.7431->39.7392,-104.9903',
            provider='osrm',
            start_lat=30.2672,
            start_lon=-97.7431,
            finish_lat=39.7392,
            finish_lon=-104.9903,
            distance_miles=920.5,
            duration_seconds=52000.0,
            geometry=[[30.2672, -97.7431], [39.7392, -104.9903]],
        )
        self.assertEqual(RouteCache.objects.count(), 1)
        self.assertIn('920.5 mi', str(cache))


class RoutingProvidersAndServiceTests(TestCase):
    def test_osrm_provider_single_call_and_cache_hit(self):
        calls = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append(str(request.url))
            body = {
                'code': 'Ok',
                'routes': [
                    {
                        'distance': 160934.4,  # 100 miles
                        'duration': 5400.0,
                        'geometry': {
                            'type': 'LineString',
                            'coordinates': [[-97.7431, 30.2672], [-98.4936, 29.4241]],
                        },
                    }
                ],
            }
            return httpx.Response(200, json=body)

        provider = OSRMRoutingProvider(
            base_url='https://osm.test',
            transport=httpx.MockTransport(handler),
        )
        service = RoutingService(provider=provider)

        first = service.get_route(30.2672, -97.7431, 29.4241, -98.4936)
        self.assertEqual(first.external_calls, 1)
        self.assertFalse(first.cache_hit)
        self.assertAlmostEqual(first.distance_miles, 100.0, places=3)
        self.assertEqual(len(calls), 1)

        # Second call within same 4-decimal grid hits SQLite cache with 0 calls
        second = service.get_route(30.26721, -97.74311, 29.42411, -98.49361)
        self.assertEqual(second.external_calls, 0)
        self.assertTrue(second.cache_hit)
        self.assertAlmostEqual(second.distance_miles, 100.0, places=3)
        self.assertEqual(len(calls), 1)

    def test_ors_provider_single_call_and_caching(self):
        calls = []

        def handler(request: httpx.Request) -> httpx.Response:
            calls.append((request.method, request.headers.get('Authorization')))
            body = {
                'features': [
                    {
                        'type': 'Feature',
                        'geometry': {
                            'type': 'LineString',
                            'coordinates': [[-97.7431, 30.2672], [-104.9903, 39.7392]],
                        },
                        'properties': {
                            'summary': {'distance': 1480000.0, 'duration': 52000.0}
                        },
                    }
                ]
            }
            return httpx.Response(200, json=body)

        provider = OpenRouteServiceRoutingProvider(
            api_key='test-key',
            base_url='https://ors.test',
            transport=httpx.MockTransport(handler),
        )
        service = RoutingService(provider=provider)
        res = service.get_route(30.2672, -97.7431, 39.7392, -104.9903)
        self.assertEqual(res.external_calls, 1)
        self.assertEqual(res.provider, 'ors')
        self.assertEqual(calls, [('POST', 'test-key')])

    def test_handles_unroutable_timeout_and_upstream_errors(self):
        def no_route_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json={'code': 'NoRoute', 'routes': []})

        svc_no_route = RoutingService(
            OSRMRoutingProvider(base_url='https://osm.test', transport=httpx.MockTransport(no_route_handler))
        )
        with self.assertRaises(UnroutableTripError):
            svc_no_route.get_route(30.2672, -97.7431, 39.7392, -104.9903)

        def timeout_handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout('timed out')

        svc_timeout = RoutingService(
            OSRMRoutingProvider(base_url='https://osm.test', transport=httpx.MockTransport(timeout_handler))
        )
        with self.assertRaises(RoutingUpstreamError):
            svc_timeout.get_route(30.2672, -97.7431, 39.7392, -104.9903)

        def rate_limit_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(429, text='too many requests')

        svc_429 = RoutingService(
            OSRMRoutingProvider(base_url='https://osm.test', transport=httpx.MockTransport(rate_limit_handler))
        )
        with self.assertRaises(RoutingUpstreamError):
            svc_429.get_route(30.2672, -97.7431, 39.7392, -104.9903)
