"""The tabs of the post pages."""

from beitraege import by_hand
from django import template
import logging


register = template.Library()
logger = logging.getLogger('django')


@register.simple_tag
def post_tabs(user) -> dict:
    """Which tabs a person sees and how many cards wait under "Publish"."""
    writes = user.has_perm('beitraege.add_beitrag')
    tabs = {
        'write': writes,
        'posts': writes or user.has_perm('beitraege.freigeben_alle') or user.beitrag_themen.exists(),
        'publish': False, 'due': 0, 'reels': False,
    }
    try:
        tabs['reels'] = by_hand.may_make_reels(user)
        if by_hand.is_switched_on() and by_hand.may_publish(user):
            tabs.update(publish=True, due=by_hand.due_count(user))
    except Exception:  # the pages for writing work without it
        logger.exception('Could not count what waits for publishing by hand')
    return tabs
