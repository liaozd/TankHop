# Proposal

## Why

Planning cost-effective fuel stops across long USA road trips requires combining road routing with spatially indexed fuel prices under a vehicle's range and fuel-economy constraints. TankHop currently only contains a raw truckstop fuel price CSV (`fuel-prices-for-be-assessment.csv`) with no application code; we need a fast, self-contained Django + SQLite API that returns the route map, optimal fuel stops, and total fuel cost while making at most one external routing API call per uncached trip.

## What Changes

- Initialize a latest-stable Django project backed by SQLite with a clean, modular architecture (`stations`, `routing`, `optimizer`, `api`) and reproducible setup.
- Build an offline CSV ingestion and geocoding management command that cleans `fuel-prices-for-be-assessment.csv` (filtering out non-US/Canadian rows, trimming malformed whitespace, deduplicating 6,626 unique US stations with deterministic price selection, and resolving coordinates offline into SQLite).
- Add fast local US location resolution (supporting `City, ST`, `City, State`, US ZIP codes, and `lat,lon` inputs with contiguous-USA validation) so standard trip requests spend zero external geocoding calls.
- Integrate a pluggable free routing client (defaulting to free OSRM / OpenRouteService with SQLite route caching) limited to **1 external routing API call** per uncached route request.
- Implement fast corridor station matching along the route polyline and an exact dynamic-programming fuel optimizer assuming a **500-mile** maximum vehicle range and **10 MPG** fuel efficiency, returning optimal multi-stop fueling plans and total fuel spend.
- Expose JSON API endpoints (`GET/POST /api/v1/route-fuel/`) returning route GeoJSON, encoded polyline, optimal fuel stop details, and total fuel cost, plus an interactive HTML map view (`GET /api/v1/route-fuel/map`) rendered with Leaflet + OpenStreetMap tiles (no map API key required).
- Add automated unit and API integration tests covering CSV cleaning, offline geocoding, corridor matching, exact DP optimization, single-call routing behavior, edge cases (short trips, unroutable segments, non-US locations), and response latency.

## Capabilities

### New Capabilities
- `fuel-station-catalog`: Offline ingestion, cleaning, US-only deduplication, price aggregation, coordinate resolution, and spatial querying of fuel stations stored in SQLite.
- `us-location-routing`: Local US location parsing/geocoding with contiguous-USA validation, single-call free routing API integration, and persistent SQLite route caching.
- `fuel-stop-optimization`: Route-corridor station projection and globally cost-optimal multi-stop fuel planning under a 500-mile range and 10 MPG efficiency model.
- `route-map-api`: REST/HTTP API endpoints returning route geometry, optimal fuel stops, and total fuel cost in JSON and interactive map HTML formats.

### Modified Capabilities
<!-- None: greenfield project with no existing specs. -->

## Impact

- **New codebase**: Django project (`tankhop/`), domain apps (`stations/`, `routing/`, `optimizer/`), SQLite database (`db.sqlite3`), management commands, and test suite.
- **External dependencies**: Python 3.12+, latest stable Django, `httpx` (HTTP client for free routing API), `polyline` (optional compact route encoding); zero mandatory C-extension GIS libraries (no GDAL/PostGIS required).
- **Data file**: Uses the local `fuel-prices-for-be-assessment.csv` as the input to the offline ingestion command (the importer itself accepts any CSV matching the same schema).
- **External services**: 1 call per uncached route to the configured free routing provider (OSRM or OpenRouteService); 0 external calls for local geocoding, corridor matching, optimization, and map tile rendering on the client.
