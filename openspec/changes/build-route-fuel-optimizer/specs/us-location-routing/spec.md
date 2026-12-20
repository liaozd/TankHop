# Spec Delta

## Purpose

Resolve United States start and finish locations locally with strict contiguous-USA validation and retrieve road route geometry and distance from a free external routing API in at most one call per uncached trip.

## ADDED Requirements

### Requirement: Local US Location Resolution
The system SHALL accept start and finish locations expressed as `"City, ST"`, `"City, State Name"`, 5-digit USA ZIP codes, or `"lat,lon"` coordinate pairs, and SHALL resolve them locally without external geocoding API calls whenever the location exists in the local USA gazetteer.

#### Scenario: Resolve City and State abbreviation
- **WHEN** a request provides `start="Austin, TX"` and `finish="Denver, CO"`
- **THEN** the system resolves both inputs to geographic `(latitude, longitude)` coordinates locally with zero external geocoding calls

#### Scenario: Resolve coordinate pair input
- **WHEN** a request provides `start="30.2672,-97.7431"` and `finish="39.7392,-104.9903"`
- **THEN** the system parses both coordinate pairs directly and validates that they lie within the contiguous United States

#### Scenario: Ambiguous or unknown US location
- **WHEN** a request provides a location string that cannot be unambiguously resolved to a USA place or valid coordinate pair
- **THEN** the system rejects the request with a validation error identifying the unrecognized location

### Requirement: Contiguous USA Boundary Validation
The system MUST verify that both start and finish locations lie within the road-connected contiguous United States (48 contiguous states plus DC) before invoking any external routing provider, and MUST reject non-US, Alaskan, or Hawaiian locations.

#### Scenario: Reject non-US destination
- **WHEN** a request specifies a start or finish location in Canada or another country outside the USA
- **THEN** the system rejects the request with a client validation error without calling the external routing API

#### Scenario: Reject Hawaii or Alaska location
- **WHEN** a request specifies a start or finish location in Hawaii or Alaska
- **THEN** the system rejects the request with a client validation error explaining that only contiguous USA road routes are supported

### Requirement: Single-Call Free Routing API Integration
The system SHALL retrieve the driving route geometry, total distance in miles, and estimated duration from a configurable free routing provider using at most one external routing API call per uncached route request.

#### Scenario: Uncached route request makes one external call
- **WHEN** a valid USA route request is not present in the route cache
- **THEN** the system sends exactly one route request to the configured free routing provider and returns the decoded route polyline, distance in miles, and duration

#### Scenario: External routing provider failure or timeout
- **WHEN** the configured routing provider returns an error, rate-limit response, or times out
- **THEN** the system returns a structured upstream service error without crashing and reports the routing failure reason

#### Scenario: Unroutable road path between valid points
- **WHEN** the routing provider reports that no drivable road route connects start and finish
- **THEN** the system returns an explicit unroutable-trip error to the caller

### Requirement: Deterministic Route Caching
The system SHALL cache retrieved route geometries and distances keyed by normalized start and finish coordinates (and routing provider) so repeated queries for the same endpoints avoid external API calls.

#### Scenario: Cached route avoids external routing call
- **WHEN** a subsequent request asks for a route whose normalized start and finish coordinates already exist in the route cache
- **THEN** the system serves the cached route geometry and distance with zero external routing API calls
