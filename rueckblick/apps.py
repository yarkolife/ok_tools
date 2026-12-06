"""Django app configuration for the year in review (Jahresrückblick)."""

from django.apps import AppConfig
from django.utils.translation import gettext_lazy as _


class RueckblickConfig(AppConfig):
    """Each user's year as cards to download and share."""

    default_auto_field = 'django.db.models.BigAutoField'
    name = 'rueckblick'
    verbose_name = _('Year in review')
