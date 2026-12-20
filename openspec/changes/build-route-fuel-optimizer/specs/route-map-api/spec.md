# Spec Delta

## Purpose

Expose fast HTTP endpoints that accept USA start and finish locations and return the optimal fuel plan, total fuel cost, and route map in both machine-readable JSON (GeoJSON + polyline) and interactive browser-renderable HTML formats.

## ADDED Requirements

### Requirement: Route Fuel Optimization JSON API
The system SHALL expose HTTP endpoints (`POST /api/v1/route-fuel/` with JSON body and `GET /api/v1/route-fuel/` with query parameters) that accept `start` and `finish` locations within the USA and optional vehicle parameters (`max_range_miles` defaulting to `500`, `mpg` defaulting to `10`, `corridor_miles` defaulting to `5.0`).

#### Scenario: Successful cross-country route fuel plan via POST
- **WHEN** a client sends `POST /api/v1/route-fuel/` with valid USA `start` and `finish` locations more than 500 miles apart
- **THEN** the system returns `200 OK` JSON containing the route GeoJSON, encoded polyline, total distance in miles, ordered optimal fuel stops with per-stop gallons and cost, total fuel cost in USD, and metadata

#### Scenario: Successful route fuel plan via GET query parameters
- **WHEN** a client sends `GET /api/v1/route-fuel/?start=Austin,TX&finish=Denver,CO`
- **THEN** the system returns the same `200 OK` JSON schema as the `POST` endpoint

#### Scenario: Invalid or missing required parameters
- **WHEN** a client omits `start` or `finish`, supplies blank strings, or supplies non-positive `max_range_miles`, `mpg`, or `corridor_miles`
- **THEN** the system returns `400 Bad Request` with a structured JSON error payload describing each invalid field

#### Scenario: Non-US or unroutable location error
- **WHEN** a client provides a start or finish outside the contiguous USA or a pair with no drivable route
- **THEN** the system returns `422 Unprocessable Entity` with a structured JSON error message and does not invoke external routing for out-of-bounds USA inputs

### Requirement: Route Map Payload in JSON Response
The system SHALL include a complete GeoJSON `FeatureCollection` in the JSON response containing the route `LineString` geometry and one `Point` feature per optimal fuel stop (plus start and finish markers) so any mapping client can render the route and stops without additional API calls.

#### Scenario: GeoJSON FeatureCollection structure
- **WHEN** a route fuel plan succeeds
- **THEN** `route_map.geojson` contains a `LineString` feature for the driving route and `Point` features for start, finish, and every recommended fuel stop with cost and station properties

### Requirement: Interactive HTML Route Map View
The system SHALL expose a browser-viewable HTML endpoint (`GET /api/v1/route-fuel/map?start=...&finish=...`) that renders the driving route polyline and all optimal fuel stop markers on an interactive map using free OpenStreetMap tiles with zero map API keys.

#### Scenario: Render interactive route map in browser
- **WHEN** a user opens `GET /api/v1/route-fuel/map?start=Chicago,IL&finish=Los+Angeles,CA`
- **THEN** the system returns `200 OK` HTML rendering the route path, numbered fuel stop markers showing station name, price per gallon, gallons to buy, stop cost, and route mile, alongside a trip summary banner showing total distance and total fuel cost

### Requirement: Fast Response and Single-Call Telemetry
The system SHALL return responses quickly (completing local post-routing computation in under 100 ms and returning cached routes in under 150 ms end-to-end) and SHALL include observability metadata (`routing_provider`, `external_routing_calls`, `cache_hit`, `response_time_ms`) in every successful JSON response.

#### Scenario: Metadata confirms zero external calls on cache hit
- **WHEN** a client requests the same USA start and finish pair a second time after the route has been cached
- **THEN** the JSON response reports `cache_hit: true` and `external_routing_calls: 0`
