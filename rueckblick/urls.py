"""Addresses of the year in review."""

from . import views
from django.urls import path


app_name = 'rueckblick'

urlpatterns = [
    path('', views.mine, name='mine'),
    path('<str:token>/', views.show, name='show'),
    path('<str:token>/story/', views.show, {'fmt': 'story'}, name='story'),
    path('<str:token>/wide/', views.show, {'fmt': 'wide'}, name='wide'),
    path('<str:token>/alle/', views.archive, name='archive'),  # no .zip ending: proxies refuse those
    path('<str:token>/<slug:key>-<str:fmt>.png', views.picture, name='picture'),
]
