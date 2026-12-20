from django.urls import path

from api.views import health_view, locations_view, route_fuel_map_view, route_fuel_view

app_name = 'api'

urlpatterns = [
    path('health/', health_view, name='health'),
    path('locations/', locations_view, name='locations'),
    path('route-fuel/', route_fuel_view, name='route-fuel'),
    path('route-fuel/map', route_fuel_map_view, name='route-fuel-map'),
    path('route-fuel/map/', route_fuel_map_view, name='route-fuel-map-slash'),
]
