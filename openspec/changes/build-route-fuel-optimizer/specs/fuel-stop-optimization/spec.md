# Spec Delta

## Purpose

Match fuel stations along a computed USA driving route corridor and determine the globally cost-optimal fueling plan and total fuel expenditure under vehicle range and fuel-economy constraints.

## ADDED Requirements

### Requirement: Route Corridor Station Projection
The system SHALL identify candidate fuel stations from the local station catalog whose shortest perpendicular distance to the route polyline is within a configurable corridor width (defaulting to 5 miles) and SHALL project each candidate onto a monotonic cumulative route mile offset from the start location.

#### Scenario: Match stations along a cross-country route
- **WHEN** candidate lookup runs against a route polyline spanning multiple states
- **THEN** the system returns all active stations within the corridor width, each annotated with its cumulative `route_mile` and perpendicular `distance_from_route_miles`, ordered by ascending `route_mile`

#### Scenario: Exclude stations outside corridor width
- **WHEN** a catalog station lies farther from the route polyline than the configured corridor width
- **THEN** the system excludes that station from the candidate set for that route

### Requirement: Vehicle Range and Fuel Economy Constraints
The system SHALL enforce a configurable maximum vehicle range defaulting to 500 miles and a configurable fuel efficiency defaulting to 10 miles per gallon, and MUST ensure that no leg of the planned route exceeds the vehicle's maximum range on a full tank.

#### Scenario: Long route requiring multiple fuel stops
- **WHEN** the total route distance exceeds 500 miles (for example, 1,400 miles)
- **THEN** the system produces a multi-stop fueling plan where every segment between start, consecutive fuel stops, and finish is at most 500 miles

#### Scenario: Short route requiring no intermediate fuel stops
- **WHEN** the total route distance is at most the vehicle's maximum range and departing with a full tank reaches the destination without refueling
- **THEN** the system returns zero intermediate fuel stops and computes the total fuel cost for the full trip distance at 10 MPG

#### Scenario: Unreachable destination due to station gap
- **WHEN** a gap larger than the vehicle's maximum range exists between consecutive reachable stations or between the last station and the finish location
- **THEN** the system returns an explicit infeasible-route error indicating the gap cannot be bridged within the vehicle range

### Requirement: Globally Cost-Optimal Multi-Stop Fuel Plan
The system SHALL compute a globally cost-optimal sequence of fuel stops and per-stop fuel purchase quantities that minimizes total fuel expenditure for the entire route while respecting tank capacity (maximum range divided by MPG).

#### Scenario: Choose cheaper downstream station over immediate expensive station
- **WHEN** multiple reachable stations exist within the vehicle's range and a downstream station within range has a lower retail price
- **THEN** the system purchases only enough fuel at the more expensive upstream station to safely reach the cheaper downstream station and buys the remaining needed fuel at the cheaper station

#### Scenario: Total fuel cost reflects full trip consumption
- **WHEN** an optimal fuel plan is computed for any feasible route of distance `D` miles
- **THEN** the total money spent on fuel equals the sum of all fuel purchased across the trip (initial fuel plus en-route refuels), with total fuel consumed equal to `D / mpg` (within tank capacity limits)

#### Scenario: Deterministic tie-breaking between equal-cost plans
- **WHEN** two candidate fueling plans yield the same total fuel cost (within one cent)
- **THEN** the system deterministically prefers the plan with fewer fuel stops and smaller total detour distance
