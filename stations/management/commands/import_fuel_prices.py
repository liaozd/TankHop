from __future__ import annotations

from pathlib import Path

from django.core.management.base import BaseCommand, CommandError, CommandParser

from stations.services import VALID_PRICE_STRATEGIES, import_fuel_prices_csv


class Command(BaseCommand):
    help = 'Import, clean, deduplicate, and geocode USA fuel stations from a CSV file.'

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            'csv_path',
            type=str,
            help='Path to the fuel prices CSV file.',
        )
        parser.add_argument(
            '--price-strategy',
            choices=VALID_PRICE_STRATEGIES,
            default='min',
            help='How to aggregate multiple price rows for the same OPIS Truckstop ID (default: min).',
        )

    def handle(self, *args, **options) -> None:
        csv_path = Path(options['csv_path'])
        strategy = options['price_strategy']
        try:
            summary = import_fuel_prices_csv(csv_path, price_strategy=strategy)
        except (FileNotFoundError, ValueError) as exc:
            raise CommandError(str(exc)) from exc

        self.stdout.write(
            self.style.SUCCESS(
                f'Imported {summary.imported_stations} USA fuel stations '
                f'(strategy={strategy}) from {csv_path}'
            )
        )
        self.stdout.write(
            f'  Total CSV rows read:      {summary.total_rows}\n'
            f'  Skipped non-US rows:      {summary.skipped_non_us}\n'
            f'  Skipped invalid rows:     {summary.skipped_invalid}\n'
            f'  Skipped unresolved rows:  {summary.skipped_unresolved}\n'
            f'  Merged duplicate rows:    {summary.merged_duplicates}'
        )
        if summary.unresolved_locations:
            locs = ', '.join(f'{c}, {s}' for c, s in summary.unresolved_locations[:10])
            self.stdout.write(
                self.style.WARNING(
                    f'  Unresolved cities ({len(summary.unresolved_locations)}): {locs}'
                )
            )
