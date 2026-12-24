"""URLs for media files app."""

from django.urls import path

from . import views


app_name = 'media_files'


urlpatterns = [
    path('convert/<int:video_id>/', views.convert_for_broadcast, name='convert_for_broadcast'),
    path('sound/<int:video_id>/repair/', views.repair_sound, name='repair_sound'),
    path('sound/<int:video_id>/intended/', views.sound_intended, name='sound_intended'),
    path('sound/<int:video_id>/not-intended/', views.sound_intended, {'intended': False},
         name='sound_not_intended'),
]
