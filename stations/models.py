from django.db import models


class FuelStation(models.Model):
    opis_id = models.IntegerField(unique=True, db_index=True)
    name = models.CharField(max_length=255)
    address = models.CharField(max_length=255)
    city = models.CharField(max_length=128)
    state = models.CharField(max_length=2, db_index=True)
    rack_id = models.IntegerField(null=True, blank=True)
    retail_price = models.DecimalField(max_digits=6, decimal_places=4)
    min_price = models.DecimalField(max_digits=6, decimal_places=4, null=True, blank=True)
    max_price = models.DecimalField(max_digits=6, decimal_places=4, null=True, blank=True)
    source_row_count = models.PositiveIntegerField(default=1)
    latitude = models.FloatField()
    longitude = models.FloatField()
    geocode_precision = models.CharField(max_length=32, default='city_centroid')
    is_active = models.BooleanField(default=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [
            models.Index(fields=['latitude', 'longitude'], name='station_lat_lon_idx'),
            models.Index(fields=['state', 'city'], name='station_state_city_idx'),
        ]
        ordering = ['opis_id']

    def __str__(self) -> str:
        return f'{self.name} ({self.city}, {self.state}) - ${self.retail_price}'
