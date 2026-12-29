"""
Email approval endpoints for rental requests.

These views are intentionally simple and do not require authentication:
access is protected by signed tokens with expiration.
"""

from __future__ import annotations

from django.db import transaction
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, render
from django.utils.translation import gettext_lazy as _
from django.views.decorators.http import require_http_methods

from rental.email_approval import load_approval_token
from rental.models import RentalRequest
from rental.views import _user_display_name

import logging


logger = logging.getLogger('django')


def _result(request, title, message, *, state='done', status=200):
    return render(request, "rental/email_approval_result.html",
                  {"state": state, "title": title, "message": message}, status=status)


@require_http_methods(["GET", "HEAD", "POST"])
def email_approval_action(request: HttpRequest, rental_id: int, action: str, token: str) -> HttpResponse:
    """Show the request behind the link in the mail; the button (POST) decides.

    Opening the link changes nothing: mail programs and virus scanners open
    links on their own.
    """
    from rental.config import get_rental_approval_token_max_age_seconds
    max_age = get_rental_approval_token_max_age_seconds()

    try:
        data = load_approval_token(token, max_age_seconds=max_age)
    except Exception:
        return _result(request, _("Invalid or expired link"),
                       _("This approval link is invalid or has expired."), state='invalid', status=400)

    if int(data.get("rental_id", -1)) != int(rental_id) or str(data.get("action")) != str(action):
        return _result(request, _("Invalid link"),
                       _("This approval link does not match the request."), state='invalid', status=400)

    if action not in ("approve", "deny"):
        return _result(request, _("Invalid action"),
                       _("Unsupported approval action."), state='invalid', status=400)

    if request.method == "POST":
        return _decide(request, rental_id, action)

    rr = get_object_or_404(RentalRequest.objects.select_related("user__profile"), id=rental_id)
    if rr.status != "draft":
        return _already_processed(request)

    return render(request, "rental/email_approval_result.html", {
        "state": "confirm",
        "action": action,
        "title": _("Approve this rental request?") if action == "approve" else _("Decline this rental request?"),
        "rental": rr,
        "borrower": _user_display_name(rr.user),
        "items": rr.items.select_related("inventory_item"),
        "rooms": rr.room_rentals.select_related("room"),
    })


def _already_processed(request):
    return _result(request, _("Nothing to do"), _("This request has already been processed."))


def _decide(request, rental_id, action):
    """Approve or decline a request that still waits, and tell the borrower."""
    # The row lock keeps two people who press at the same time from both deciding.
    with transaction.atomic():
        rr = get_object_or_404(RentalRequest.objects.select_for_update(), id=rental_id)
        if rr.status != "draft":
            return _already_processed(request)
        rr.status = "reserved" if action == "approve" else "cancelled"
        rr.save(update_fields=["status"])

    from rental import email_approval
    try:
        if action == "approve":
            email_approval.send_user_approved_email(rental_request=rr)
        else:
            email_approval.send_user_declined_email(rental_request=rr)
    except Exception:
        # Do not fail the decision on email errors
        logger.exception("Failed to send the decision (%s) to the user (rental_request_id=%s)", action, rr.id)

    if action == "approve":
        return _result(request, _("Approved"), _("The request has been approved and reserved."))
    return _result(request, _("Declined"), _("The request has been declined."))
