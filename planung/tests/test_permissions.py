"""Who may read, change and send the broadcast plans."""

from datetime import date
from django.contrib.auth.models import Permission
from django.urls import reverse
from planung.models import TagesPlan
from unittest.mock import patch
import json
import pytest


DAY = date(2026, 12, 21)


@pytest.fixture
def staff(client, django_user_model):
    """Log in a staff member with exactly these rights."""
    def login(*codenames):
        user = django_user_model.objects.create_user(
            email=f'planer{len(codenames)}@example.com', password='x', is_staff=True)
        user.user_permissions.add(*Permission.objects.filter(codename__in=codenames))
        client.force_login(user)
        return client
    return login


@pytest.fixture
def plan(db):
    return TagesPlan.objects.create(datum=DAY, json_plan={'items': [], 'draft': True})


DETAIL = f'/api/day-plan/{DAY}/'
WRITES = [
    '/api/day-plan/', '/api/planning/templates/apply/', '/api/planning/copy/', '/api/planning/period/send-day/',
    '/api/planning/playout/metadata/', '/api/planning/playout/schedule/', '/api/planning/anchor/render/']


@pytest.mark.django_db
@pytest.mark.parametrize('rights', [(), ('view_tagesplan',), ('view_calendarweeksproxy',)])
def test__planung__without_the_right_nothing_is_changed_or_sent(staff, plan, rights):
    client = staff(*rights)
    with patch('planung.views.save_day_plan_service') as save, \
            patch('planung.views.send_playout_import') as metadata, \
            patch('planung.views.send_playout_schedule_service') as schedule, \
            patch('planung.views.anchor_render_chain') as anchor:
        for url in WRITES:
            response = client.post(url, data=json.dumps({'date': str(DAY)}), content_type='application/json')
            assert response.status_code == 403, url
            assert response.json()['errors'][0]['message']  # shown by the calendar
    assert not (save.called or metadata.called or schedule.called or anchor.delay.called)

    response = client.delete(DETAIL)
    assert response.status_code == 403
    assert TagesPlan.objects.filter(pk=plan.pk).exists()


@pytest.mark.django_db
def test__planung__reading_needs_a_right(staff, plan):
    client = staff()
    assert client.get(DETAIL).status_code == 403
    assert client.get(reverse('admin:calendar_weeks_view')).status_code == 403


@pytest.mark.django_db
@pytest.mark.parametrize('right', ['view_tagesplan', 'view_calendarweeksproxy'])
def test__planung__viewer_sees_the_calendar_without_buttons(staff, plan, right):
    client = staff(right)
    assert client.get(DETAIL).status_code == 200
    for _ in range(2):  # the second page comes from the cache
        page = client.get(reverse('admin:calendar_weeks_view'))
        assert page.status_code == 200
        assert '#savePlanBtn, #planPlanBtn' in page.content.decode()


@pytest.mark.django_db
@pytest.mark.parametrize('right', ['change_tagesplan', 'change_calendarweeksproxy'])
def test__planung__planner_can_change(staff, plan, right):
    client = staff(right)
    page = client.get(reverse('admin:calendar_weeks_view'))
    assert '#savePlanBtn, #planPlanBtn' not in page.content.decode()
    assert client.delete(DETAIL).status_code == 204


@pytest.mark.django_db
def test__planung__unexpected_error_stays_in_the_log(staff, plan):
    client = staff('change_tagesplan')
    with patch('planung.views.send_playout_import', side_effect=RuntimeError('http://secret.example')):
        response = client.post('/api/planning/playout/metadata/', data=json.dumps({'date': str(DAY)}),
                               content_type='application/json')
    assert response.status_code == 500
    assert 'secret' not in response.content.decode()


@pytest.mark.django_db
def test__planung__mail_page_links_the_calendar_only_for_planners(staff):
    calendar = f'href="{reverse("admin:calendar_weeks_view")}"'
    page = staff('view_contribution').get(reverse('admin:planung_program_mail'))
    assert page.status_code == 200
    assert f'&rsaquo; <a {calendar}' not in page.content.decode()
