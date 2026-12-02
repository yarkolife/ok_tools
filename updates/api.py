"""Machine-to-machine endpoint of the update agent.

``deployment/update/oktools-update.py`` (deploy user, every minute) posts its
``status.json`` and the outcome of requests it carried out, and gets the
oldest request the operator made on the update page. Guards (token
``UPDATE_AGENT_TOKEN``, direct call from the server, no proxy): see
:mod:`ok_tools.internal_api`; ``UPDATE_AGENT_ALLOWED_IPS`` adds addresses.
"""

from . import services
from django.db import transaction
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from ok_tools.internal_api import read_agent_request


@csrf_exempt
@require_POST
def host_sync(request):
    """Store the agent's status and answer with the next request, if any."""
    body, refused = read_agent_request(
        request, 'UPDATE_AGENT_TOKEN', 'UPDATE_AGENT_ALLOWED_IPS', 'Update agent')
    if refused:
        return refused
    with transaction.atomic():
        services.apply_report(body.get('status') or {}, body.get('results') or [])
    return JsonResponse({'request': services.next_request()})
