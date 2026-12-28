"""Notifications on the phone: devices, choices, quiet hours, delivery, mails."""

from beitraege import notify
from beitraege import workflow
from beitraege.models import Beitrag
from beitraege.models import Thema
from datetime import datetime
from datetime import timedelta
from django.contrib.auth.models import Permission
from django.core import mail
from django.core.cache import cache
from django.urls import reverse
from django.utils import timezone
from freezegun import freeze_time
from notifications import push
from notifications import tasks
from notifications import webpush
from notifications.models import NotificationConfig
from notifications.models import PushDevice
from notifications.models import PushMessage
from notifications.models import PushPreference
from registration.models import OKUser
import json
import pytest


NOON = '2027-01-12 11:00:00'  # 12:00 in Germany
NIGHT = '2027-01-12 21:30:00'  # 22:30
MORNING = '2027-01-13 07:01:00'  # 08:01

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def on(settings, monkeypatch):
    settings.SITE_BASE_URL = 'https://tools.example.org'
    cache.clear()
    NotificationConfig.get_config()
    NotificationConfig.objects.update(push_enabled=True)
    # A task that starts at once would hide the states in between.
    monkeypatch.setattr(tasks.deliver_push, 'apply_async', lambda *args, **kwargs: None)


@pytest.fixture
def out(monkeypatch):
    """What goes to the phones; ``out.answers`` holds other outcomes by endpoint."""
    class Out(list):
        answers = {}

    sent = Out()
    sent.answers = {}

    def send(**kwargs):
        sent.append(kwargs)
        outcome, wait = sent.answers.get(kwargs['endpoint'], (webpush.SENT, None))
        return webpush.Result(outcome, 0, '', wait)

    monkeypatch.setattr(webpush, 'send', send)
    return sent


@pytest.fixture
def author():
    return person('autor@example.org', 'add_beitrag')


@pytest.fixture
def approver():
    return person('pruefer@example.org')


@pytest.fixture
def post(author, approver):
    thema = Thema.objects.create(name='Aktuelles (Demo)')
    thema.freigeber.add(approver)
    return Beitrag.objects.create(titel='Sommerfest (Demo)', text='Text', thema=thema, created_by=author)


def person(email, *rights):
    user = OKUser.objects.create_user(email, password='pw')
    user.user_permissions.set(Permission.objects.filter(codename__in=rights))
    return OKUser.objects.get(pk=user.pk)


def phone(user, name='a'):
    endpoint = f'https://web.push.apple.com/{user.pk}-{name}'
    return PushDevice.objects.create(user=user, endpoint=endpoint, p256dh='p', auth='a', name='iPhone',
                                     endpoint_hash=push.endpoint_hash(endpoint))


def no_mails(user):
    PushPreference.objects.create(user=user, mails=False)


def subscription(name='x', **more):
    _private, public = webpush.generate_keys()
    return {'endpoint': f'https://web.push.apple.com/{name}',
            'keys': {'p256dh': public, 'auth': 'BTBZMqHH6r4Tts7J_aSIgg'}, **more}


def ask(client, name, data):
    return client.post(reverse(f'beitraege:{name}'), json.dumps(data), content_type='application/json',
                       HTTP_USER_AGENT='Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X)')


# ---------------------------------------------------------------- who is told

@freeze_time(NOON)
def test_approver_is_told_without_names(post, approver, author, out):
    phone(approver)
    phone(author)
    workflow.submit(post)
    assert push.deliver_due() == {'sent': 1}
    payload = out[0]['payload']
    assert payload['title'] == 'Post waiting for approval' and payload['body'] == 'Sommerfest (Demo)'
    assert payload['url'] == f'/beitraege/{post.pk}/pruefen/'
    assert 'autor' not in json.dumps(payload).lower()
    assert out[0]['subject'] == 'https://tools.example.org' and out[0]['ttl'] == 24 * 3600


@freeze_time(NOON)
@pytest.mark.parametrize('what, title', [
    ('rejected', 'Your post was sent back'), ('changed', 'Your post was changed'),
    ('withdrawn', 'Your post was withdrawn'), ('failed', 'Post could not be published')])
def test_author_hears_about_the_own_post(post, author, approver, out, what, title):
    phone(author)
    if what == 'rejected':
        workflow.submit(post)
        workflow.reject(post, approver, 'Max Mustermann ist nicht einverstanden')
    elif what == 'changed':
        notify.tell_author_changed(post, approver)
    elif what == 'withdrawn':
        notify.tell_author_withdrawn(post, approver, ['Website'])
    else:
        Beitrag.objects.filter(pk=post.pk).update(status=Beitrag.STATUS_FAILED)
        notify.tell_failed(post)
    push.deliver_due()
    assert [m['payload']['title'] for m in out] == [title]
    assert 'Mustermann' not in str(out[0]['payload'])


@freeze_time(NOON)
def test_failure_also_reaches_whoever_approved(post, author, approver, out):
    phone(author)
    phone(approver)
    Beitrag.objects.filter(pk=post.pk).update(status=Beitrag.STATUS_FAILED, approved_by=approver)
    post.refresh_from_db()
    notify.tell_failed(post)
    push.deliver_due()
    assert len(out) == 2


@freeze_time(NOON)
def test_nobody_hears_about_what_they_did(post, author, out):
    post.thema.freigeber.set([author])
    phone(author)
    workflow.submit(post)
    workflow.reject(post, author)
    assert not PushMessage.objects.exists()


@freeze_time(NOON)
def test_choice_rights_and_switch_decide(post, approver, out):
    phone(approver)
    choice = PushPreference.objects.create(user=approver, kinds={'beitraege.approval': False})
    workflow.submit(post)
    assert not PushMessage.objects.exists()
    choice.delete()
    NotificationConfig.objects.update(push_enabled=False)
    workflow.submit(post)
    assert not PushMessage.objects.exists()
    NotificationConfig.objects.update(push_enabled=True)
    workflow.submit(post)
    post.thema.freigeber.clear()  # lost the right before it is sent
    push.deliver_due()
    assert not out and PushMessage.objects.get().state == PushMessage.DROPPED


@freeze_time(NOON)
def test_the_same_event_is_told_once(post, approver, out):
    phone(approver)
    post.status = Beitrag.STATUS_SUBMITTED
    post.save()
    notify.tell_approvers(post)
    notify.tell_approvers(post)
    push.deliver_due()
    push.deliver_due()
    assert len(out) == 1


@freeze_time(NOON)
def test_what_is_done_meanwhile_is_not_sent(post, approver, out):
    phone(approver)
    workflow.submit(post)
    Beitrag.objects.filter(pk=post.pk).update(status=Beitrag.STATUS_APPROVED)
    push.deliver_due()
    assert not out
    workflow.submit(post)
    post.delete()
    push.deliver_due()
    assert not out


# ---------------------------------------------------------------- quiet hours

def at(text):
    return timezone.make_aware(datetime.fromisoformat(text))


@pytest.mark.parametrize('moment, end', [
    ('2027-01-12 19:59', None), ('2027-01-12 20:00', '2027-01-13 08:00'),
    ('2027-01-13 00:30', '2027-01-13 08:00'), ('2027-01-13 07:59', '2027-01-13 08:00'),
    ('2027-01-13 08:00', None),
    ('2027-03-27 23:00', '2027-03-28 08:00'), ('2027-10-30 23:00', '2027-10-31 08:00')])
def test_quiet_hours_over_midnight_and_clock_changes(moment, end):
    assert push.quiet_until(at(moment)) == (at(end) if end else None)


def test_quiet_hours_within_a_day_and_off():
    NotificationConfig.objects.update(push_quiet_from='12:00', push_quiet_to='14:00')
    assert push.quiet_until(at('2027-01-12 13:00')) == at('2027-01-12 14:00')
    assert push.quiet_until(at('2027-01-12 20:00')) is None
    NotificationConfig.objects.update(push_quiet=False)
    assert push.quiet_until(at('2027-01-12 13:00')) is None and push.quiet_text() == ''


def three_posts(post, count=3):
    posts = [post] + [Beitrag.objects.create(titel=f'Beitrag {n} (Demo)', text='T', thema=post.thema,
                                             created_by=post.created_by) for n in range(2, count + 1)]
    for one in posts:
        workflow.submit(one)
    return posts


def test_the_night_arrives_as_one_notification(post, approver, out):
    phone(approver)
    with freeze_time(NIGHT):
        posts = three_posts(post)
        assert push.deliver_due() == {'sent': 0} and not out
    Beitrag.objects.filter(pk=posts[0].pk).update(status=Beitrag.STATUS_APPROVED)
    with freeze_time(MORNING):
        push.deliver_due()
        push.deliver_due()
        assert [m['payload']['title'] for m in out] == ['2 notifications']
        assert out[0]['payload']['body'] == 'Beitrag 2 (Demo), Beitrag 3 (Demo)'
        assert out[0]['payload']['url'] == '/beitraege/mitteilungen/'
        assert [m.body for m in push.recent(approver)] == ['Beitrag 3 (Demo)', 'Beitrag 2 (Demo)']


def test_a_single_one_arrives_as_itself(post, approver, out):
    phone(approver)
    with freeze_time(NIGHT):
        workflow.submit(post)
    with freeze_time(MORNING):
        push.deliver_due()
    assert [m['payload']['body'] for m in out] == ['Sommerfest (Demo)']


def test_a_repeat_does_not_run_into_the_night(post, approver, out):
    device = phone(approver)
    out.answers[device.endpoint] = (webpush.RETRY, 3600)
    with freeze_time('2027-01-12 18:30:00'):  # 19:30
        workflow.submit(post)
        push.deliver_due()
    out.answers.clear()
    with freeze_time('2027-01-12 19:31:00'):  # 20:31
        push.deliver_due()
        assert len(out) == 1
    with freeze_time(MORNING):
        push.deliver_due()
        assert len(out) == 2


# ---------------------------------------------------------------- delivery

def test_only_the_phone_that_failed_gets_a_repeat(post, approver, out):
    good, bad = phone(approver, 'gut'), phone(approver, 'schlecht')
    out.answers[bad.endpoint] = (webpush.RETRY, None)
    with freeze_time(NOON) as clock:
        workflow.submit(post)
        push.deliver_due()
        push.deliver_due()
        assert len(out) == 2
        out.answers.clear()
        clock.tick(61)
        push.deliver_due()
        assert [m['endpoint'] for m in out[2:]] == [bad.endpoint]
        assert PushMessage.objects.get().state == PushMessage.SENT
        bad.refresh_from_db()
        assert bad.failing_since is None and bad.last_success_at and good.pk


def test_repeats_end(post, approver, out):
    device = phone(approver)
    out.answers[device.endpoint] = (webpush.RETRY, None)
    with freeze_time(NOON) as clock:
        workflow.submit(post)
        for _n in range(8):
            push.deliver_due()
            clock.tick(1000)
    assert len(out) == 4 and PushMessage.objects.get().state == PushMessage.FAILED


@freeze_time(NOON)
def test_a_phone_that_is_gone_is_removed(post, approver, out):
    device = phone(approver)
    out.answers[device.endpoint] = (webpush.GONE, None)
    workflow.submit(post)
    push.deliver_due()
    assert not PushDevice.objects.exists() and PushMessage.objects.get().state == PushMessage.FAILED


def test_a_message_left_behind_by_a_stopped_worker_is_sent(post, approver, out):
    phone(approver)
    with freeze_time(NOON) as clock:
        workflow.submit(post)
        PushMessage.objects.update(state=PushMessage.SENDING, claimed_at=timezone.now())
        push.deliver_due()
        assert not out
        clock.tick(timedelta(minutes=11))
        push.deliver_due()
        assert len(out) == 1


def test_the_text_is_forgotten_after_a_month(post, approver, out):
    phone(approver)
    with freeze_time(NOON):
        workflow.submit(post)
    with freeze_time('2027-02-20 10:00:00'):
        tasks.cleanup_old_events()
    assert not PushMessage.objects.exists()


# ---------------------------------------------------------------- mails

@freeze_time(NOON)
def test_mails_stay_unless_switched_off(post, approver, out):
    phone(approver)
    workflow.submit(post)
    assert [m.to for m in mail.outbox] == [[approver.email]]
    no_mails(approver)
    workflow.submit(post)
    assert len(mail.outbox) == 1


@freeze_time(NOON)
@pytest.mark.parametrize('why', ['no phone', 'not reachable', 'kind off', 'switched off'])
def test_mails_come_back_when_the_phone_is_not_told(post, approver, out, why):
    no_mails(approver)
    if why != 'no phone':
        phone(approver)
    if why == 'not reachable':
        PushDevice.objects.update(failing_since=timezone.now())
    elif why == 'kind off':
        PushPreference.objects.update(kinds={'beitraege.approval': False})
    elif why == 'switched off':
        NotificationConfig.objects.update(push_enabled=False)
    workflow.submit(post)
    assert len(mail.outbox) == 1


@freeze_time(NOON)
def test_the_mail_is_sent_after_all_when_no_phone_is_reached(post, approver, author, out):
    no_mails(approver)
    no_mails(author)
    for user in (approver, author):
        out.answers[phone(user).endpoint] = (webpush.GONE, None)
    workflow.submit(post)
    assert not mail.outbox
    push.deliver_due()
    assert [m.to for m in mail.outbox] == [[approver.email]]
    assert '/beitraege/freigabe/' in mail.outbox[0].body
    workflow.reject(post, approver, 'Bitte kürzen')
    push.deliver_due()
    assert mail.outbox[1].to == [author.email] and 'Bitte kürzen' in mail.outbox[1].body


def test_the_mails_of_the_night_are_sent_after_all(post, approver, out):
    no_mails(approver)
    out.answers[phone(approver).endpoint] = (webpush.GONE, None)
    with freeze_time(NIGHT):
        three_posts(post)
    with freeze_time(MORNING):
        push.deliver_due()
        push.deliver_due()
    assert len(mail.outbox) == 3


def test_the_night_of_many_loses_no_mail(post, approver, out):
    no_mails(approver)
    out.answers[phone(approver).endpoint] = (webpush.GONE, None)
    with freeze_time(NIGHT):
        three_posts(post, 25)
    with freeze_time(MORNING):
        push.deliver_due()
    assert len(mail.outbox) == 25


def test_a_collection_only_names_what_is_open_at_each_try(post, approver, out):
    device = phone(approver)
    out.answers[device.endpoint] = (webpush.RETRY, None)
    with freeze_time(NIGHT):
        posts = three_posts(post)
    with freeze_time(MORNING) as clock:
        push.deliver_due()
        assert out[0]['payload']['title'] == '3 notifications'
        Beitrag.objects.filter(pk__in=[p.pk for p in posts[1:]]).update(status=Beitrag.STATUS_APPROVED)
        clock.tick(61)
        push.deliver_due()
        assert out[1]['payload']['title'] == 'Post waiting for approval'
        post.thema.freigeber.clear()
        clock.tick(301)
        push.deliver_due()
        assert len(out) == 2


def test_what_one_phone_has_is_not_repeated_in_the_morning(post, approver, out):
    phone(approver)
    out.answers[phone(approver, 'b').endpoint] = (webpush.RETRY, 3600)
    with freeze_time('2027-01-12 18:30:00'):
        workflow.submit(post)
        push.deliver_due()
    with freeze_time('2027-01-12 19:31:00'):
        push.deliver_due()
    with freeze_time(MORNING):
        push.deliver_due()
    assert len(out) == 2


def test_an_old_night_is_not_told_days_later(post, approver, out):
    no_mails(approver)
    phone(approver)
    with freeze_time(NIGHT):
        three_posts(post)
    with freeze_time('2027-01-15 11:00:00'):
        push.deliver_due()
    assert not out and len(mail.outbox) == 3


@pytest.mark.parametrize('how', ['server', 'kind'])
def test_switching_off_sends_the_mails_left_out(post, approver, out, how, monkeypatch):
    no_mails(approver)
    phone(approver)
    monkeypatch.setattr(tasks.deliver_due_push, 'delay', push.deliver_due)
    monkeypatch.setattr(push.transaction, 'on_commit', lambda run: run())
    with freeze_time(NIGHT):
        three_posts(post)
        assert not mail.outbox
        if how == 'server':
            config = NotificationConfig.get_config()
            config.push_enabled = False
            config.save()
            assert len(mail.outbox) == 3
        else:
            PushPreference.objects.update(kinds={'beitraege.approval': False})
    with freeze_time(MORNING):
        push.deliver_due()
    assert not out and len(mail.outbox) == 3


@freeze_time(NOON)
def test_a_mail_that_failed_is_tried_again(post, approver, out, monkeypatch):
    no_mails(approver)
    out.answers[phone(approver).endpoint] = (webpush.GONE, None)
    workflow.submit(post)
    with monkeypatch.context() as broken:
        broken.setattr('registration.email.send_mail', lambda **kwargs: 1 / 0)
        push.deliver_due()
    assert not mail.outbox
    push.deliver_due()
    push.deliver_due()
    assert len(mail.outbox) == 1


@freeze_time(NOON)
def test_the_mail_is_only_left_out_for_a_queued_notification(post, approver, monkeypatch):
    no_mails(approver)
    phone(approver)
    monkeypatch.setattr(push, 'tell', lambda *args, **kwargs: set())  # the phone vanished in between
    workflow.submit(post)
    assert len(mail.outbox) == 1


@freeze_time(NOON)
def test_a_broken_delivery_never_costs_the_mail(post, approver, monkeypatch):
    no_mails(approver)
    phone(approver)
    monkeypatch.setattr(push, 'tell', lambda *args, **kwargs: 1 / 0)
    workflow.submit(post)
    assert len(mail.outbox) == 1


# ---------------------------------------------------------------- page and requests

def test_page_and_bell(client, author, approver, post):
    client.force_login(author)
    page = client.get(reverse('beitraege:mitteilungen')).content.decode()
    assert 'News about my posts' in page and 'Posts waiting for my approval' not in page
    assert '20:00–08:00' in page
    assert 'href="/beitraege/mitteilungen/"' in client.get(reverse('beitraege:meine')).content.decode()
    NotificationConfig.objects.update(push_enabled=False)
    assert client.get(reverse('beitraege:mitteilungen')).status_code == 404
    assert 'href="/beitraege/mitteilungen/"' not in client.get(reverse('beitraege:meine')).content.decode()


def test_switching_on_logging_out_and_the_next_person(client, author, approver, post):
    client.force_login(author)
    data = subscription()
    assert ask(client, 'mitteilungen_geraet', {**data, 'new': False}).status_code == 409
    answer = ask(client, 'mitteilungen_geraet', {**data, 'new': True})
    assert answer.json() == {'ok': True, 'name': 'iPhone'}
    assert ask(client, 'mitteilungen_geraet', {**data, 'new': False}).status_code == 200
    # Another person on the same phone: nobody's notifications arrive any more.
    client.force_login(approver)
    assert ask(client, 'mitteilungen_geraet', {**data, 'new': False}).json()['off'] is True
    assert not PushDevice.objects.exists()
    ask(client, 'mitteilungen_geraet', {**data, 'new': True})
    assert PushDevice.objects.get().user == approver
    client.logout()
    assert not PushDevice.objects.exists()


def test_a_person_without_rights_still_switches_off_the_phone_of_another(client, author, monkeypatch):
    client.force_login(author)
    data = subscription()
    ask(client, 'mitteilungen_geraet', {**data, 'new': True})
    client.force_login(person('mitglied@example.org'))
    # The page they see has the script, but no bell.
    page = client.get(reverse('beitraege:meine'))
    assert page.status_code == 403
    monkeypatch.setattr('beitraege.views._works_with_posts', lambda user: True)
    page = client.get(reverse('beitraege:meine')).content.decode()
    assert 'id="phone-config"' in page and 'class="phone-head"' not in page
    assert ask(client, 'mitteilungen_geraet', {**data, 'new': False}).status_code == 409
    assert not PushDevice.objects.exists()


def test_strange_subscriptions_are_refused(client, author):
    client.force_login(author)
    for data in ({'new': True}, {**subscription(), 'new': True, 'endpoint': 'https://evil.example/x'},
                 {**subscription(), 'new': True, 'endpoint': 'https://127.0.0.1/x'},
                 {**subscription(), 'new': True, 'keys': {'p256dh': 'x', 'auth': 'y'}},
                 {'endpoint': 5, 'keys': [], 'new': True}):
        assert ask(client, 'mitteilungen_geraet', data).status_code == 400
    assert ask(client, 'mitteilungen_geraet', [1]).status_code == 400
    assert not PushDevice.objects.exists()


def test_requests_need_a_login_and_a_right(client, author):
    for name in ('mitteilungen_geraet', 'mitteilungen_probe', 'mitteilungen_wahl'):
        assert ask(client, name, {}).status_code == 401
    client.force_login(person('mitglied@example.org'))
    assert ask(client, 'mitteilungen_geraet', {**subscription(), 'new': True}).status_code == 403


def test_removing_only_the_own_phones(client, author, approver):
    mine, other = phone(author), phone(approver)
    client.force_login(author)
    client.post(reverse('beitraege:mitteilungen_geraet_weg'), {'geraet': other.pk})
    ask(client, 'mitteilungen_geraet_weg', {'endpoint': other.endpoint})
    assert PushDevice.objects.count() == 2
    client.post(reverse('beitraege:mitteilungen_geraet_weg'), {'geraet': mine.pk})
    assert list(PushDevice.objects.all()) == [other]


def test_trial_goes_to_this_phone_also_at_night(client, author, out):
    first, _second = phone(author), phone(author, 'b')
    client.force_login(author)
    with freeze_time(NIGHT) as clock:
        client.force_login(author)
        assert ask(client, 'mitteilungen_probe', {'endpoint': first.endpoint}).status_code == 200
        assert ask(client, 'mitteilungen_probe', {'endpoint': first.endpoint}).status_code == 429
        assert ask(client, 'mitteilungen_probe', {'endpoint': 'https://x'}).status_code == 404
        push.deliver_due()
        assert not out
        clock.tick(11)
        push.deliver_due()
        assert [m['endpoint'] for m in out] == [first.endpoint]
        assert not push.recent(author)


def test_choices_are_kept(client, author):
    client.force_login(author)
    assert ask(client, 'mitteilungen_wahl', {'kind': 'beitraege.own', 'on': False}).status_code == 200
    assert ask(client, 'mitteilungen_wahl', {'mail': False}).status_code == 200
    choice = PushPreference.objects.get(user=author)
    assert choice.kinds == {'beitraege.own': False} and choice.mails is False
    for data in ({'kind': 'beitraege.approval', 'on': True}, {'kind': 'x', 'on': True},
                 {'kind': 'beitraege.own', 'on': 'ja'}, {}):
        assert ask(client, 'mitteilungen_wahl', data).status_code == 400


def test_keys_are_kept_encrypted_and_renewed_when_unreadable(settings, author):
    private, public = push.keys()
    assert push.keys() == (private, public)
    config = NotificationConfig.get_config()
    assert private not in config.push_private_key
    config.save()  # the form of the admin keeps them
    assert push.keys() == (private, public)
    phone(author)
    settings.SECRET_KEY = 'another'
    assert push.keys()[1] != public and not PushDevice.objects.exists()


def test_the_minute_task_follows_the_switch():
    from django_celery_beat.models import PeriodicTask

    config = NotificationConfig.get_config()
    config.save()
    task = PeriodicTask.objects.get(task='notifications.tasks.deliver_due_push')
    assert task.enabled and task.interval.every == 1
    config.push_enabled = False
    config.save()
    task.refresh_from_db()
    assert not task.enabled
