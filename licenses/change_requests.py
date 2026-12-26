"""Change requests for confirmed licenses.

The general rules are in ``registration/change_requests.py``. A license is a
signed document: every request is signed anew, and the signature that was
valid until then stays with the accepted request.
"""

from .models import License
from django.apps import apps
from django.db.models import Q
from django.db.models.signals import post_save
from django.dispatch import receiver
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.utils.formats import date_format
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from registration import change_requests
import base64
import io


SIGNATURE_FIELDS = (
    'signature', 'signature_svg', 'signature_points', 'signature_metadata',
    'signature_method', 'signature_signed_at')
# A live broadcast has none of these, see ``License.save``.
NOT_LIVE = {
    'repetitions_allowed', 'media_authority_exchange_allowed',
    'media_authority_exchange_allowed_other_states', 'store_in_ok_media_library'}


class LicenseHandler(change_requests.Handler):
    """What the owner of a confirmed license may ask for."""

    model = License
    label = gettext_lazy('License')
    needs_signature = True
    # Not here: number, duration (comes from the video), live and screen board
    # (duration and plan depend on them), marks of the staff.
    fields = (
        'title', 'subtitle', 'description', 'further_persons', 'category', 'tags',
        'suggested_date', 'repetitions_allowed', 'media_authority_exchange_allowed',
        'media_authority_exchange_allowed_other_states', 'store_in_ok_media_library',
        'youth_protection_necessary', 'youth_protection_category')

    def title(self, license) -> str:
        """Number and title."""
        return f'{license.number} – {license}'

    def locked(self, license) -> bool:
        """Until the confirmation the owner edits the license directly."""
        return license.confirmed

    def owner(self, license):
        """Profile that may ask."""
        return license.profile

    def user_url(self, license) -> str:
        """Page of the user."""
        return reverse('licenses:details', args=[license.pk])

    def current(self, license) -> dict:
        """Values in use now; without those a live broadcast can not have."""
        values = super().current(license)
        return {name: value for name, value in values.items()
                if not (license.is_live and name in NOT_LIVE)}

    def search(self, term: str) -> list:
        """Licenses with this number or title."""
        found = Q(title__icontains=term)
        if term.isdecimal() and len(term) < 10:
            found |= Q(number=int(term))
        return License.objects.filter(found).values_list('pk', flat=True)

    def signature(self, license) -> dict | None:
        """The digital signature in use; None if the paper was signed."""
        if not license.has_any_signature():
            return None
        return {name: change_requests.to_json(getattr(license, name)) for name in SIGNATURE_FIELDS}

    def apply(self, license, change) -> None:
        """Write the wanted values and the new signature, nothing else."""
        for name, value in change.new_values.items():
            field = self.field(name)
            setattr(license, field.attname, change_requests.from_json(field, value))
        license.clean_fields(exclude=[
            f.name for f in license._meta.fields if f.name not in change.new_values])
        for name in SIGNATURE_FIELDS:
            setattr(license, name, change.signature.get(name) or None)
        license.signature_signed_at = parse_datetime(change.signature['signature_signed_at'])
        license.save_accepted_change([*change.new_values, *SIGNATURE_FIELDS])

    def notes(self, license, change) -> list[str]:
        """What the staff should know: broadcasts and places OK-Tools does not change."""
        notes = []
        now = timezone.now()
        days = set()
        if apps.is_installed('contributions'):
            dates = [timezone.localtime(moment) for moment in license.contribution_set.order_by(
                'broadcast_date').values_list('broadcast_date', flat=True)]
            sent = [moment for moment in dates if moment <= now]
            if sent:
                notes.append(_('Already broadcast on %(date)s') % {'date': date_format(sent[-1], 'd.m.Y')})
            days = {moment.date() for moment in dates if moment > now}
        if apps.is_installed('planung'):
            from planung.models import TagesPlan
            from planung.selectors import plan_items
            for plan in TagesPlan.objects.filter(datum__gte=timezone.localdate()):
                if any(isinstance(item, dict) and str(item.get('number')) == str(license.number)
                       for item in plan_items(plan)):
                    days.add(plan.datum)
        if days:
            notes.append(_('Planned for %(date)s') % {
                'date': ', '.join(date_format(day, 'd.m.Y') for day in sorted(days))})

        if set(change.new_values) <= {'suggested_date', 'repetitions_allowed'}:
            return notes
        if license.mediathek_url or hasattr(license, 'mediathek_video'):
            notes.append(_('Published in the media library: please change it there by hand.'))
        if apps.is_installed('austausch') and apps.get_model('austausch.ExportedLicense').objects.filter(
                license_number=license.number).exists():
            notes.append(_('Handed over to the exchange: please change it there by hand.'))
        if apps.is_installed('tools') and license.reel_posts.filter(
                Q(status='published') | Q(facebook_status='published')).exists():
            notes.append(_('Published on Instagram or Facebook: please change it there by hand.'))
        return notes


def signature_image(signature: dict | None) -> str:
    """Address of a picture of a stored signature; empty if there is none."""
    if not signature:
        return ''
    if signature.get('signature_svg'):
        return 'data:image/svg+xml;base64,' + base64.b64encode(
            signature['signature_svg'].encode()).decode()
    if signature.get('signature_points'):
        from .generate_file import _signature_points_to_image
        image = _signature_points_to_image(signature['signature_points'])
        if image:
            data = io.BytesIO()
            image.save(data, 'PNG')
            return 'data:image/png;base64,' + base64.b64encode(data.getvalue()).decode()
    old = signature.get('signature') or ''
    return old if old.startswith('data:image/') else ''


change_requests.HANDLERS['licenses.license'] = LicenseHandler()


@receiver(post_save, sender=License, dispatch_uid='licenses.close_change_request')
def close_change_request(sender, instance, created, raw=False, **kwargs):
    """A license that is not confirmed is edited directly again."""
    if not created and not raw and not instance.confirmed:
        change_requests.close_unneeded(instance)
