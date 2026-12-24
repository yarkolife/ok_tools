"""Link from a license to the reel of its broadcast.

The license admin, the action in its list and the notification "planned own
production without a reel" all lead to the same page. Everything here
degrades to an empty value instead of raising: a disabled Reel Studio must
render the page without the link, not break it.
"""

from django.urls import NoReverseMatch
from django.urls import reverse
from django.utils.translation import gettext as _


def is_enabled() -> bool:
    """True if the Reel Studio is enabled and configured in ToolsConfig."""
    try:
        from tools.models import ToolsConfig
        return ToolsConfig.get_config().is_reel_configured()
    except Exception:
        return False


def studio_url(license_obj) -> str:
    """The page of the reel of a license, or '' if there is none."""
    return studio_url_for_number(getattr(license_obj, 'number', None), check=False)


def studio_url_for_number(number, check=True) -> str:
    """The same for a license number, only for licenses that exist."""
    if not number or not is_enabled():
        return ''
    if check:
        from licenses.models import License
        if not License.objects.filter(number=number).exists():
            return ''
    try:
        return reverse('tools:reel_edit', args=[number])
    except NoReverseMatch:
        return ''


def button_label(license_obj) -> str:
    """What the button says: how far the reel of this broadcast is."""
    from tools.models import Reel

    reel = Reel.objects.filter(license=license_obj).first()
    if reel is None:
        from tools.services.reels import attach_existing
        reel = attach_existing(license_obj)
    if reel is None:
        return _('Reel erstellen')
    if reel.render_state == Reel.RENDERING:
        return _('Reel (being made)')
    return _('Reel (finished)') if reel.filename else _('Reel (draft)')
