"""URLs for media files app."""

from django.urls import path

from . import views


app_name = 'media_files'


urlpatterns = [
    path('convert/<int:video_id>/', views.convert_for_broadcast, name='convert_for_broadcast'),

]
