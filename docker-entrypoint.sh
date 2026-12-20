#!/usr/bin/env bash
set -euo pipefail

DB_PATH="${DJANGO_DB_PATH:-/app/data/db.sqlite3}"
mkdir -p "$(dirname "$DB_PATH")"

python manage.py migrate --noinput

AUTO_IMPORT="${AUTO_IMPORT_FUEL_CSV:-true}"
FUEL_CSV="${FUEL_CSV_PATH:-/app/fuel-prices-for-be-assessment.csv}"
PRICE_STRATEGY="${FUEL_PRICE_STRATEGY:-min}"

if [ "${AUTO_IMPORT,,}" = "true" ] && [ -f "$FUEL_CSV" ]; then
  STATION_COUNT="$(python -c "import os, django; os.environ.setdefault('DJANGO_SETTINGS_MODULE','tankhop.settings'); django.setup(); from stations.models import FuelStation; print(FuelStation.objects.filter(is_active=True).count())")"
  if [ "$STATION_COUNT" = "0" ]; then
    echo "[TankHop] Empty station catalog detected; importing from $FUEL_CSV (strategy=$PRICE_STRATEGY)..."
    python manage.py import_fuel_prices "$FUEL_CSV" --price-strategy "$PRICE_STRATEGY"
  else
    echo "[TankHop] Station catalog already populated ($STATION_COUNT active stations); skipping auto-import."
  fi
fi

exec "$@"
