# Spec Delta

## Purpose

Maintain a cleaned, deduplicated, and spatially queryable catalog of United States fuel stations ingested from raw CSV price files so route fuel planning can execute locally without external geocoding calls.

## ADDED Requirements

### Requirement: CSV Fuel Price Ingestion
The system SHALL provide an offline ingestion workflow that loads fuel station records from a CSV file containing `OPIS Truckstop ID`, `Truckstop Name`, `Address`, `City`, `State`, `Rack ID`, and `Retail Price` into persistent local storage.

#### Scenario: Import valid USA CSV file
- **WHEN** an operator runs the fuel-price import workflow against a valid CSV containing USA station records
- **THEN** the system parses every valid USA row, normalizes whitespace, and persists the stations with their retail prices and metadata

#### Scenario: Re-import is idempotent
- **WHEN** the same CSV file is imported more than once
- **THEN** the system updates existing station records without creating duplicate station entries

### Requirement: US-Only Station Filtering
The system SHALL restrict persisted fuel stations to the 48 contiguous United States (and DC when present) and SHALL exclude non-US records (such as Canadian provinces) and non-contiguous states or territories outside the road-connected USA network.

#### Scenario: Exclude Canadian records during import
- **WHEN** the input CSV contains rows with Canadian province codes such as `AB`, `ON`, or `BC`
- **THEN** those rows are excluded from the persisted catalog and counted in the import summary as skipped non-US rows

#### Scenario: Exclude non-contiguous US states
- **WHEN** the input CSV contains rows with `AK` or `HI` state codes
- **THEN** those rows are excluded from the persisted catalog and reported in the import summary

### Requirement: Duplicate Station Deduplication and Price Resolution
The system SHALL deduplicate multiple CSV rows sharing the same station identifier (`OPIS Truckstop ID`) into a single canonical station record using a deterministic retail price selection rule, while recording the observed price count and chosen retail price.

#### Scenario: Multiple conflicting prices for one station
- **WHEN** the input CSV contains multiple rows for the same `OPIS Truckstop ID` with differing `Retail Price` values
- **THEN** the system persists exactly one canonical station record with a deterministic aggregated retail price and retains the count of merged source rows

#### Scenario: Invalid or non-positive retail price
- **WHEN** a CSV row contains a missing, non-numeric, zero, or negative `Retail Price`
- **THEN** the system skips that invalid row without aborting the import and records the count of rejected rows

### Requirement: Offline Station Coordinate Resolution
The system SHALL resolve each imported USA station to geographic `(latitude, longitude)` coordinates offline without calling external geocoding APIs during import or request serving, and SHALL store a coordinate precision indicator alongside each station.

#### Scenario: Resolve station from local gazetteer
- **WHEN** a station has a valid USA `City` and `State` present in the local geographic gazetteer
- **THEN** the system assigns the corresponding `(latitude, longitude)` coordinates and marks the coordinate precision level

#### Scenario: Unresolvable station location
- **WHEN** a station's `City` and `State` cannot be matched in the local geographic gazetteer
- **THEN** the system skips the station from active spatial querying and reports the unresolved count in the import summary

### Requirement: Fast Spatial Bounding-Box Station Lookup
The system SHALL support querying fuel stations within a geographic bounding box with indexed latitude/longitude filtering so route-corridor candidate retrieval completes locally in milliseconds.

#### Scenario: Query stations inside a route corridor bounding box
- **WHEN** the route planner queries active stations within a `(min_lat, max_lat, min_lon, max_lon)` bounding box
- **THEN** the system returns all active stations inside that box with their coordinates and retail prices without performing any external network calls
