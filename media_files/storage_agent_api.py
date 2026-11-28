"""Machine-to-machine endpoint of the storage host agent.

``deployment/storage/oktools-storage.py`` (root, every minute) posts what it
found and gets the storages to mount, passwords included, for the credentials
files it writes. Three guards, all required:

* the token ``STORAGE_AGENT_TOKEN`` (.env) in ``X-Internal-Token``;
* the request comes straight to the web container (127.0.0.1:8010 on the
  host), not through nginx: nginx sets ``X-Forwarded-For`` / ``X-Real-IP``,
  the agent never does. nginx also answers 404 for ``/internal/``;
* it comes from the server itself: a connection from the host to the
  published port reaches the container from the gateway of its Docker
  network, a client in the LAN (the compose file without nginx publishes
  8010 on all interfaces) from its own address. Loopback is allowed for
  tests; ``STORAGE_AGENT_ALLOWED_IPS`` adds addresses;
* POST with JSON only.
"""

from django.conf import settings
from django.db import transaction
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from media_files import storage_mounts
import hmac
import json
import logging


logger = logging.getLogger(__name__)

PROXY_HEADERS = ('HTTP_X_FORWARDED_FOR', 'HTTP_X_REAL_IP', 'HTTP_FORWARDED')


def _gateways() -> set:
    """Default gateways of this container (the Docker host), from /proc/net/route."""
    found = set()
    try:
        with open('/proc/net/route', encoding='ascii') as fh:
            lines = fh.read().splitlines()[1:]
    except OSError:
        return found
    for line in lines:
        fields = line.split()
        if len(fields) > 2 and fields[1] == '00000000':
            try:
                raw = bytes.fromhex(fields[2])
            except ValueError:
                continue
            found.add('.'.join(str(b) for b in reversed(raw)))
    return found


def _from_host(request) -> bool:
    addr = request.META.get('REMOTE_ADDR', '')
    allowed = {'127.0.0.1', '::1'} | _gateways()
    extra = getattr(settings, 'STORAGE_AGENT_ALLOWED_IPS', '') or ''
    allowed |= {a.strip() for a in str(extra).split(',') if a.strip()}
    return addr in allowed


def _token_ok(request) -> bool:
    expected = getattr(settings, 'STORAGE_AGENT_TOKEN', '') or ''
    given = request.headers.get('X-Internal-Token', '')
    return bool(expected) and hmac.compare_digest(given.encode(), expected.encode())


@csrf_exempt
@require_POST
def host_sync(request):
    """Store the agent's report and answer with the storages to mount."""
    if any(request.META.get(h) for h in PROXY_HEADERS):
        # Came through nginx (the public site): this address is server-only.
        return JsonResponse({'error': 'not found'}, status=404)
    if not _from_host(request):
        logger.warning('Storage agent: request from %s refused (not the server)',
                       request.META.get('REMOTE_ADDR', '?'))
        return JsonResponse({'error': 'not found'}, status=404)
    if not _token_ok(request):
        logger.warning('Storage agent: request with a wrong or missing token refused')
        return JsonResponse({'error': 'forbidden'}, status=403)
    try:
        body = json.loads(request.body or b'{}')
    except ValueError:
        return JsonResponse({'error': 'invalid JSON'}, status=400)
    if not isinstance(body, dict):
        return JsonResponse({'error': 'invalid JSON'}, status=400)
    with transaction.atomic():
        storage_mounts.apply_report(body.get('report') or {}, body.get('storages') or {})
    return JsonResponse({
        'volumes_root': storage_mounts.volumes_root(),
        'storages': storage_mounts.agent_storages(),
    })
