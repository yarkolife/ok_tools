"""What the sound tool accepts, and tokens that must not show up in errors."""

from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from pathlib import Path
from tools.models import AudioNormalizeJob
from tools.models import ToolsConfig
from tools.services import facebook
from tools.services import instagram
from tools.services.audio_normalizer import AudioNormalizerService
from unittest.mock import patch
import pytest
import requests
import traceback


pytestmark = pytest.mark.django_db


@pytest.fixture
def upload(admin_client, settings, tmp_path):
    settings.TOOLS_ENABLED = True
    settings.MEDIA_ROOT = str(tmp_path)

    def send(name, content):
        return admin_client.post(reverse('tools:api_audio_create'), {'file': SimpleUploadedFile(name, content)})
    return send


@pytest.mark.parametrize('name, content', [
    ('seite.html', b'<html></html>'),
    ('bild.svg', b'<svg xmlns="http://www.w3.org/2000/svg"/>'),
    ('ohne', b'ID3'),
    ('film.mp4', b'\xef\xbb\xbf \n<!doctype html><script>alert(1)</script>'),
])
def test__tools__sound_upload_refuses_other_files(upload, name, content):
    response = upload(name, content)
    assert response.status_code == 400
    assert response.json()['error']
    assert not AudioNormalizeJob.objects.exists()


@pytest.mark.parametrize('name, content', [
    ('Film.MP4', b'\0\0\0\x18ftypmp42'), ('ton.mp3', b'ID3\x04'), ('ton.wav', b'RIFF'), ('band.mxf', b'\x06\x0e')])
def test__tools__sound_upload_takes_video_and_audio(upload, name, content):
    assert upload(name, content).status_code == 201
    job = AudioNormalizeJob.objects.get()
    assert job.input_file.read() == content


def test__tools__output_name_cannot_leave_the_folder():
    job = AudioNormalizeJob(output_filename='../../ok_tools/settings.py')
    assert AudioNormalizerService(job)._build_output_filename(Path('a.mp4')) == 'settings.py'
    job.output_filename = '..\\..\\b.mp4'
    assert AudioNormalizerService(job)._build_output_filename(Path('a.mp4')) == 'b.mp4'


@pytest.mark.parametrize('call, error', [
    (lambda config: instagram.account_info(config), instagram.InstagramError),
    (lambda config: facebook.page_info(config), facebook.FacebookError),
])
def test__tools__token_is_not_in_the_error(call, error):
    config = ToolsConfig(
        instagram_access_token='GEHEIM123', instagram_account_id='1', facebook_page_id='2',
        instagram_api_host='graph.facebook.com')
    broken = requests.ConnectionError(
        "HTTPSConnectionPool(host='graph.facebook.com', port=443): Max retries exceeded with "
        "url: /v27.0/2?fields=access_token&access_token=GEHEIM123 (Caused by ...)")
    with patch('requests.get', side_effect=broken), pytest.raises(error) as caught:
        call(config)
    assert 'GEHEIM123' not in str(caught.value)
    assert 'access_token=***' in str(caught.value)
    # What logger.exception writes.
    assert 'GEHEIM123' not in ''.join(traceback.format_exception(caught.value))
