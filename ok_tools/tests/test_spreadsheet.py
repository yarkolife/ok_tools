"""Texts of users never become formulas in an export."""

from django.contrib import admin
from django.core.management import call_command
from django.urls import reverse
from django.utils import timezone
from import_export.admin import ExportMixin as PlainExportMixin
from inventory.services import InventoryService
from inventory.models import InventoryItem
from inventory.models import Location
from io import BytesIO
from licenses.models import License
from licenses.models import MediathekDay
from licenses.models import MediathekVideo
from ok_tools.admin_base import ExportMixin
from ok_tools.spreadsheet import append_as_text
from ok_tools.spreadsheet import safe_cell
from ok_tools.spreadsheet import safe_dataset
from openpyxl import Workbook
from openpyxl import load_workbook
from tablib import Dataset
import datetime
import pytest


FORMULA = '=HYPERLINK("https://evil.example","x")'


@pytest.mark.parametrize('value', [
    FORMULA, '+cmd|x', '-1+cmd|x', '@SUM(1)', '\t=1', ' =1'])
def test_formulas_get_an_apostrophe(value):
    assert safe_cell(value) == f"'{value}"


@pytest.mark.parametrize('value', [
    '+49 3461 (0) 12-34', '-5', 'Title = 1', '', None, 5, -5])
def test_other_values_stay(value):
    assert safe_cell(value) is value


def test_dataset_keeps_headers_and_types():
    data = safe_dataset(Dataset([1, None, FORMULA], headers=['a', 'b', 'c'], title='t'))
    assert data.headers == ['a', 'b', 'c'] and data.title == 't'
    assert data[0] == (1, None, f"'{FORMULA}")
    assert len(safe_dataset(Dataset())) == 0


def test_every_export_of_the_admin_is_safe():
    exports = [model_admin for model_admin in admin.site._registry.values()
               if isinstance(model_admin, PlainExportMixin)]
    assert exports
    assert [type(e).__name__ for e in exports if not isinstance(e, ExportMixin)] == []


@pytest.mark.django_db
def test_export_of_profiles(admin_client, user):
    user.profile.first_name = FORMULA
    user.profile.phone_number = '+49346112345'
    user.profile.save()
    url = reverse('admin:registration_profile_export')
    form = admin_client.get(url).context['form']
    formats = {label: key for key, label in form.fields['format'].choices}
    fields = {name: 'on' for name in form.fields if name.startswith('profileresource')}
    text = admin_client.post(url, {'format': formats['csv'], 'resource': '0', **fields}).content.decode()
    assert "'=HYPERLINK" in text and ',"=HYPERLINK' not in text and ',+49346112345' in text
    book = admin_client.post(url, {'format': formats['xlsx'], 'resource': '0', **fields}).content
    cells = [cell for row in load_workbook(BytesIO(book)).active.rows for cell in row]
    assert any(cell.value == f"'{FORMULA}" for cell in cells)
    assert not any(cell.data_type == 'f' or cell.value == 'None' for cell in cells)


@pytest.mark.django_db
def test_export_of_the_inventory():
    InventoryItem.objects.create(
        inventory_number='OK-1', description=FORMULA, location=Location.objects.create(name='A'))
    book = load_workbook(BytesIO(InventoryService.export_inventory_items().xlsx))
    assert not any(cell.data_type == 'f' for row in book.active.rows for cell in row)


def test_rows_with_errors_keep_the_text():
    """The staff correct this file and upload it again."""
    book, output = Workbook(), BytesIO()
    append_as_text(book.active, [1, FORMULA])
    book.save(output)
    cell = load_workbook(output).active['B1']
    assert (cell.value, cell.data_type) == (FORMULA, 's')


@pytest.mark.django_db
def test_numbers_of_the_media_library(admin_client, license):
    License.objects.filter(pk=license.pk).update(title=FORMULA)
    today = timezone.localdate()
    video = MediathekVideo.objects.create(
        license=license, uuid='9a4d2b1e-0f3c-4c55-8f6e-1b2c3d4e5f60', duration=600, collected_through=today)
    MediathekDay.objects.create(
        video=video, date=today - datetime.timedelta(days=2), viewers=5, watch_seconds=60)
    page = admin_client.get(reverse('admin:licenses_mediathekvideo_changelist'), {
        'von': today - datetime.timedelta(days=9), 'bis': today, 'export': 'csv'})
    assert "'=HYPERLINK" in page.content.decode()


@pytest.mark.django_db
def test_report_of_the_media_library(contribution, tmp_path):
    License.objects.filter(pk=contribution.license_id).update(title=FORMULA)
    output = tmp_path / 'report.csv'
    call_command('export_mediathek_report', date_from='2022-08-01', date_to='2022-08-31', output=str(output))
    assert "'=HYPERLINK" in output.read_text(encoding='utf-8')
