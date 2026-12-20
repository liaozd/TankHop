from django.conf import settings
from django.db import models


def make_route_cache_key(
    provider: str,
    start_lat: float,
    start_lon: float,
    finish_lat: float,
    finish_lon: float,
    decimals: int | None = None,
) -> str:
    prec = settings.ROUTE_CACHE_DECIMALS if decimals is None else decimals
    return (
        f'{provider}:'
        f'{start_lat:.{prec}f},{start_lon:.{prec}f}->'
        f'{finish_lat:.{prec}f},{finish_lon:.{prec}f}'
    )


class RouteCache(models.Model):
    cache_key = models.CharField(max_length=128, unique=True, db_index=True)
    provider = models.CharField(max_length=32, db_index=True)
    start_lat = models.FloatField()
    start_lon = models.FloatField()
    finish_lat = models.FloatField()
    finish_lon = models.FloatField()
    distance_miles = models.FloatField()
    duration_seconds = models.FloatField()
    geometry = models.JSONField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self) -> str:
        return f'{self.cache_key} ({self.distance_miles:.1f} mi)'
