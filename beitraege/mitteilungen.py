"""Notifications on the phone: the page "Mitteilungen" and its requests.

Switched on per device by a tap in the app; what arrives is chosen per person.
Sending and the rules are in ``notifications.push``.
"""

from django.apps import apps
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.http import Http404
from django.http import JsonResponse
from django.shortcuts import redirect
from django.shortcuts import render
from django.urls import reverse
from django.utils.crypto import salted_hmac
from django.utils.translation import gettext as _
from django.utils.translation import pgettext
from django.views.decorators.http import require_GET
from django.views.decorators.http import require_POST
from functools import wraps
import json
import re


TRIAL_DELAY = 10  # seconds to close the app
DEVICES = (('iPhone', 'iPhone'), ('iPad', 'iPad'), ('Android', 'Android'), ('Windows', 'Windows'),
           ('Macintosh', 'Mac'), ('Linux', 'Linux'))


def _push():
    """The delivery, or 404 where notifications on the phone are switched off."""
    if not apps.is_installed('notifications'):
        raise Http404()
    from notifications import push

    if not push.enabled():
        raise Http404()
    return push


def for_pages(request) -> dict:
    """For the bell, the invitation and the script; empty when switched off.

    ``show``: there is something to get. The script also runs without it: it
    switches off a phone that still belongs to somebody who used it before.
    """
    from notifications import push

    user = request.user
    if not push.enabled():
        return {}
    return {
        'show': bool(push.kinds_for(user)),
        # This session already knows its phone; otherwise the script asks.
        'checked': push.SESSION_KEY in request.session,
        'key': push.keys()[1],
        'owner': salted_hmac('beitraege.mitteilungen', str(user.pk)).hexdigest()[:16],
        'page_url': reverse('beitraege:mitteilungen'),
        'device_url': reverse('beitraege:mitteilungen_geraet'),
        'remove_url': reverse('beitraege:mitteilungen_geraet_weg'),
        'test_url': reverse('beitraege:mitteilungen_probe'),
        'choice_url': reverse('beitraege:mitteilungen_wahl'),
    }


def _answer(status: int = 400, error: str = '', **more) -> JsonResponse:
    return JsonResponse({'ok': False, 'error': error or _('This did not work. Please try again.'), **more},
                        status=status)


def with_json(view):
    """A POST of the script: logged in (JSON answer, no redirect), body is an object."""
    @wraps(view)
    @require_POST
    def inner(request):
        if not request.user.is_authenticated:
            return _answer(401, _('Please log in again.'))
        try:
            data = json.loads(request.body[:10000])
        except ValueError:
            return _answer()
        if not isinstance(data, dict):
            return _answer()
        return view(request, _push(), data)
    return inner


def _text(data, key) -> str:
    value = data.get(key)
    return value if isinstance(value, str) else ''


def _device_name(agent: str) -> str:
    return next((name for sign, name in DEVICES if re.search(sign, agent)), _('Browser'))


@login_required
@require_GET
def seite(request):
    push = _push()
    from notifications.models import PushDevice
    from notifications.models import PushPreference

    kinds = push.kinds_for(request.user)
    preference = PushPreference.objects.filter(user=request.user).first() or PushPreference()
    return render(request, 'beitraege/mitteilungen.html', {
        'title': pgettext('phone notifications', 'Notifications'),
        'kinds': [{'code': kind.code, 'label': kind.label, 'help': kind.help,
                   'on': preference.kinds.get(kind.code, kind.default)} for kind in kinds],
        'mail_choice': any(kind.mail for kind in kinds),
        'mail_on': preference.mails,
        'quiet': push.quiet_text(),
        'recent': [{'title': m.title, 'body': m.body, 'url': m.url, 'at': m.created_at}
                   for m in push.recent(request.user)[:50]],
        'devices': [{'pk': d.pk, 'name': d.name, 'last_success_at': d.last_success_at,
                     'created_at': d.created_at, 'hash': d.endpoint_hash}
                    for d in PushDevice.objects.filter(user=request.user)],
    })


@with_json
def geraet(request, push, data):
    """Switch on this phone (``new``), or the silent check when a page opens."""
    from notifications.webpush import PushError

    keys = data.get('keys') if isinstance(data.get('keys'), dict) else {}
    endpoint = _text(data, 'endpoint')
    if data.get('new') is True:
        if not push.kinds_for(request.user):
            return _answer(403)
    elif push.known_device(request.user, endpoint) is None:
        # Removed in the list, logged out, or another person's: stays off.
        return _answer(409, off=True)
    try:
        device = push.add_device(request.user, endpoint, _text(keys, 'p256dh'), _text(keys, 'auth'),
                                 _device_name(request.META.get('HTTP_USER_AGENT', '')))
    except PushError:
        return _answer(400, _('This browser cannot receive notifications from here.'))
    request.session[push.SESSION_KEY] = device.pk
    return JsonResponse({'ok': True, 'name': device.name})


@login_required
@require_POST
def geraet_weg(request):
    """Switch off a phone: this one (script) or one from the list (form)."""
    push = _push()
    from notifications.models import PushDevice

    devices = PushDevice.objects.filter(user=request.user)
    if request.content_type == 'application/json':
        try:
            data = json.loads(request.body[:10000])
        except ValueError:
            data = None
        if not isinstance(data, dict):
            return _answer()
        devices.filter(endpoint_hash=push.endpoint_hash(_text(data, 'endpoint'))).delete()
        return JsonResponse({'ok': True})
    pk = request.POST.get('geraet', '')
    if pk.isdigit() and devices.filter(pk=int(pk)).delete()[0]:
        messages.success(request, _('This device gets no more notifications.'))
    return redirect('beitraege:mitteilungen')


@with_json
def probe(request, push, data):
    from notifications.models import PushDevice

    device = PushDevice.objects.filter(
        user=request.user, endpoint_hash=push.endpoint_hash(_text(data, 'endpoint'))).first()
    if device is None:
        return _answer(404, _('This phone is not switched on.'))
    if not cache.add(f'beitraege-push-trial:{request.user.pk}', 1, TRIAL_DELAY):
        return _answer(429, _('A trial is already on its way.'))
    push.trial(device, reverse('beitraege:mitteilungen'), TRIAL_DELAY)
    return JsonResponse({'ok': True})


@with_json
def wahl(request, push, data):
    """One switch of the page: a kind, or the mails."""
    from django.db import transaction
    from notifications.models import PushPreference

    on = data.get('on', data.get('mail'))
    if not isinstance(on, bool):
        return _answer()
    if 'mail' not in data and _text(data, 'kind') not in {k.code for k in push.kinds_for(request.user)}:
        return _answer()
    with transaction.atomic():
        PushPreference.objects.get_or_create(user=request.user)
        preference = PushPreference.objects.select_for_update().get(user=request.user)
        if 'mail' in data:
            preference.mails = on
        else:
            preference.kinds[data['kind']] = on
        preference.save()
    return JsonResponse({'ok': True})
