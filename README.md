# TankHop

Fast USA route & cost-optimal fuel stop planning API built with latest stable Django and SQLite.

![TankHop interactive route planner with an optimized New York to San Francisco fuel route](docs/images/route-planner.png)

Given a start and finish location within the contiguous United States, TankHop fetches the driving route in at most **1 external routing API call** (and 0 calls on repeated trips via SQLite route caching), matches fuel stations along the route corridor from an imported fuel-price catalog, computes the globally optimal multi-stop fueling plan under a **500-mile** maximum range and **10 MPG** fuel efficiency, and returns both structured JSON (with GeoJSON + encoded polyline) and a key-free interactive Leaflet/OpenStreetMap HTML map.

## Project Structure

- `tankhop/` — Django project settings (SQLite WAL mode, env-driven routing config) and root URLs.
- `stations/` — Offline USA gazetteer, `FuelStation` model, CSV cleaning/import management command, and indexed bounding-box queries.
- `routing/` — Local US `LocationResolver`, `RouteCache` model, and pluggable free routing providers (OSRM / OpenRouteService).
- `optimizer/` — Pure-Python route-corridor projection, exact two-state + RMQ dynamic-programming fuel planner, and GeoJSON builder.
- `api/` — Versioned REST API endpoints (`/api/v1/route-fuel/`, `/api/v1/route-fuel/map`, `/api/v1/health/`).

## Setup

Requires Python `>= 3.12` (recommended: [`uv`](https://docs.astral.sh/uv/)).

```bash
uv sync
source .venv/bin/activate
python manage.py migrate
python manage.py check
```

## Importing Fuel Prices

Import and clean the provided fuel prices CSV offline (filters non-US/Canadian rows, trims whitespace, deduplicates by `OPIS Truckstop ID`, and resolves coordinates locally without external geocoding calls):

```bash
python manage.py import_fuel_prices fuel-prices-for-be-assessment.csv
```

Optional price aggregation strategy for duplicate station rows (`min` default, `mean`, or `last`):

```bash
python manage.py import_fuel_prices fuel-prices-for-be-assessment.csv --price-strategy min
```

## Routing Provider Configuration

TankHop makes **1 external routing call** per uncached route (0 calls on cache hits). Configure via environment variables or `.env`:

| Variable | Default | Description |
| --- | --- | --- |
| `ROUTING_PROVIDER` | *(auto)* | `ors` or `osrm`. When unset, uses `ors` if `ORS_API_KEY` is set, otherwise `osrm`. |
| `ORS_API_KEY` | *(empty)* | Free API key from [OpenRouteService](https://openrouteservice.org/) (2,000 req/day free tier). |
| `ORS_BASE_URL` | `https://api.openrouteservice.org` | OpenRouteService API base URL. |
| `OSRM_BASE_URL` | `https://router.project-osrm.org` | OSRM server base URL (point to a self-hosted Docker OSRM container for production). |
| `ROUTING_TIMEOUT_SECONDS` | `10.0` | Upstream routing HTTP timeout in seconds. |
| `ROUTE_CACHE_DECIMALS` | `4` | Coordinate rounding precision (~11 m) for SQLite route cache keys. |
| `DJANGO_FORCE_SCRIPT_NAME` | *(empty)* | URL prefix when hosted behind a proxy that strips it (e.g. `/ext/tankhop`). |

## Running with Docker (Recommended)

One-command production deployment using **Gunicorn + SQLite WAL** with a persistent named volume (`tankhop_data:/app/data`). On first startup, the entrypoint automatically runs migrations and imports `fuel-prices-for-be-assessment.csv` (mounted read-only) into SQLite if the station catalog is empty.

```bash
cp .env.docker.example .env   # optional: customize port, ORS_API_KEY, workers, etc.
docker compose up -d --build
```

Verify container health and endpoints:

```bash
docker compose ps
curl http://127.0.0.1:8000/api/v1/health/
```

Open the interactive map planner in your browser:

- Planner & live map UI: `http://127.0.0.1:8000/`
- Direct pre-loaded route map: `http://127.0.0.1:8000/api/v1/route-fuel/map?start=Chicago,IL&finish=Los+Angeles,CA`

Useful Docker commands:

```bash
docker compose logs -f tankhop     # follow Gunicorn & startup logs
docker compose restart tankhop     # restart (retains imported stations & route cache)
docker compose down                # stop and remove container (keeps tankhop_data volume)
docker compose down -v             # stop and wipe persisted SQLite volume
```

> Note: The Docker image does not bake `fuel-prices-for-be-assessment.csv` into image layers; `docker-compose.yml` mounts it read-only at runtime. To import a different CSV manually inside the container:
> ```bash
> docker compose exec tankhop python manage.py import_fuel_prices /path/to/prices.csv --price-strategy min
> ```

## Automated Remote Deployment with Ansible

Reusable Ansible playbooks live under `deploy/ansible/` to deploy the Dockerized TankHop to any Linux server with Docker Compose v2. Two access modes via `tankhop_access_mode`:

- `basic_auth` — app container + an isolated Nginx Basic Auth sidecar (zero host Nginx / port 80 conflict).
- `upstream_proxy` — single container only: the app port is published and a DOCKER-USER firewall rule allows connections from one entry server's address only (`tankhop_proxy_allow_cidr`). The entry server terminates sessions (e.g. path-mounts TankHop behind another site's login), sends its own address as `Host` (include it in `DJANGO_ALLOWED_HOSTS`), and strips `/ext/tankhop/` before forwarding, so TankHop serves its pages under that path prefix via `DJANGO_FORCE_SCRIPT_NAME`.

All real server addresses, passwords and API keys are kept strictly in git-ignored local files:

```bash
cp deploy/ansible/inventory.example.ini deploy/ansible/inventory.local.ini
mkdir -p deploy/ansible/group_vars
cp deploy/ansible/group_vars/all.example.yml deploy/ansible/group_vars/all.yml
# Edit inventory.local.ini and group_vars/all.yml with your server & secrets

uvx --python 3.12 --from 'ansible-core<2.17' \
  env ANSIBLE_CONFIG=deploy/ansible/ansible.cfg \
  ansible-playbook deploy/ansible/deploy.yml
```

What the playbook automates:
- Syncs application files and optional fuel CSV to `/opt/tankhop` and generates a persistent Django `SECRET_KEY`.
- `basic_auth`: builds and starts `tankhop-api` + `tankhop-nginx` sidecar exposing the configured port with HTTP Basic Auth (`openssl passwd -apr1`).
- `upstream_proxy`: builds and starts the single `tankhop-api` container and installs the DOCKER-USER allow-list rule (matched on the connection's ORIGINAL destination port and request direction only — DNAT rewrites dport before DOCKER-USER runs, and replies share the original tuple), plus a systemd unit that re-applies the rule after a reboot.
- Automatically verifies the deployment (401 behind Basic Auth, in-container health, and so on).

## Running Locally (without Docker)

```bash
python manage.py runserver
```

## API Endpoints

### 1. Interactive Web Planner & Route Map (HTML, Zero API Keys)

- Landing planner: `http://127.0.0.1:8000/` or `http://127.0.0.1:8000/api/v1/route-fuel/map`
- Pre-loaded route map: `http://127.0.0.1:8000/api/v1/route-fuel/map?start=Chicago,IL&finish=Los+Angeles,CA`

Features a full-bleed interactive Leaflet map with 3 free tile themes (CARTO Dark, CARTO Light Voyager, OpenStreetMap), floating glass route planner with popular USA corridor quick-picks, adjustable vehicle range/MPG/corridor settings, an interactive SVG price & mileage timeline, numbered fuel stop markers with popups, raw JSON link, shareable URLs, and GeoJSON download.

### 2. Health Check

```bash
curl http://127.0.0.1:8000/api/v1/health/
```

Response:
```json
{"status": "ok", "stations_loaded": 6621}
```

### 3. Optimal Route & Fuel Plan (JSON + GeoJSON)

Supports both `POST` (JSON body) and `GET` (query parameters):

```bash
curl -X POST http://127.0.0.1:8000/api/v1/route-fuel/ \
  -H "Content-Type: application/json" \
  -d '{"start": "Chicago, IL", "finish": "Los Angeles, CA"}'
```

Or via `GET` with optional vehicle parameters (`max_range_miles` default `500`, `mpg` default `10`, `corridor_miles` default `5.0`):

```bash
curl "http://127.0.0.1:8000/api/v1/route-fuel/?start=Austin,TX&finish=Oklahoma%20City,OK&max_range_miles=500&mpg=10"
```

Response shape (abbreviated):

```json
{
  "start": {"query": "Austin, TX", "label": "Austin, TX", "latitude": 30.27, "longitude": -97.74, "state": "TX"},
  "finish": {"query": "Oklahoma City, OK", "label": "Oklahoma City, OK", "latitude": 35.47, "longitude": -97.52, "state": "OK"},
  "route": {
    "total_distance_miles": 387.1,
    "estimated_duration_minutes": 351.4,
    "encoded_polyline": "..."
  },
  "fuel_stops": [],
  "summary": {
    "total_fuel_cost_usd": 108.35,
    "total_gallons_consumed": 38.71,
    "total_gallons_purchased": 38.71,
    "initial_fuel_gallons": 38.71,
    "initial_fuel_price_usd": 2.799,
    "initial_fuel_cost_usd": 108.35,
    "stop_count": 0,
    "vehicle_max_range_miles": 500.0,
    "vehicle_mpg": 10.0
  },
  "route_map": {
    "geojson": {"type": "FeatureCollection", "features": ["..."]}
  },
  "metadata": {
    "routing_provider": "osrm",
    "external_routing_calls": 1,
    "cache_hit": false,
    "response_time_ms": 67.61
  }
}
```

## Running Tests

```bash
python manage.py test
```
