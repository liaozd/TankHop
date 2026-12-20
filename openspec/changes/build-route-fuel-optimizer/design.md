# Design

## Context

This is a greenfield Django project in `/Users/liaozhuodi/git-repos/TankHop` (see `proposal.md` for motivation and `specs/*/spec.md` for behavior contracts). The workspace currently contains only the raw price dataset `fuel-prices-for-be-assessment.csv`:

- **8,151 total rows**: 7,531 USA rows across **6,626 unique `OPIS Truckstop ID` stations** in the 48 contiguous states (missing `AK`, `HI`, `DC`), plus **620 Canadian rows** across 9 provinces (`AB`, `BC`, `MB`, `NB`, `NS`, `ON`, `QC`, `SK`, `YT`).
- **Duplicate & multi-price stations**: 568 unique USA stations have 2–6 rows with different prices (mean spread `$0.10`, max `$0.90`), with no timestamp or fuel-grade column.
- **Non-standard addresses and no coordinates**: Only 8 of 7,531 USA rows start with a street number; 4,393 contain `EXIT` strings (e.g., `I-44, EXIT 283 & US-69`), 3,653 contain highway intersections, 976 `City` values have trailing spaces, and there are no latitude/longitude columns.
- **Environment**: Python 3.14 (`uv` available), SQLite database (`db.sqlite3`), latest stable Django (`>=5.2`).

## Goals / Non-Goals

**Goals:**
- Deliver a self-contained, zero-C-extension Django + SQLite service that starts quickly and responds in `< 150 ms` for cached routes (and `< 100 ms` for local corridor matching + optimization after routing).
- Make **at most 1 external routing API call** per uncached route request (0 calls for local US geocoding, spatial lookup, optimization, and cached routes).
- Compute a mathematically exact, globally cost-optimal multi-stop fuel plan under the 500-mile range and 10 MPG model.
- Keep the architecture modular so routing providers and fuel price CSV sources are cleanly isolated.

**Non-Goals:**
- No real-time fuel price scraping or paid fuel price API integration (the system operates on the imported CSV snapshot).
- No PostGIS/PostgreSQL, Redis, Celery, or distributed infrastructure (SQLite + in-process computation is more than sufficient for 6,626 stations).
- No user accounts, authentication, or heavy frontend SPA (only JSON API endpoints and a lightweight single-page Leaflet HTML map view).
- No truck-specific legal routing constraints (bridge heights, axle weights, hazmat restrictions).

## Decisions

### 1. Project Layout & Django Stack
- **Decision**: Use latest stable Django (`django>=5.2`) with **SQLite** (WAL mode enabled) and **Django REST Framework (`djangorestframework`)** for request parsing, validation, and JSON rendering, plus `httpx` for outbound routing calls and `polyline` for compact route encoding.
- **Structure**:
  - `tankhop/` — Django project settings, root URLs, WSGI/ASGI config.
  - `stations/` — `FuelStation` model, offline US gazetteer loader, `import_fuel_prices` management command, spatial bounding-box queries.
  - `routing/` — Local US `LocationResolver`, `RouteCache` model, pluggable `RoutingProvider` interface (`OSRMRoutingProvider`, `OpenRouteServiceRoutingProvider`).
  - `optimizer/` — Pure-Python route corridor projection (`corridor.py`), exact DP fuel planner (`planner.py`), GeoJSON & HTML map builders (`map_builder.py`).
  - `api/` — Versioned HTTP views (`/api/v1/route-fuel/`, `/api/v1/route-fuel/map`, `/api/v1/health/`), serializers, and structured error handling.
- **Alternatives considered**:
  - *PostGIS + GeoDjango*: Adds GDAL/GEOS native library setup friction, especially on Python 3.14/macOS, for only 6,626 static points. Rejected in favor of indexed SQLite bounding-box queries.
  - *Django Ninja*: Viable, but DRF has mature, explicit Django 6.x compatibility and standard serializer semantics with minimal magic.

### 2. Offline Station Ingestion & Gazetteer Geocoding
- **Decision**: Bundle a compact offline USA geographic gazetteer (`stations/data/us_gazetteer.json.gz`, derived from public-domain GeoNames/US Census populated places and ZIP codes, covering all 48 contiguous states + DC) and resolve all 6,626 stations offline during `python manage.py import_fuel_prices <csv>`.
- **Cleaning & Deduplication Rules**:
  - Strip leading/trailing whitespace on all columns; filter `State` strictly to the 48 contiguous states + `DC` (skipping Canadian provinces, `AK`, `HI`).
  - Validate `Retail Price` is a finite positive `Decimal`; skip invalid rows and tally counts in the import report.
  - Deduplicate by `OPIS Truckstop ID` with deterministic price aggregation (`--price-strategy min|mean|last`, defaulting to `min` as the best observed price at that station, while persisting `source_row_count`, `min_price`, and `max_price`).
  - Match normalized `(city, state)` against the local gazetteer (`city_centroid` precision) and persist `(latitude, longitude)` with composite DB index `(latitude, longitude)`.
- **Alternatives considered**:
  - *Online Nominatim geocoding at import time*: At 1 req/sec, 6,626 stations take ~2 hours and fail on highway-exit strings (`I-44, EXIT 283`). Rejected.
  - *Runtime geocoding of stations*: Violates the 1–3 external API call budget and latency requirement. Rejected.

### 3. Local US Location Resolution & Single-Call Routing
- **Decision**: Resolve request `start` and `finish` strictly offline via `LocationResolver`:
  1. Direct `"lat,lon"` coordinate pairs validated against contiguous USA bounds (`24.4 <= lat <= 49.4`, `-125.0 <= lon <= -66.9`, excluding AK/HI/Canada/Mexico).
  2. 5-digit USA ZIP codes (`"90210"` or `"Chicago, 60601"`).
  3. `"City, ST"`, `"City, State"`, `"City ST"`, plus common major-metro aliases (e.g., `NYC`, `LA`, `SF`, `DC`).
  Unrecognized or non-US locations fail fast with `400`/`422` without touching any external API.
- **Routing Providers**: Abstract `RoutingProvider.get_route(start, finish) -> RouteResult`:
  - `OpenRouteServiceRoutingProvider`: Single `POST /v2/directions/driving-car/geojson` call (free tier: 2,000 req/day, 40 req/min) when `ORS_API_KEY` is configured.
  - `OSRMRoutingProvider`: Single `GET /route/v1/driving/{lon1},{lat1};{lon2},{lat2}?overview=full&geometries=geojson` call (zero-key default pointing to public OSRM demo for local evaluation, configurable via `OSRM_BASE_URL` for self-hosted Docker OSRM).
  - Selection: explicit `ROUTING_PROVIDER` env var if set; otherwise auto-select `ors` if `ORS_API_KEY` is present, else `osrm`.
- **Persistent Route Cache (`RouteCache`)**: Stores decoded route geometry and summary metrics in SQLite keyed by `(provider, round(start_lat, 4), round(start_lon, 4), round(finish_lat, 4), round(finish_lon, 4))` (~11 m quantization) so repeated trips incur `0` external calls.

### 4. Fast Pure-Python Corridor Matching
- **Decision**: Split the route polyline into ~50-mile spatial chunks, compute each chunk's expanded `(min_lat, max_lat, min_lon, max_lon)` bounding box (`corridor_miles` buffer), query active `FuelStation` rows via SQLite's `(latitude, longitude)` index, deduplicate candidate station IDs, and project each candidate onto local polyline segments using equirectangular cosine-corrected distance.
- **Rationale**: Avoids `scipy`/`rtree`/GDAL binary builds while keeping candidate projection for a 2,800-mile route under ~15 ms in pure Python.
- **Output**: Ordered list of `CorridorStation` (monotonic `route_mile`, `detour_miles`, station metadata, retail price). If dense metro corridors yield excessive overlapping stations, retain the cheapest station per `0.5`-mile bucket so optimizer input size stays bounded (`<= 600` candidates on coast-to-coast trips) without hurting cost optimality.

### 5. Exact Globally Optimal Multi-Stop Fuel Planner (DP)
- **Decision**: Model the trip as an exact DAG over `[Start (mile 0), S_1, ..., S_N, Destination (mile D)]` with vehicle range `R = max_range_miles` (default `500`), fuel economy `mpg` (default `10`), and tank capacity `C = R / mpg` (default `50` gallons).
- **Start Fuel Pricing Convention**:
  - The vehicle departs `start` with a full tank (`C` gallons) priced at the **start reference station** (the cheapest catalog station within `25` miles of start; if none is within 25 miles, the cheapest station in the initial `[0, min(25, corridor)]` fallback or nearest station within `[0, R]`).
  - If the entire route distance `D <= R` and no intermediate stop is cheaper after accounting for range, the vehicle can complete the trip with `0` intermediate stops (paying only for the fuel consumed, `D / mpg` gallons).
- **Exact Two-State Dynamic Programming (`dp_full`, `dp_empty`)**:
  - Track two states per node `i`:
    - `dp_full[i]`: minimum cost to reach node `i` and depart `i` with a **full tank (`C` gallons)**.
    - `dp_empty[i]`: minimum cost to reach node `i` with **0 gallons** remaining.
  - Transitions for every edge `i -> j` with `d = mile[j] - mile[i] <= R` (`need = d / mpg`):
    1. **Depart `j` full (`dp_full[j]`)**:
       - If `p[i] <= p[j]`: `dp_full[i] + need * p[j]` (departed `i` full, arrived with `C - need`, topped up `need` at `j`).
       - If `p[i] > p[j]`: `dp_empty[i] + (need + C) * p[j]` (departed `i` with exact `need`, arrived empty, filled `C` at `j`).
    2. **Arrive `j` empty (`dp_empty[j]`) when `p[i] > p[j]`**:
       - `dp_empty[i] + need * p[i]` (departed `i` with exact `need`, arrived empty at cheaper `j`).
    3. **Pass-through expensive intermediate stop (`i -> j -> k` where `dist(i, k) > R` and `dist(j, k) <= R`)**:
       - When leaving `i` full (`dp_full[i]`) and buying only enough at an expensive intermediate stop `j` (`p[j] > p[k]`) to reach cheaper `k` empty, the fuel bought at `j` is identically `dist(i, k) / mpg - C`, independent of `j`'s position in `[mile[k] - R, mile[i] + R]`.
       - Using a range-minimum query (RMQ sparse table over `p` on `[mile[k] - R, mile[i] + R]`), this evaluates all valid `(i, j, k)` transitions in $O(1)$ per `(i, k)` pair, preserving exact $O(N^2)$ global optimality with zero approximation!
  - **Finalization at Destination `T` (`mile = D`)**: Evaluate both `0`-stop arrival and optimal final-leg arrivals (both arriving with remaining tank capacity priced at last stop and arriving empty), and apply deterministic tie-breaking (prefer fewer fuel stops, then smaller total detour distance when total costs are within `$0.01`).
- **Alternatives considered**:
  - *Greedy "always drive to cheapest reachable station"*: Fails to account for partial-fill tank capacity interactions across 3+ consecutive price swings and cannot guarantee global optimality.
  - *Naive single-state "depart full" DP*: Overcharges on `cheap -> expensive -> cheap` legs by repricing fuel burned before the expensive station at the expensive station's price.

### 6. Route Map & API Response Format
- **JSON Response (`GET/POST /api/v1/route-fuel/`)**:
  - `start`, `finish` (resolved label + coordinates)
  - `route`: `total_distance_miles`, `estimated_duration_minutes`, `encoded_polyline`
  - `fuel_stops`: ordered list of `{station_id, name, address, city, state, latitude, longitude, route_mile, distance_from_route_miles, retail_price_usd, gallons_to_buy, stop_cost_usd}`
  - `summary`: `total_fuel_cost_usd`, `total_gallons_consumed`, `total_gallons_purchased`, `initial_fuel_cost_usd`, `stop_count`, `vehicle_max_range_miles`, `vehicle_mpg`
  - `route_map`: standard GeoJSON `FeatureCollection` (`LineString` for route + `Point` features for start, finish, and every fuel stop)
  - `metadata`: `routing_provider`, `external_routing_calls`, `cache_hit`, `response_time_ms`
- **HTML Map View (`GET /api/v1/route-fuel/map`)**: Server-rendered lightweight HTML template embedding the GeoJSON payload directly into a Leaflet map with OpenStreetMap tiles, numbered stop pins, interactive popups, and a top summary bar — zero frontend build step and zero API keys.

## Risks / Trade-offs

- **Public OSRM Demo Rate Limits** -> Default configuration works out of the box with zero keys for evaluation, caches routes in SQLite, and supports instant switch to OpenRouteService (`ORS_API_KEY`) or self-hosted Docker OSRM (`OSRM_BASE_URL`) via environment variables.
- **City-Centroid Station Geocoding Precision** -> Because the raw CSV lacks lat/lon and uses highway exit strings (`I-44, EXIT 283`), resolving by `(City, State)` places stations at their town centroid; the API explicitly exposes `geocode_precision` and `distance_from_route_miles` and uses a sensible default `corridor_miles=5.0` (adjustable up to e.g. 25 miles for sparse western states).
- **Static / Truckstop-Heavy Dataset** -> Some rural corridors may lack a station within 5 miles if only major truckstops exist in the CSV; the corridor query supports configurable `corridor_miles` and returns a clear `422` error if an unbridgeable gap > `max_range_miles` occurs.
- **Python 3.14 Wheel Compatibility** -> Keep dependencies pure-Python and minimal (`Django`, `djangorestframework`, `httpx`, `polyline`) to avoid native C-extension build failures on Python 3.14.
