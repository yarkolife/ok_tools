"""Users reach only their own licenses and only what they may change."""

from datetime import timedelta
from django.contrib.auth.models import Permission
from django.urls import reverse
from licenses.forms import CreateLicenseForm
from licenses.models import License
from ok_tools.testing import create_user
import pytest


pytestmark = pytest.mark.django_db


STAFF_FIELDS = {
    'internal_note': 'Notiz', 'external_production': True, 'legacy_number': 4711,
    'mediathek_url': 'https://media.example.org/w/abc', 'infoblock': True,
}


@pytest.fixture
def stranger(user_dict):
    """Another verified user."""
    return create_user({**user_dict, 'email': 'stranger@example.com'}, verified=True)


def _form_data(**more):
    return {
        'title': 'Neu', 'description': 'Text', 'duration': '00:05:00', 'category': more.pop('category'),
        'repetitions_allowed': '1', 'store_in_ok_media_library': '1',
        'media_authority_exchange_allowed': '1', 'youth_protection_necessary': '0',
        'media_authority_exchange_allowed_other_states': '1',
        'youth_protection_category': 'none', **more,
    }


def test__licenses__views__foreign_license(client, license, stranger):
    """A license of somebody else is not found, whatever is tried."""
    client.force_login(stranger)
    data = _form_data(category=license.category_id)
    assert client.get(reverse('licenses:details', args=[license.pk])).status_code == 404
    assert client.get(reverse('licenses:update', args=[license.pk])).status_code == 404
    assert client.post(reverse('licenses:update', args=[license.pk]), data).status_code == 404
    assert client.post(reverse('licenses:delete', args=[license.pk])).status_code == 404
    assert License.objects.get(pk=license.pk).title == license.title


def test__licenses__views__details_for_staff(client, license, stranger):
    """Staff open the details page only with the right to see licenses."""
    url = reverse('licenses:details', args=[license.pk])
    stranger.is_staff = True
    stranger.save()
    client.force_login(stranger)
    assert client.get(url).status_code == 404
    stranger.user_permissions.add(Permission.objects.get(
        codename='view_license', content_type__app_label='licenses'))
    page = client.get(url)
    assert page.status_code == 200
    assert 'id_edit_LR' not in page.content.decode()
    assert client.post(reverse('licenses:delete', args=[license.pk])).status_code == 404


def test__licenses__views__delete_own(client, user, license):
    """The own license can be deleted until it is confirmed, never with GET."""
    client.force_login(user)
    url = reverse('licenses:delete', args=[license.pk])
    assert client.get(url).status_code == 405
    License.objects.filter(pk=license.pk).update(confirmed=True)
    client.post(url)
    assert License.objects.filter(pk=license.pk).exists()
    License.objects.filter(pk=license.pk).update(confirmed=False)
    client.post(url)
    assert not License.objects.filter(pk=license.pk).exists()


def test__licenses__views__update_keeps_fields_of_the_staff(client, user, license):
    """Editing neither empties nor sets what only the staff may change."""
    License.objects.filter(pk=license.pk).update(**STAFF_FIELDS)
    client.force_login(user)
    client.post(reverse('licenses:update', args=[license.pk]), _form_data(
        category=license.category_id, internal_note='gefälscht', legacy_number='1',
        mediathek_url='https://evil.example.org/', confirmed='on'))
    license.refresh_from_db()
    assert license.title == 'Neu'
    assert license.duration == timedelta(minutes=5)
    assert not license.confirmed
    for name, value in STAFF_FIELDS.items():
        assert getattr(license, name) == value, name


def test__licenses__forms__no_fields_of_the_staff():
    """A new field of the model that is not for users must be excluded too."""
    names = set(CreateLicenseForm().fields)
    assert not names & {*STAFF_FIELDS, 'profile', 'number', 'created_at', 'confirmed',
                        'confirmed_at', 'confirmed_by', 'mediathek_url_updated_at'}


def test__licenses__api__metadata_of_a_foreign_license(client, user, license, stranger):
    """With a session only the owner and the staff read the metadata."""
    url = reverse('licenses:api-metadata', args=[license.number])
    client.force_login(stranger)
    assert client.get(url).status_code == 404
    client.force_login(user)
    assert client.get(url).status_code == 200
    stranger.is_staff = True
    stranger.save()
    client.force_login(stranger)
    assert client.get(url).status_code == 200
