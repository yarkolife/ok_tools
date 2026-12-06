"""Addresses of the year in review."""

from . import views
from django.urls import path


app_name = 'rueckblick'

urlpatterns = [
    path('', views.mine, name='mine'),
    path('kanal/<int:year>/', views.channel, name='channel'),
    path('kanal/<int:year>/story/', views.channel, {'fmt': 'story'}, name='channel_story'),
    path('kanal/<int:year>/wide/', views.channel, {'fmt': 'wide'}, name='channel_wide'),
    path('<str:token>/', views.show, name='show'),
    path('<str:token>/story/', views.show, {'fmt': 'story'}, name='story'),
    path('<str:token>/wide/', views.show, {'fmt': 'wide'}, name='wide'),
    path('<str:token>/alle/', views.archive, name='archive'),  # no .zip ending: proxies refuse those
    path('<str:token>/<slug:key>-<str:fmt>.png', views.picture, name='picture'),
]
