"""URLs of posts."""

from . import mitteilungen
from . import pwa
from . import reels
from . import views
from django.urls import path


app_name = 'beitraege'

urlpatterns = [
    path('', views.meine, name='meine'),
    path('neu/', views.neu, name='neu'),
    path('<int:pk>/eingereicht/', views.eingereicht, name='eingereicht'),
    path('<int:pk>/pruefen/', views.pruefen, name='pruefen'),
    path('<int:pk>/bearbeiten/', views.bearbeiten, name='bearbeiten'),
    path('<int:pk>/loeschen/', views.loeschen, name='loeschen'),
    path('freigabe/<str:token>/', views.freigabe, name='freigabe'),
    path('freigabe/<str:token>/bearbeiten/', views.freigabe_bearbeiten, name='freigabe_bearbeiten'),
    path('freigabe/<str:token>/zurueckziehen/', views.freigabe_zurueckziehen,
         name='freigabe_zurueckziehen'),
    path('<int:pk>/zurueckziehen/', views.zurueckziehen, name='zurueckziehen'),
    path('reels/', reels.liste, name='reels'),
    path('reels/<int:number>/', reels.reel, name='reel'),
    path('reels/<int:number>/veroeffentlichen/', reels.weiter, name='reel_weiter'),
    path('veroeffentlichen/', views.veroeffentlichen, name='veroeffentlichen'),
    path('veroeffentlichen/reel/<int:pk>/reel.mp4', views.reel_datei, name='reel_datei'),
    path('veroeffentlichen/reel/<int:pk>/bild.jpg', views.reel_bild, name='reel_bild'),
    path('veroeffentlichen/<str:art>/<int:pk>/<str:plattform>/', views.von_hand, name='von_hand'),
    path('foto/<str:token>/<str:variant>.jpg', views.foto, name='foto'),
    path('mitteilungen/', mitteilungen.seite, name='mitteilungen'),
    path('mitteilungen/geraet/', mitteilungen.geraet, name='mitteilungen_geraet'),
    path('mitteilungen/geraet/weg/', mitteilungen.geraet_weg, name='mitteilungen_geraet_weg'),
    path('mitteilungen/probe/', mitteilungen.probe, name='mitteilungen_probe'),
    path('mitteilungen/wahl/', mitteilungen.wahl, name='mitteilungen_wahl'),
    path('manifest.webmanifest', pwa.manifest, name='manifest'),
    path('sw.js', pwa.service_worker, name='sw'),
    path('icon-<int:size>.png', pwa.icon, name='icon'),
    path('offline/', pwa.offline, name='offline'),
    path('teilen/', pwa.teilen, name='teilen'),
]
