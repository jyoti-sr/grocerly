"""
URL configuration for config project.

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
from inventory import views as inventory_views

urlpatterns = [
    path('admin/', admin.site.urls),
    path('', inventory_views.public_home, name='public_home'),
    path('robots.txt', inventory_views.robots_txt, name='robots_txt'),
    path('sitemap.xml', inventory_views.sitemap_xml, name='sitemap_xml'),
    path('manifest.webmanifest', inventory_views.pwa_manifest, name='pwa_manifest'),
    path('pwa-icon-192.png', inventory_views.pwa_icon, {'size': 192}, name='pwa_icon_192'),
    path('pwa-icon-512.png', inventory_views.pwa_icon, {'size': 512}, name='pwa_icon_512'),
    path('service-worker.js', inventory_views.service_worker, name='service_worker'),
    path('static/inventory/<str:asset_name>', inventory_views.inventory_static_asset, name='inventory_static_asset'),
    path('', include('inventory.urls')),
]
