"""Prometheus metrics, closed to the public.

django_prometheus has no access control, and the metrics list every URL of the
application. A scraper sends ``Authorization: Bearer <PROMETHEUS_TOKEN>``; in
the browser a superuser may look.
"""

from django.conf import settings
from django.http import Http404
from django_prometheus.exports import ExportToDjangoView
import hmac


def metrics(request):
    """The metrics for the scraper or a superuser, 404 for everybody else."""
    token = settings.PROMETHEUS_TOKEN
    given = request.headers.get('Authorization', '')
    if token and hmac.compare_digest(given.encode(), f'Bearer {token}'.encode()):
        return ExportToDjangoView(request)
    if request.user.is_active and request.user.is_superuser:
        return ExportToDjangoView(request)
    raise Http404
