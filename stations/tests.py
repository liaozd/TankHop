from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

from django.core.management import call_command
from django.db import IntegrityError
from django.test import TestCase

from stations.models import FuelStation
from stations.services import (
    get_stations_in_bbox,
    get_stations_in_bboxes,
    get_stations_near_point,
    import_fuel_prices_csv,
)


class FuelStationModelTests(TestCase):
    def test_create_station_and_enforce_unique_opis_id(self):
        station = FuelStation.objects.create(
            opis_id=7,
            name='WOODSHED OF BIG CABIN',
            address='I-44, EXIT 283 & US-69',
            city='Big Cabin',
            state='OK',
            rack_id=307,
            retail_price=Decimal('3.0073'),
            min_price=Decimal('3.0073'),
            max_price=Decimal('3.0073'),
            source_row_count=1,
            latitude=36.5376,
            longitude=-95.2219,
            geocode_precision='city_centroid',
        )
        self.assertEqual(str(station), 'WOODSHED OF BIG CABIN (Big Cabin, OK) - $3.0073')
        self.assertTrue(station.is_active)

        with self.assertRaises(IntegrityError):
            FuelStation.objects.create(
                opis_id=7,
                name='DUPLICATE',
                address='I-44',
                city='Big Cabin',
                state='OK',
                retail_price=Decimal('3.1000'),
                latitude=36.5376,
                longitude=-95.2219,
            )


class FuelStationImportAndQueryTests(TestCase):
    def _write_sample_csv(self, tmpdir: str) -> Path:
        csv_path = Path(tmpdir) / 'sample_fuel.csv'
        csv_path.write_text(
            'OPIS Truckstop ID,Truckstop Name,Address,City,State,Rack ID,Retail Price\n'
            '105,TA SAGINAW,"I-75, EXIT 144-B",Bridgeport   ,MI,260,3.269\n'
            '105,TA SAGINAW,"I-75, EXIT 144-B",Bridgeport,MI,260,3.429\n'
            '105,TA SAGINAW,"I-75, EXIT 144-B",Bridgeport,MI,260,3.339\n'
            '7,WOODSHED OF BIG CABIN,"I-44, EXIT 283 & US-69",Big Cabin,OK,307,3.0073\n'
            '500,CANADIAN STOP,HWY-1,Calgary,AB,100,3.999\n'
            '501,ONTARIO STOP,HWY-401,Toronto,ON,101,3.888\n'
            '502,ALASKA STOP,AK-1,Anchorage,AK,102,4.100\n'
            '503,HAWAII STOP,H-1,Honolulu,HI,103,4.500\n'
            '600,BAD PRICE STOP,I-10,Phoenix,AZ,200,-1.50\n'
            '601,ZERO PRICE STOP,I-10,Phoenix,AZ,200,0\n'
            '602,NON NUMERIC STOP,I-10,Phoenix,AZ,200,abc\n'
            '700,MYSTERY TOWN STOP,US-99,Zzzzxxyytt,CA,201,3.500\n',
            encoding='utf-8',
        )
        return csv_path

    def test_import_filters_non_us_deduplicates_and_handles_invalid_rows(self):
        with TemporaryDirectory() as tmpdir:
            csv_path = self._write_sample_csv(tmpdir)
            summary = import_fuel_prices_csv(csv_path, price_strategy='min')

        self.assertEqual(summary.total_rows, 12)
        self.assertEqual(summary.skipped_non_us, 4)
        self.assertEqual(summary.skipped_invalid, 3)
        self.assertEqual(summary.skipped_unresolved, 1)
        self.assertEqual(summary.merged_duplicates, 2)
        self.assertEqual(summary.imported_stations, 2)
        self.assertEqual(FuelStation.objects.count(), 2)

        ta = FuelStation.objects.get(opis_id=105)
        self.assertEqual(ta.city, 'Bridgeport')
        self.assertEqual(ta.state, 'MI')
        self.assertEqual(ta.retail_price, Decimal('3.2690'))
        self.assertEqual(ta.min_price, Decimal('3.2690'))
        self.assertEqual(ta.max_price, Decimal('3.4290'))
        self.assertEqual(ta.source_row_count, 3)
        self.assertEqual(ta.geocode_precision, 'city_centroid')

    def test_price_strategies_mean_and_last(self):
        with TemporaryDirectory() as tmpdir:
            csv_path = self._write_sample_csv(tmpdir)
            import_fuel_prices_csv(csv_path, price_strategy='mean')
            ta_mean = FuelStation.objects.get(opis_id=105)
            self.assertEqual(ta_mean.retail_price, Decimal('3.3457'))

            import_fuel_prices_csv(csv_path, price_strategy='last')
            ta_last = FuelStation.objects.get(opis_id=105)
            self.assertEqual(ta_last.retail_price, Decimal('3.3390'))

    def test_reimport_is_idempotent(self):
        with TemporaryDirectory() as tmpdir:
            csv_path = self._write_sample_csv(tmpdir)
            first = import_fuel_prices_csv(csv_path, price_strategy='min')
            second = import_fuel_prices_csv(csv_path, price_strategy='min')

        self.assertEqual(first.imported_stations, 2)
        self.assertEqual(second.imported_stations, 2)
        self.assertEqual(FuelStation.objects.count(), 2)

    def test_management_command_imports_cleanly(self):
        with TemporaryDirectory() as tmpdir:
            csv_path = self._write_sample_csv(tmpdir)
            call_command('import_fuel_prices', str(csv_path), price_strategy='min')

        self.assertEqual(FuelStation.objects.count(), 2)
        self.assertFalse(FuelStation.objects.filter(state__in=['AB', 'ON', 'AK', 'HI']).exists())

    def test_bounding_box_and_nearby_queries(self):
        with TemporaryDirectory() as tmpdir:
            csv_path = self._write_sample_csv(tmpdir)
            import_fuel_prices_csv(csv_path, price_strategy='min')

        # Big Cabin, OK is around (36.54, -95.22)
        ok_stations = get_stations_in_bbox(35.5, 37.5, -96.5, -94.0)
        self.assertEqual([s.opis_id for s in ok_stations], [7])

        both = get_stations_in_bboxes([
            (35.5, 37.5, -96.5, -94.0),
            (42.5, 44.5, -84.5, -83.0),
        ])
        self.assertEqual({s.opis_id for s in both}, {7, 105})

        nearby = get_stations_near_point(36.54, -95.22, radius_miles=15.0)
        self.assertEqual(len(nearby), 1)
        self.assertEqual(nearby[0][0].opis_id, 7)
        self.assertLess(nearby[0][1], 5.0)
