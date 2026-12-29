"""Buttons and actions of the license admin check the right and need POST."""

from django.contrib.auth.models import Permission
from django.urls import reverse
from licenses.models import License
from licenses.models import NextcloudVideoFile
from unittest.mock import patch
import pytest


@pytest.fixture
def staff(client, django_user_model):
    """Log in a staff member with exactly these rights on licenses."""
    def login(*codenames):
        user = django_user_model.objects.create_user(
            email=f'team{len(codenames)}@example.com', password='x', is_staff=True)
        user.user_permissions.add(*Permission.objects.filter(
            content_type__app_label='licenses', codename__in=codenames))
        client.force_login(user)
        return client
    return login


@pytest.fixture
def with_url(license):
    License.objects.filter(pk=license.pk).update(mediathek_url='https://media.example/1')
    return license


def _clear(license):
    return reverse('admin:licenses_license_clear_mediathek', args=[license.pk])


@pytest.mark.django_db
def test__licenses__link_on_a_page_changes_nothing(staff, with_url):
    """GET, e.g. from a link in a mail, is refused although the right is there."""
    client = staff('view_license', 'change_license')
    with patch('licenses.tasks.refresh_license_mediathek_url.delay') as refresh:
        assert client.get(_clear(with_url)).status_code == 405
        assert client.get(reverse(
            'admin:licenses_license_refresh_mediathek', args=[with_url.pk])).status_code == 405
    assert not refresh.called
    with_url.refresh_from_db()
    assert with_url.mediathek_url


@pytest.mark.django_db
def test__licenses__viewer_cannot_change_by_url(staff, with_url):
    client = staff('view_license')
    names = {
        'admin:licenses_license_clear_mediathek': [with_url.pk],
        'admin:licenses_license_refresh_mediathek': [with_url.pk],
        'admin:licenses_license_search_video': [with_url.pk],
        'admin:licenses_license_rescan_mediathek': [],
        'admin:licenses_license_import_json': [],
    }
    for name, args in names.items():
        assert client.post(reverse(name, args=args)).status_code == 403, name
    with_url.refresh_from_db()
    assert with_url.mediathek_url


@pytest.mark.django_db
def test__licenses__editor_clears_the_link_with_the_button(staff, with_url):
    client = staff('view_license', 'change_license')
    page = client.get(reverse('admin:licenses_license_change', args=[with_url.pk])).content.decode()
    assert f'form="ok-post-action" formaction="{_clear(with_url)}"' in page
    # Outside the change form: forms in forms do not work.
    form = page.index('<form id="ok-post-action"')
    assert page.rfind('</form>', 0, form) > page.index('id="license_form"')
    assert client.post(_clear(with_url)).status_code == 302
    with_url.refresh_from_db()
    assert not with_url.mediathek_url


@pytest.mark.django_db
def test__licenses__viewer_gets_no_changing_actions(staff):
    from django.contrib import admin
    request = staff('view_license').get(reverse('admin:licenses_license_changelist')).wsgi_request
    actions = set(admin.site._registry[License].get_actions(request))
    assert 'download_pdf_action' in actions
    assert not actions & {
        'confirm', 'unconfirm', 'duplicate_license', 'clear_mediathek_url_action',
        'refresh_mediathek_url_action', 'search_videos_for_licenses'}


@pytest.mark.django_db
def test__licenses__changelist_links_follow_the_rights(staff, license):
    url = reverse('admin:licenses_license_changelist')
    links = [reverse('admin:licenses_license_import_json'), reverse('admin:licenses_license_rescan_mediathek')]
    page = staff('view_license').get(url).content.decode()
    assert not [link for link in links if f'href="{link}"' in page]
    page = staff('view_license', 'change_license', 'add_license').get(url).content.decode()
    assert all(f'href="{link}"' in page for link in links)


@pytest.fixture
def nextcloud_admin():
    """The admin of the Nextcloud files, registered only when Nextcloud is on."""
    from django.contrib import admin
    from django.urls import clear_url_caches
    from licenses.admin import NextcloudVideoFileAdmin
    from ok_tools import urls
    import importlib

    def reload():
        clear_url_caches()
        importlib.reload(urls)

    missing = NextcloudVideoFile not in admin.site._registry
    if missing:
        admin.site.register(NextcloudVideoFile, NextcloudVideoFileAdmin)
        reload()
    yield
    if missing:
        admin.site.unregister(NextcloudVideoFile)
        reload()


@pytest.mark.django_db
def test__licenses__nextcloud_download_needs_post_and_right(staff, license, nextcloud_admin):
    video = NextcloudVideoFile.objects.create(
        license=license, nextcloud_file_id='Videos/1_a.mp4', filename='1_a.mp4')
    url = reverse('admin:licenses_nextcloudvideofile_download', args=[video.pk])
    with patch('licenses.tasks.download_nextcloud_video_file_to_storage.delay') as delay:
        assert staff('view_nextcloudvideofile').post(url).status_code == 403
        assert not delay.called
        client = staff('view_nextcloudvideofile', 'change_license')
        page = client.get(reverse('admin:licenses_nextcloudvideofile_changelist')).content.decode()
        assert f'formaction="{url}"' in page and '<form id="ok-post-action"' in page
        assert client.get(url).status_code == 405
        assert not delay.called
        assert client.post(url).status_code == 302
        assert delay.called


@pytest.mark.django_db
def test__licenses__cover_pages_check_the_right(staff, license):
    url = reverse('admin:licenses_license_cover_candidates', args=[license.pk])
    with patch('licenses.admin.LicenseAdmin._cover_enabled', return_value=True):
        assert staff().get(url).status_code == 403
        assert staff('view_license').post(url, {}).status_code == 403
