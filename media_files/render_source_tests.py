"""Choice of the source video for rendering.

Case 09.11.2026 (license 18567): a preview (10 s) and later the rendered
_v1 lie next to the original. The render picked the newest file, i.e. the
preview.
"""

from media_files.models import StorageLocation
from media_files.models import VideoFile
import pytest


NUMBER = 18567


@pytest.fixture
def storage(db):
    return StorageLocation.objects.create(
        name='Planung', storage_type='PLAYOUT', path='/tmp/planung/', is_active=True)


def _video(storage, filename, **kwargs):
    defaults = dict(number=NUMBER, storage_location=storage, file_path=filename,
                    is_available=True)
    defaults.update(kwargs)
    return VideoFile.objects.create(filename=filename, **defaults)


def test_render_source__skips_preview(storage):
    original = _video(storage, '18567_Kettel.mp4')
    _video(storage, '18567_Kettel_preview_v1.mp4', is_preview=True)

    assert VideoFile.render_source_for(NUMBER) == original


def test_render_source__skips_rendered_versions(storage):
    original = _video(storage, '18567_Kettel.mp4')
    _video(storage, '18567_Kettel_v1.mp4')
    _video(storage, '18567_Kettel_v2.mp4')
    _video(storage, 'rendered/18567_Kettel_render.mp4')

    assert VideoFile.render_source_for(NUMBER) == original


def test_render_source__manual_primary_first(storage):
    _video(storage, '18567_Kettel.mp4')
    corrected = _video(storage, '18567_Kettel_korrigiert.mp4', is_manual_primary=True)

    assert VideoFile.render_source_for(NUMBER) == corrected


def test_render_source__oldest_original_otherwise(storage):
    first = _video(storage, '18567_Kettel.mp4')
    _video(storage, '18567_Kettel_kopie.mp4')

    assert VideoFile.render_source_for(NUMBER) == first


def test_render_source__no_original(storage):
    preview = _video(storage, '18567_Kettel_preview_v1.mp4', is_preview=True)
    rendered = _video(storage, '18567_Kettel_v1.mp4')

    assert VideoFile.render_source_for(NUMBER) is None
    # a rendered or preview file is not used as fallback either
    assert VideoFile.render_source_for(NUMBER, fallback=rendered) is None
    assert VideoFile.render_source_for(NUMBER, fallback=preview) is None


def test_render_source__unavailable_original_uses_fallback(storage):
    _video(storage, '18567_Kettel.mp4', is_available=False)
    linked = _video(storage, '18567_Kettel_archiv.mp4', number=99999)

    assert VideoFile.render_source_for(NUMBER, fallback=linked) == linked


@pytest.mark.django_db
def test_render_page_shows_the_original_as_source(client, admin_user, license, storage):
    """Opened from the preview, the page names the original it will render."""
    from django.test import override_settings
    from django.urls import reverse

    original = _video(storage, f'{license.number}_Kettel.mp4', number=license.number)
    preview = _video(storage, f'{license.number}_Kettel_preview_v1.mp4',
                     number=license.number, is_preview=True)
    client.force_login(admin_user)
    with override_settings(TOOLS_ENABLED=True, MEDIA_FILES_ENABLED=True):
        response = client.get(reverse('tools:video_render', args=[preview.id]), follow=True)

    assert response.status_code == 200
    assert response.context['source'] == original
    assert original.filename in response.content.decode()
