from django.apps import AppConfig
from django.utils.translation import gettext_lazy as _


class LicensesConfig(AppConfig):
    """Configure licenses app."""

    default_auto_field = 'django.db.models.BigAutoField'
    name = 'licenses'
    verbose_name = _('Licenses')

    def ready(self) -> None:
        """Connect signal handlers."""
        from . import change_requests  # noqa: F401
        from . import signals  # noqa: F401
