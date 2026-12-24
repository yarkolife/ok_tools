"""Tests for the Reel Studio integration (OKMQ reel renderer)."""

from datetime import date
from datetime import time
from datetime import timedelta
from django.apps import apps
from django.contrib.auth import get_user_model
from django.core import mail
from django.test import TestCase
from django.test import override_settings
from django.urls import reverse
from licenses.models import default_category
from ok_tools.testing import create_license
from ok_tools.testing import create_user
from pathlib import Path
from tempfile import TemporaryDirectory
from tools.models import ToolsConfig
from tools.services import okmq_reel
from unittest import mock


def _configure_reel(**overrides):
    """Configure ToolsConfig so the reel service counts as enabled."""
    config = ToolsConfig.get_config()
    config.reel_studio_enabled = True
    config.reel_render_url = 'http://reel.example:8011'
    config.reel_render_api_key = 'secret-key'
    for k, v in overrides.items():
        setattr(config, k, v)
    config.save()
    return config


@override_settings(TOOLS_ENABLED=True)
class IsReelConfiguredTest(TestCase):
    """The is_reel_configured() gate requires enabled + url + key."""

    def test_disabled_by_default(self):
        self.assertFalse(ToolsConfig.get_config().is_reel_configured())

    def test_enabled_but_no_url(self):
        config = ToolsConfig.get_config()
        config.reel_studio_enabled = True
        config.reel_render_api_key = 'k'
        config.save()
        self.assertFalse(config.is_reel_configured())

    def test_fully_configured(self):
        self.assertTrue(_configure_reel().is_reel_configured())

    def test_flag_off_disables(self):
        config = _configure_reel(reel_studio_enabled=False)
        self.assertFalse(config.is_reel_configured())


@override_settings(TOOLS_ENABLED=True)
class ReelStudioViewTest(TestCase):
    """Page gating + prefill."""

    def setUp(self):
        self.staff = get_user_model().objects.create_user(
            email='staff@example.com', password='pw', is_staff=True)
        self.client.force_login(self.staff)

    def test_404_when_not_configured(self):
        resp = self.client.get(reverse('tools:reel_studio'))
        self.assertEqual(resp.status_code, 404)

    def test_index_card_hidden_when_disabled(self):
        resp = self.client.get(reverse('tools:index'))
        self.assertNotContains(resp, reverse('tools:reel_studio'))

    def test_index_card_shown_when_configured(self):
        _configure_reel()
        resp = self.client.get(reverse('tools:index'))
        self.assertContains(resp, reverse('tools:reel_studio'))


class OkmqReelClientTest(TestCase):
    """Client builds requests correctly and maps the camelCase hookType."""

    def setUp(self):
        _configure_reel()

    def test_auto_start_seconds(self):
        # middle minus half the reel length (15/2)
        self.assertEqual(okmq_reel.auto_start_seconds(620), 302.5)
        self.assertEqual(okmq_reel.auto_start_seconds(5), 0.0)

    @mock.patch('tools.services.okmq_reel._session')
    def test_start_reel_maps_hooktype_camelcase(self, session):
        session.post.return_value = mock.Mock(
            status_code=200, ok=True,
            json=mock.Mock(return_value={'job_id': 'j1'}))
        job_id = okmq_reel.start_reel(
            video='v.mp4', hook={'zeile1': 'a', 'zeile2': 'b'},
            hook_type='naehe', output_name='o')
        self.assertEqual(job_id, 'j1')
        _, kwargs = session.post.call_args
        self.assertEqual(kwargs['json']['hookType'], 'naehe')
        self.assertEqual(kwargs['headers']['X-API-Key'], 'secret-key')

    @mock.patch('tools.services.okmq_reel._session')
    def test_unreachable_raises(self, session):
        import requests
        session.get.side_effect = requests.RequestException('boom')
        with self.assertRaises(okmq_reel.OkmqError):
            okmq_reel.list_cta('frage')


@override_settings(TOOLS_ENABLED=True, MEDIA_FILES_ENABLED=True)
class ReelRenderRecordTest(TestCase):
    """Rendered reels are registered as non-version preview clips."""

    def test_record_rendered_reel_marks_video_as_preview(self):
        from media_files.models import StorageLocation
        from media_files.models import VideoFile
        from tools.tasks import _record_rendered_reel_video

        with TemporaryDirectory() as tmpdir:
            storage = StorageLocation.objects.create(
                name='Reel Output',
                storage_type='PLAYOUT',
                path=tmpdir,
                is_active=True)
            Path(tmpdir, '18480_Reel_260627.mp4').write_bytes(b'reel')
            _configure_reel(reel_output_storage=storage)

            _record_rendered_reel_video('18480_Reel_260627.mp4')

            video = VideoFile.objects.get(number=18480)
            self.assertTrue(video.is_preview)
            self.assertEqual(video.filename, '18480_Reel_260627.mp4')


@override_settings(
    TOOLS_ENABLED=True,
    MEDIA_FILES_ENABLED=True,
    PLANUNG_ENABLED=True,
    SITE_BASE_URL='https://portal.example',
    LANGUAGE_CODE='de',
)
class DailyReelReminderTest(TestCase):
    """Daily reel reminder email uses planning metadata and schedule order."""

    def setUp(self):
        if not apps.is_installed('media_files'):
            self.skipTest('media_files app is not installed')
        if not apps.is_installed('planung'):
            self.skipTest('planung app is not installed')

        from media_files.models import StorageLocation

        self.storage = StorageLocation.objects.create(
            name='Reel Output',
            storage_type='PLAYOUT',
            path='/tmp',
            is_active=True,
        )
        _configure_reel(
            reel_output_storage=self.storage,
            reel_reminder_enabled=True,
            reel_reminder_recipient_email='social@example.com',
            reel_reminder_time=time(9, 15),
        )

    def test_missing_mediathek_retry_window_is_one_hour(self):
        from tools.tasks import REEL_REMINDER_MISSING_URL_RETRIES
        from tools.tasks import _reel_reminder_missing_url_countdown

        delays = [
            _reel_reminder_missing_url_countdown(retry_number)
            for retry_number in range(REEL_REMINDER_MISSING_URL_RETRIES)
        ]

        self.assertEqual(delays, [300, 600, 900, 900, 900])
        self.assertEqual(sum(delays), 3600)

    def _license(self, email, title, tags=None, mediathek_url='',
                 description='Description'):
        producer = create_user(
            {
                'email': email,
                'first_name': 'Ada',
                'last_name': 'Lovelace',
                'gender': 'f',
                'phone_number': '',
                'mobile_number': '',
                'birthday': '01.01.1980',
                'street': 'Main',
                'house_number': '1',
                'zipcode': '12345',
                'city': 'Merseburg',
            },
            verified=True,
        )
        license_obj = create_license(
            producer.profile,
            {
                'category': default_category(),
                'title': title,
                'subtitle': '',
                'description': description,
                'further_persons': '',
                'duration': timedelta(minutes=20),
                'suggested_date': None,
                'repetitions_allowed': True,
                'media_authority_exchange_allowed': True,
                'youth_protection_necessary': False,
                'store_in_ok_media_library': True,
            },
        )
        license_obj.tags = tags or []
        license_obj.mediathek_url = mediathek_url
        license_obj.save(update_fields=['tags', 'mediathek_url'])
        return license_obj

    def _reel_video(self, license_obj, filename):
        from media_files.models import VideoFile

        return VideoFile.objects.create(
            number=license_obj.number,
            filename=filename,
            storage_location=self.storage,
            file_path=filename,
            license=None,
            is_preview=True,
            is_available=True,
        )

    def test_context_sorts_by_first_planning_time_and_keeps_other_times(self):
        from planung.models import TagesPlan
        from tools.tasks import build_daily_reel_reminder_context

        plan_date = date(2026, 7, 4)
        first = self._license(
            'first@example.com',
            'First Title',
            tags=['Tag A', 'Tag B'],
            mediathek_url='https://lokalmedial.example/w/first',
        )
        second = self._license('second@example.com', 'Second Title')
        self._reel_video(first, f'{first.number}_Reel_260704.mp4')
        self._reel_video(second, f'{second.number}_Reel_260704.mp4')
        TagesPlan.objects.create(
            datum=plan_date,
            json_plan={
                'items': [
                    {'number': second.number, 'start': '09:30:00'},
                    {'number': first.number, 'start': '11:00:00'},
                    {
                        'number': first.number,
                        'start': '08:00:00',
                        'sender_responsible': 'Plan Sender',
                    },
                ],
            },
        )

        context = build_daily_reel_reminder_context(plan_date)

        self.assertEqual([item['number'] for item in context['reels']], [first.number, second.number])
        self.assertEqual(context['reels'][0]['start_time'], '08:00')
        self.assertEqual(context['reels'][0]['other_times'], ['11:00'])
        self.assertEqual(context['reels'][0]['title'], 'First Title')
        self.assertEqual(context['reels'][0]['sender_responsible'], 'Plan Sender')
        self.assertEqual(context['reels'][0]['tags'], ['Tag A', 'Tag B'])
        self.assertEqual(context['reels'][0]['mediathek_url'], 'https://lokalmedial.example/w/first')
        self.assertIn('token=', context['reels'][0]['download_url'])

    def test_context_warns_when_reel_has_no_planning_entry(self):
        from tools.tasks import build_daily_reel_reminder_context

        plan_date = date(2026, 7, 4)
        license_obj = self._license('missing-plan@example.com', 'Missing Plan')
        self._reel_video(license_obj, f'{license_obj.number}_Reel_260704.mp4')

        context = build_daily_reel_reminder_context(plan_date)

        self.assertEqual(context['reels'][0]['start_time'], '')
        self.assertIn('Sendezeit oder Reel prüfen', str(context['reels'][0]['warnings'][0]))

    def test_context_carries_the_licence_description(self):
        from tools.tasks import build_daily_reel_reminder_context

        plan_date = date(2026, 7, 4)
        license_obj = self._license('with-desc@example.com', 'With Description')
        self._reel_video(license_obj, f'{license_obj.number}_Reel_260704.mp4')

        context = build_daily_reel_reminder_context(plan_date)

        self.assertEqual(context['reels'][0]['description'], 'Description')

    def test_email_contains_the_description(self):
        """The post is written from the description, so it has to be in the mail."""
        from planung.models import TagesPlan
        from tools.tasks import send_daily_reel_reminder

        plan_date = date(2026, 7, 4)
        # A missing Mediathek URL makes the task retry instead of sending.
        license_obj = self._license(
            'desc-mail@example.com', 'Desc Mail',
            mediathek_url='https://lokalmedial.example/w/desc')
        self._reel_video(license_obj, f'{license_obj.number}_Reel_260704.mp4')
        TagesPlan.objects.create(
            datum=plan_date,
            json_plan={'items': [{'number': license_obj.number, 'start': '09:00:00'}]},
        )

        send_daily_reel_reminder(plan_date.isoformat())

        body = mail.outbox[0].body
        self.assertIn('Description', body)
        # Before the broadcast responsibility, where the reader looks first.
        self.assertLess(body.index('Description'), body.index('Reel-Download:'))

    def test_text_body_keeps_the_description_unescaped(self):
        """A plain text mail must not carry HTML entities from autoescaping."""
        from planung.models import TagesPlan
        from tools.tasks import send_daily_reel_reminder

        plan_date = date(2026, 7, 4)
        license_obj = self._license(
            'escaping@example.com', 'Escaping',
            mediathek_url='https://lokalmedial.example/w/esc',
            description='Mit "Künstlicher Intelligenz" & viel Fleiß <gemacht>')
        self._reel_video(license_obj, f'{license_obj.number}_Reel_260704.mp4')
        TagesPlan.objects.create(
            datum=plan_date,
            json_plan={'items': [{'number': license_obj.number, 'start': '09:00:00'}]},
        )

        send_daily_reel_reminder(plan_date.isoformat())

        body = mail.outbox[0].body
        self.assertIn('"Künstlicher Intelligenz" & viel Fleiß <gemacht>', body)
        for entity in ('&quot;', '&amp;', '&lt;', '&gt;', '&#x27;'):
            self.assertNotIn(entity, body)

    def test_task_sends_email_with_links_after_tags(self):
        from planung.models import TagesPlan
        from tools.tasks import send_daily_reel_reminder

        plan_date = date(2026, 7, 4)
        license_obj = self._license(
            'email-order@example.com',
            'Email Order',
            tags=['Selbstbestimmung'],
            mediathek_url='https://lokalmedial.example/w/order',
        )
        self._reel_video(license_obj, f'{license_obj.number}_Reel_260704.mp4')
        TagesPlan.objects.create(
            datum=plan_date,
            json_plan={'items': [{'number': license_obj.number, 'start': '09:00:00'}]},
        )

        result = send_daily_reel_reminder(plan_date.isoformat())

        self.assertEqual(result['status'], 'sent')
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ['social@example.com'])
        body = mail.outbox[0].body
        self.assertLess(body.index('Tags:'), body.index('Reel-Download:'))
        # The caption to copy has a Mediathek line of its own; the mail's line is the last.
        self.assertLess(body.index('Reel-Download:'), body.rindex('Mediathek:'))
        self.assertLess(body.index('Beitragstext für Instagram und Facebook'),
                        body.index('Reel-Download:'))

    @mock.patch('tools.tasks._try_refresh_mediathek_url')
    def test_task_refreshes_missing_mediathek_url_before_email(self, refresh_url):
        from planung.models import TagesPlan
        from tools.tasks import send_daily_reel_reminder

        def set_url(license_obj):
            license_obj.mediathek_url = 'https://lokalmedial.example/w/refreshed'
            return license_obj.mediathek_url

        refresh_url.side_effect = set_url
        plan_date = date(2026, 7, 4)
        license_obj = self._license(
            'refresh-missing@example.com',
            'Refresh Missing',
            tags=['Mediathek'],
            mediathek_url='',
        )
        self._reel_video(license_obj, f'{license_obj.number}_Reel_260704.mp4')
        TagesPlan.objects.create(
            datum=plan_date,
            json_plan={'items': [{'number': license_obj.number, 'start': '09:00:00'}]},
        )

        result = send_daily_reel_reminder(plan_date.isoformat())

        self.assertEqual(result['status'], 'sent')
        refresh_url.assert_called_once()
        self.assertIn('https://lokalmedial.example/w/refreshed', mail.outbox[0].body)

    @mock.patch('tools.tasks._try_refresh_mediathek_url')
    def test_task_retries_and_does_not_email_without_mediathek_url(self, refresh_url):
        from planung.models import TagesPlan
        from tools.tasks import send_daily_reel_reminder

        refresh_url.return_value = ''
        plan_date = date(2026, 7, 4)
        license_obj = self._license(
            'missing-url@example.com',
            'Missing URL',
            tags=['Mediathek'],
            mediathek_url='',
        )
        self._reel_video(license_obj, f'{license_obj.number}_Reel_260704.mp4')
        TagesPlan.objects.create(
            datum=plan_date,
            json_plan={'items': [{'number': license_obj.number, 'start': '09:00:00'}]},
        )

        with self.assertRaises(RuntimeError):
            send_daily_reel_reminder(plan_date.isoformat())

        self.assertEqual(len(mail.outbox), 0)

    @mock.patch('tools.tasks._try_refresh_mediathek_url')
    def test_task_eventually_sends_email_without_mediathek_url(self, refresh_url):
        from planung.models import TagesPlan
        from tools.tasks import REEL_REMINDER_MISSING_URL_RETRIES
        from tools.tasks import send_daily_reel_reminder

        refresh_url.return_value = ''
        plan_date = date(2026, 7, 4)
        license_obj = self._license(
            'missing-url-final@example.com',
            'Missing URL Final',
            tags=['Mediathek'],
            mediathek_url='',
        )
        self._reel_video(license_obj, f'{license_obj.number}_Reel_260704.mp4')
        TagesPlan.objects.create(
            datum=plan_date,
            json_plan={'items': [{'number': license_obj.number, 'start': '09:00:00'}]},
        )

        with mock.patch.object(
            send_daily_reel_reminder.request,
            'retries',
            REEL_REMINDER_MISSING_URL_RETRIES,
            create=True,
        ):
            result = send_daily_reel_reminder(plan_date.isoformat())

        self.assertEqual(result['status'], 'sent')
        self.assertEqual(result['missing_mediathek_numbers'], [license_obj.number])
        self.assertEqual(len(mail.outbox), 1)
        body = mail.outbox[0].body
        self.assertIn('Missing URL Final', body)
        self.assertIn('Es ist noch keine Mediathek-URL verfügbar', body)
        self.assertNotIn('Mediathek: http', body)


@override_settings(TOOLS_ENABLED=True)
class LicenseReelActionTest(TestCase):
    """License admin action visibility and prefill redirect."""

    def test_reel_enabled_helper(self):
        from licenses.admin import LicenseAdmin
        self.assertFalse(LicenseAdmin._reel_enabled())
        _configure_reel()
        self.assertTrue(LicenseAdmin._reel_enabled())
