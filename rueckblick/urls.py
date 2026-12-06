"""Addresses of the year in review."""

from . import views
from django.urls import path


app_name = 'rueckblick'

urlpatterns = [
    path('', views.mine, name='mine'),
    path('<str:token>/', views.show, name='show'),
    path('<str:token>/alle.zip', views.archive, name='archive'),
    path('<str:token>/<slug:key>-<str:fmt>.png', views.picture, name='picture'),
]
