"""Updates of OK-Tools from the admin (System -> Update)."""

from django.apps import AppConfig
from django.utils.translation import gettext_lazy as _


class UpdatesConfig(AppConfig):
    """The web side of the update agent: its report and the operator's requests."""

    default_auto_field = 'django.db.models.BigAutoField'
    name = 'updates'
    verbose_name = _('Update')
