"""Machine-to-machine endpoint of the storage host agent.

``deployment/storage/oktools-storage.py`` (root, every minute) posts what it
found and gets the storages to mount, passwords included, for the credentials
files it writes. Guards (token ``STORAGE_AGENT_TOKEN``, direct call from the
server, no proxy): see :mod:`ok_tools.internal_api`; ``STORAGE_AGENT_ALLOWED_IPS``
adds addresses.
"""

from django.db import transaction
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from media_files import storage_mounts
from ok_tools.internal_api import read_agent_request


@csrf_exempt
@require_POST
def host_sync(request):
    """Store the agent's report and answer with the storages to mount."""
    body, refused = read_agent_request(
        request, 'STORAGE_AGENT_TOKEN', 'STORAGE_AGENT_ALLOWED_IPS', 'Storage agent')
    if refused:
        return refused
    with transaction.atomic():
        storage_mounts.apply_report(body.get('report') or {}, body.get('storages') or {})
    return JsonResponse({
        'volumes_root': storage_mounts.volumes_root(),
        'storages': storage_mounts.agent_storages(),
    })
