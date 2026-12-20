# Tasks

## 1. Project Scaffolding & Core Configuration

- [x] 1.1 Create Python project configuration (`pyproject.toml`, `.gitignore`) with latest stable Django (`>=5.2`), `djangorestframework`, `httpx`, and `polyline`, install dependencies into the project virtual environment, and verify imports succeed on the local Python runtime.
- [x] 1.2 Scaffold the Django project (`tankhop/`) and domain apps (`stations/`, `routing/`, `optimizer/`, `api/`) configured for SQLite with WAL mode and environment-driven routing settings (`ROUTING_PROVIDER`, `ORS_API_KEY`, `OSRM_BASE_URL`), and verify `python manage.py check` passes with zero issues.
- [x] 1.3 Create initial `README.md` documenting setup, CSV import, routing provider configuration, and API usage, and verify all referenced paths and commands match the scaffolded project.

## 2. Fuel Station Catalog & Offline CSV Importer

- [x] 2.1 Generate and bundle a compact public-domain offline USA contiguous-states city and ZIP gazetteer (`stations/data/us_gazetteer.json.gz`) covering the 48 contiguous states + DC, and verify lookup coverage against the unique `(City, State)` values in `fuel-prices-for-be-assessment.csv`.
- [x] 2.2 Implement the `FuelStation` model (with `(latitude, longitude)` and `(state, city)` indexes, `opis_id` uniqueness, price metadata, and `geocode_precision`), generate and apply Django migrations, and verify schema creation via Django model tests.
- [x] 2.3 Implement the `import_fuel_prices` management command (`--price-strategy min|mean|last`) with whitespace cleaning, contiguous-USA filtering (excluding Canadian provinces, `AK`, `HI`), `OPIS Truckstop ID` deduplication, invalid-price rejection, and offline coordinate resolution, plus bounding-box lookup queries in `stations/services.py`.
- [x] 2.4 Add unit tests in `stations/tests.py` covering Canadian/non-contiguous exclusion, multi-price deduplication, invalid price handling, idempotent re-imports, and indexed bounding-box queries, and verify `python manage.py test stations` passes.
- [x] 2.5 Run `python manage.py import_fuel_prices fuel-prices-for-be-assessment.csv` against the workspace CSV and verify the import summary reports expected USA station count (~6,626 deduplicated stations) and zero Canadian rows persisted.

## 3. Local US Location Resolution & Single-Call Routing

- [x] 3.1 Implement `LocationResolver` in `routing/geocoder.py` supporting `"lat,lon"`, 5-digit USA ZIP codes, `"City, ST"`, `"City, State"`, common major-metro aliases, and strict contiguous-USA bounds validation, and verify unit tests in `routing/tests.py` pass for valid inputs and reject Canadian, Alaskan, Hawaiian, and unknown inputs without external calls.
- [x] 3.2 Implement the `RouteCache` model (keyed by provider + quantized start/finish coordinates) and apply migrations, verifying cache read/write and coordinate quantization behavior in `routing/tests.py`.
- [x] 3.3 Implement pluggable `RoutingProvider` clients (`OSRMRoutingProvider` and `OpenRouteServiceRoutingProvider`) in `routing/providers.py` and the cached route service in `routing/services.py` using `httpx`, and verify mocked-HTTP tests confirm exactly 1 external call on cache miss, 0 calls on cache hit, and clean error handling for timeouts/unroutable trips.

## 4. Corridor Matching & Exact Optimal Fuel Planner

- [x] 4.1 Implement chunked bounding-box corridor matching and equirectangular polyline projection in `optimizer/corridor.py`, and verify unit tests in `optimizer/tests.py` confirm accurate `route_mile` projection, perpendicular `distance_from_route_miles` filtering, and fast execution on long polylines.
- [x] 4.2 Implement the exact two-state + RMQ dynamic-programming fuel planner in `optimizer/planner.py` enforcing 500-mile default range, 10 MPG default efficiency, tank capacity limits, deterministic tie-breaking, zero-stop short trips, and infeasible-gap errors.
- [x] 4.3 Add comprehensive optimizer unit tests in `optimizer/tests.py` verifying global optimality against a brute-force reference solver on multi-swing price graphs (`cheap -> expensive -> cheap`, mandatory single intermediate stop, multi-stop cross-country routes, short trips, and > 500-mile station gaps), and verify `python manage.py test optimizer` passes.

## 5. Route Fuel API & Interactive Map View

- [x] 5.1 Implement request validation, GeoJSON `FeatureCollection` + encoded polyline response builder (`optimizer/map_builder.py`), and `GET`/`POST /api/v1/route-fuel/` plus `GET /api/v1/health/` endpoints in `api/`.
- [x] 5.2 Implement the server-rendered Leaflet + OpenStreetMap interactive map view (`GET /api/v1/route-fuel/map`) displaying the route polyline, numbered fuel stop markers with price/gallons/cost popups, and trip summary banner with zero map API keys.
- [x] 5.3 Add API integration tests in `api/tests.py` verifying `GET` and `POST` JSON schemas, `400` validation errors, `422` non-US/unroutable errors, `502`/`504` upstream errors, HTML map rendering, and `external_routing_calls` / `cache_hit` metadata, and verify `python manage.py test api` passes.
- [x] 5.4 Update `README.md` with verified `curl` request/response examples and endpoint documentation matching the implemented API routes.

## 6. End-to-End Verification & Performance Check

- [x] 6.1 Run end-to-end API checks against the imported `fuel-prices-for-be-assessment.csv` database for both short (`< 500` miles) and multi-stop cross-country (`> 1,500` miles) USA routes via mocked/live routing, verifying route GeoJSON validity, 500-mile range adherence, total cost calculation at 10 MPG, cached response time `< 150 ms`, and full `python manage.py test` green pass.
