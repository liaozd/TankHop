"""
URL configuration for tankhop project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/6.1/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.contrib import admin
from django.urls import include, path

from api.views import leaflet_css_view, leaflet_js_view, route_fuel_map_view

urlpatterns = [
    path('admin/', admin.site.urls),
    path('', route_fuel_map_view, name='home'),
    path('static/api/vendor/leaflet/leaflet.css', leaflet_css_view, name='leaflet-css'),
    path('static/api/vendor/leaflet/leaflet.js', leaflet_js_view, name='leaflet-js'),
    path('api/v1/', include('api.urls')),
]
