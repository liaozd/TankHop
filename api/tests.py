import polyline
from django.test import TestCase, override_settings
from django.test.utils import override_script_prefix
from rest_framework.test import APIClient

from routing.services import RoutingService
from stations.models import FuelStation


def _make_geojson_line(start_lat, start_lon, end_lat, end_lon, steps=40):
    return [
        [
            start_lon + (end_lon - start_lon) * (i / steps),
            start_lat + (end_lat - start_lat) * (i / steps),
        ]
        for i in range(steps + 1)
    ]


def _seed_corridor_stations(start_lat, start_lon, end_lat, end_lon):
    fractions = [
        (101, 'AUSTIN START FUEL', 'Austin', 'TX', '3.4500', 0.0),
        (102, 'ABILENE CHEAP STOP', 'Abilene', 'TX', '2.7500', 0.20),
        (103, 'LUBBOCK EXPENSIVE STOP', 'Lubbock', 'TX', '3.9500', 0.35),
        (104, 'AMARILLO MID STOP', 'Amarillo', 'TX', '2.9500', 0.50),
        (105, 'PUEBLO CORRIDOR STOP', 'Pueblo', 'CO', '3.1500', 0.75),
        (106, 'COLORADO SPRINGS STOP', 'Colorado Springs', 'CO', '3.2500', 0.88),
    ]
    FuelStation.objects.bulk_create([
        FuelStation(
            opis_id=oid,
            name=name,
            address='I-27, EXIT 1',
            city=city,
            state=state,
            retail_price=price,
            latitude=round(start_lat + (end_lat - start_lat) * frac, 4),
            longitude=round(start_lon + (end_lon - start_lon) * frac, 4),
        )
        for oid, name, city, state, price, frac in fractions
    ])


class RouteFuelAPITests(TestCase):
    def setUp(self):
        self.client = APIClient()
        # Seed stations along an Austin, TX (30.27, -97.74) -> Denver, CO (39.74, -104.99) corridor (~915 mi)
        _seed_corridor_stations(30.27, -97.74, 39.74, -104.99)

    def test_health_endpoint(self):
        resp = self.client.get('/api/v1/health/')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()['status'], 'ok')
        self.assertEqual(resp.json()['stations_loaded'], 6)

    def test_post_and_get_route_fuel_json_geojson_and_caching(self):
        import httpx
        from unittest.mock import patch
        from routing.providers import OSRMRoutingProvider

        call_count = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal call_count
            call_count += 1
            coords = _make_geojson_line(30.27, -97.74, 39.74, -104.99, steps=50)
            return httpx.Response(
                200,
                json={
                    'code': 'Ok',
                    'routes': [
                        {
                            'distance': 1472000.0,  # ~914.66 miles
                            'duration': 50400.0,
                            'geometry': {'type': 'LineString', 'coordinates': coords},
                        }
                    ],
                },
            )

        mock_provider = OSRMRoutingProvider(
            base_url='https://osrm.test',
            transport=httpx.MockTransport(handler),
        )
        mock_service = RoutingService(provider=mock_provider)

        with patch('api.views.RoutingService', return_value=mock_service):
            # 1. First request via POST (cache miss -> 1 external call)
            resp1 = self.client.post(
                '/api/v1/route-fuel/',
                {'start': 'Austin, TX', 'finish': 'Denver, CO'},
                format='json',
            )
            self.assertEqual(resp1.status_code, 200, resp1.content)
            data1 = resp1.json()
            self.assertEqual(call_count, 1)
            self.assertEqual(data1['metadata']['external_routing_calls'], 1)
            self.assertFalse(data1['metadata']['cache_hit'])
            self.assertGreater(data1['route']['total_distance_miles'], 500.0)
            self.assertGreaterEqual(len(data1['fuel_stops']), 1)
            self.assertTrue(data1['route']['encoded_polyline'])

            # Validate GeoJSON FeatureCollection ([lon, lat] order)
            fc = data1['route_map']['geojson']
            self.assertEqual(fc['type'], 'FeatureCollection')
            roles = [f['properties']['role'] for f in fc['features']]
            self.assertIn('route', roles)
            self.assertIn('start', roles)
            self.assertIn('finish', roles)
            self.assertIn('fuel_stop', roles)
            line_feat = next(f for f in fc['features'] if f['properties']['role'] == 'route')
            self.assertAlmostEqual(line_feat['geometry']['coordinates'][0][0], -97.74, places=2)
            self.assertAlmostEqual(line_feat['geometry']['coordinates'][0][1], 30.27, places=2)
            decoded_poly = polyline.decode(data1['route']['encoded_polyline'])
            self.assertAlmostEqual(decoded_poly[0][0], 30.27, places=2)

            # Verify total fuel cost equals sum of initial + per-stop costs and 10 MPG consumption
            summary = data1['summary']
            self.assertAlmostEqual(
                summary['total_gallons_consumed'],
                data1['route']['total_distance_miles'] / 10.0,
                delta=0.1,
            )
            stop_cost_sum = sum(s['stop_cost_usd'] for s in data1['fuel_stops'])
            self.assertAlmostEqual(
                summary['total_fuel_cost_usd'],
                summary['initial_fuel_cost_usd'] + stop_cost_sum,
                delta=0.05,
            )

            # 2. Second request via GET (cache hit -> 0 external calls)
            resp2 = self.client.get('/api/v1/route-fuel/?start=Austin,TX&finish=Denver,CO')
            self.assertEqual(resp2.status_code, 200)
            data2 = resp2.json()
            self.assertEqual(call_count, 1)
            self.assertEqual(data2['metadata']['external_routing_calls'], 0)
            self.assertTrue(data2['metadata']['cache_hit'])
            self.assertEqual(data2['summary']['total_fuel_cost_usd'], summary['total_fuel_cost_usd'])

    def test_root_and_map_landing_page_render_planner_ui(self):
        for url in ['/', '/api/v1/route-fuel/map']:
            resp = self.client.get(url)
            self.assertEqual(resp.status_code, 200, msg=url)
            html = resp.content.decode('utf-8')
            self.assertIn('TankHop', html)
            self.assertIn('USA Optimal Fuel Route Planner', html)
            self.assertIn('value="New York, NY"', html)
            self.assertIn('value="Chicago, IL"', html)
            self.assertIn('/static/api/vendor/leaflet/leaflet.css', html)
            self.assertIn('role="combobox"', html)
            self.assertIn('.pin-indicator.pin-start', html)
            self.assertIn('.tankhop-pin.pin-start', html)
            self.assertIn('start-dropdown', html)
            self.assertIn('finish-dropdown', html)

    @override_settings(FORCE_SCRIPT_NAME='/ext/tankhop')
    def test_map_page_urls_respect_script_name_prefix(self):
        with override_script_prefix('/ext/tankhop/'):
            resp = self.client.get('/')
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode('utf-8')

        self.assertIn('data-map-url="/ext/tankhop/api/v1/route-fuel/map"', html)
        self.assertIn('data-route-fuel-url="/ext/tankhop/api/v1/route-fuel/"', html)
        self.assertIn('data-locations-url="/ext/tankhop/api/v1/locations/"', html)
        self.assertIn(
            'href="/ext/tankhop/static/api/vendor/leaflet/leaflet.css"',
            html,
        )
        self.assertIn(
            'jsonLinkEl.href = `${document.body.dataset.routeFuelUrl}?',
            html,
        )

    @override_settings(MAPTILER_API_KEY='test-mt-key')
    def test_map_page_enables_maptiler_themes_when_key_configured(self):
        resp = self.client.get('/')
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode('utf-8')
        self.assertIn('data-maptiler-key="test-mt-key"', html)
        self.assertIn('data-theme="mt-streets"', html)
        self.assertIn('data-theme="mt-hybrid"', html)

    def test_locations_autocomplete_endpoint(self):
        # Empty query returns popular contiguous USA cities
        resp_empty = self.client.get('/api/v1/locations/')
        self.assertEqual(resp_empty.status_code, 200)
        labels = [item['label'] for item in resp_empty.json()['results']]
        self.assertIn('Chicago, IL', labels)
        self.assertIn('Los Angeles, CA', labels)

        # Prefix query finds matching US cities
        resp_q = self.client.get('/api/v1/locations/?q=aus&limit=5')
        self.assertEqual(resp_q.status_code, 200)
        self.assertLessEqual(len(resp_q.json()['results']), 5)
        self.assertTrue(any('Austin, TX' == r['label'] for r in resp_q.json()['results']))

        # Numeric prefix returns USA ZIP suggestions
        resp_zip = self.client.get('/api/v1/locations/?q=9021&limit=5')
        self.assertEqual(resp_zip.status_code, 200)
        self.assertTrue(any('90210' in r['label'] for r in resp_zip.json()['results']))

    def test_interactive_html_map_view_renders_leaflet_and_stops(self):
        import httpx
        from unittest.mock import patch
        from routing.providers import OSRMRoutingProvider

        def handler(request: httpx.Request) -> httpx.Response:
            coords = _make_geojson_line(30.27, -97.74, 39.74, -104.99, steps=40)
            return httpx.Response(
                200,
                json={
                    'code': 'Ok',
                    'routes': [
                        {
                            'distance': 1472000.0,
                            'duration': 50400.0,
                            'geometry': {'type': 'LineString', 'coordinates': coords},
                        }
                    ],
                },
            )

        mock_service = RoutingService(
            provider=OSRMRoutingProvider(
                base_url='https://osrm.test',
                transport=httpx.MockTransport(handler),
            )
        )
        with patch('api.views.RoutingService', return_value=mock_service):
            resp = self.client.get('/api/v1/route-fuel/map?start=Austin,TX&finish=Denver,CO')

        self.assertEqual(resp.status_code, 200, resp.content)
        html = resp.content.decode('utf-8')
        self.assertIn('/static/api/vendor/leaflet/leaflet.css', html)
        self.assertIn('/static/api/vendor/leaflet/leaflet.js', html)
        self.assertIn('openstreetmap.org', html)
        self.assertIn('route-payload', html)
        self.assertIn('Austin, TX', html)
        self.assertIn('Denver, CO', html)
        self.assertIn('Optimal Fuel Stops', html)

    def test_validation_errors_return_400(self):
        for payload in [
            {'start': 'Austin, TX'},
            {'start': '   ', 'finish': 'Denver, CO'},
            {'start': 'Austin, TX', 'finish': 'Denver, CO', 'max_range_miles': 0},
            {'start': 'Austin, TX', 'finish': 'Denver, CO', 'mpg': -5},
            {'start': 'Austin, TX', 'finish': 'Denver, CO', 'corridor_miles': 0},
        ]:
            resp = self.client.post('/api/v1/route-fuel/', payload, format='json')
            self.assertEqual(resp.status_code, 400, msg=str(payload))
            self.assertIn('error', resp.json())

    def test_non_us_and_unroutable_locations_return_422_without_external_calls(self):
        from unittest.mock import patch

        with patch('api.views.RoutingService') as mock_svc:
            for params in [
                {'start': 'Austin, TX', 'finish': 'Toronto, ON'},
                {'start': 'Anchorage, AK', 'finish': 'Denver, CO'},
                {'start': 'Honolulu, HI', 'finish': 'Los Angeles, CA'},
                {'start': 'NotARealTownXYZ', 'finish': 'Denver, CO'},
            ]:
                resp = self.client.post('/api/v1/route-fuel/', params, format='json')
                self.assertEqual(resp.status_code, 422, msg=str(params))
                self.assertIn('error', resp.json())
            mock_svc.assert_not_called()

        # HTML map error page for non-US input
        resp_html = self.client.get('/api/v1/route-fuel/map?start=Austin,TX&finish=Toronto,ON')
        self.assertEqual(resp_html.status_code, 422)
        self.assertIn('Unable to Plan Route', resp_html.content.decode('utf-8'))

    def test_upstream_timeout_returns_504_and_error_returns_502(self):
        import httpx
        from unittest.mock import patch
        from routing.providers import OSRMRoutingProvider

        def timeout_handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout('upstream timed out')

        svc_timeout = RoutingService(
            OSRMRoutingProvider(base_url='https://osrm.test', transport=httpx.MockTransport(timeout_handler))
        )
        with patch('api.views.RoutingService', return_value=svc_timeout):
            resp = self.client.post(
                '/api/v1/route-fuel/',
                {'start': 'Austin, TX', 'finish': 'Denver, CO'},
                format='json',
            )
            self.assertEqual(resp.status_code, 504)

        def error_handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(429, text='rate limit')

        svc_429 = RoutingService(
            OSRMRoutingProvider(base_url='https://osrm.test', transport=httpx.MockTransport(error_handler))
        )
        with patch('api.views.RoutingService', return_value=svc_429):
            resp = self.client.post(
                '/api/v1/route-fuel/',
                {'start': 'Austin, TX', 'finish': 'Denver, CO'},
                format='json',
            )
            self.assertEqual(resp.status_code, 502)
