from django.conf import settings
from rest_framework import serializers


class RouteFuelRequestSerializer(serializers.Serializer):
    start = serializers.CharField(max_length=200, allow_blank=False, trim_whitespace=True)
    finish = serializers.CharField(max_length=200, allow_blank=False, trim_whitespace=True)
    max_range_miles = serializers.FloatField(
        required=False,
        default=settings.DEFAULT_MAX_RANGE_MILES,
        min_value=1.0,
        max_value=2000.0,
    )
    mpg = serializers.FloatField(
        required=False,
        default=settings.DEFAULT_VEHICLE_MPG,
        min_value=1.0,
        max_value=200.0,
    )
    corridor_miles = serializers.FloatField(
        required=False,
        default=settings.DEFAULT_CORRIDOR_MILES,
        min_value=0.5,
        max_value=50.0,
    )
