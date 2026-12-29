"""Errors are for the log, not for the answer."""

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from unittest.mock import patch
import pytest


pytestmark = pytest.mark.django_db

SECRET = 'connection to server at "db", user "oktools" failed'


@pytest.fixture
def staff_client(client):
    client.force_login(get_user_model().objects.create_user(
        'team@example.com', password='x', is_staff=True))
    return client


def test_dates_of_a_file(staff_client, disaimport):
    with patch('contributions.views.get_unique_dates', side_effect=RuntimeError(SECRET)):
        answers = [
            staff_client.post(reverse('contributions:extract_dates'),
                              {'file': SimpleUploadedFile('a.xlsx', b'x')}),
            staff_client.get(reverse('contributions:extract_dates_saved', args=[disaimport.pk]))]
    for answer in answers:
        assert answer.status_code == 500
        assert answer.json() == {'error': 'The file could not be read.'}


def test_programme(staff_client):
    url = '/contributions/api/program/'
    assert staff_client.get(url).status_code == 200
    assert staff_client.get(url, {'date': 'x'}).status_code == 400
    with patch('contributions.api.ProgramScheduleView._get_program_data', side_effect=RuntimeError(SECRET)):
        answer = staff_client.get(url)
    assert answer.status_code == 500 and SECRET not in answer.content.decode()
