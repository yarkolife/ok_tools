"""Guards of the machine-to-machine endpoints of the host agents.

The host agents (storage: ``deployment/storage/oktools-storage.py``, update:
``deployment/update/oktools-update.py``) post to ``/internal/...`` on the web
container. All guards are required:

* the agent's token (``.env``) in ``X-Internal-Token``;
* the request comes straight to the web container (127.0.0.1:8010 on the
  host), not through nginx: nginx sets ``X-Forwarded-For`` / ``X-Real-IP``,
  the agents never do. nginx also answers 404 for ``/internal/``;
* it comes from the server itself: a connection from the host to the
  published port reaches the container from the gateway of its Docker
  network, a client in the LAN (the compose file without nginx publishes
  8010 on all interfaces) from its own address. Loopback is allowed for
  tests; an ``*_ALLOWED_IPS`` setting adds addresses;
* POST with a JSON object.
"""

from django.conf import settings
from django.http import JsonResponse
import hmac
import json
import logging


logger = logging.getLogger(__name__)

PROXY_HEADERS = ('HTTP_X_FORWARDED_FOR', 'HTTP_X_REAL_IP', 'HTTP_FORWARDED')


def gateways() -> set:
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


def from_host(request, allowed_ips_setting: str) -> bool:
    addr = request.META.get('REMOTE_ADDR', '')
    allowed = {'127.0.0.1', '::1'} | gateways()
    extra = getattr(settings, allowed_ips_setting, '') or ''
    allowed |= {a.strip() for a in str(extra).split(',') if a.strip()}
    return addr in allowed


def token_ok(request, token_setting: str) -> bool:
    expected = getattr(settings, token_setting, '') or ''
    given = request.headers.get('X-Internal-Token', '')
    return bool(expected) and hmac.compare_digest(given.encode(), expected.encode())


def read_agent_request(request, token_setting: str, allowed_ips_setting: str, name: str):
    """(body, None) for a request that passed every guard, else (None, response)."""
    if any(request.META.get(h) for h in PROXY_HEADERS):
        # Came through nginx (the public site): this address is server-only.
        return None, JsonResponse({'error': 'not found'}, status=404)
    if not from_host(request, allowed_ips_setting):
        logger.warning('%s: request from %s refused (not the server)',
                       name, request.META.get('REMOTE_ADDR', '?'))
        return None, JsonResponse({'error': 'not found'}, status=404)
    if not token_ok(request, token_setting):
        logger.warning('%s: request with a wrong or missing token refused', name)
        return None, JsonResponse({'error': 'forbidden'}, status=403)
    try:
        body = json.loads(request.body or b'{}')
    except ValueError:
        return None, JsonResponse({'error': 'invalid JSON'}, status=400)
    if not isinstance(body, dict):
        return None, JsonResponse({'error': 'invalid JSON'}, status=400)
    return body, None
