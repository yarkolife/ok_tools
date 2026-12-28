"""Reel Studio on the phone, inside the app of the posts.

The pages, the rules and the scripts are those of ``tools.reels_api``; only
the look differs, and no link leaves /beitraege/: the phone would open it
outside the app.
"""

from . import by_hand
from django.apps import apps
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.shortcuts import redirect
from django.utils.translation import gettext as _


FINISHED = 10       # on one page of the list
PHONE_STEPS = [('-30', '−30'), ('-5', '−5'), ('-1', '−1'), ('1', '+1'), ('5', '+5'), ('30', '+30')]     # seconds


def _studio():
    """The desktop pages; ``tools`` may be left out of an installation."""
    if not apps.is_installed('tools'):
        raise Http404
    from tools import reels_api

    return reels_api


def liste(request):
    """Broadcasts without a reel, drafts, reels in work and finished ones."""
    page = type('PhoneList', (_studio().ReelListView,), {
        'template_name': 'beitraege/reels.html', 'page_name': 'beitraege:reel', 'per_page': FINISHED})
    return page.as_view()(request)


def reel(request, number):
    """The reel of one broadcast."""
    studio = _studio()
    publishes = request.user.is_authenticated and by_hand.may_post_reels(request.user)
    page = type('PhoneReel', (studio.ReelEditView,), {
        'template_name': 'beitraege/reel.html', 'list_name': 'beitraege:reels', 
        'part_scripts': ('tools/reel_part.js', 'beitraege/reel_teil.js'),
        'extra_context': {
            'phone_steps': PHONE_STEPS,
            'story': by_hand.story_of(number) if publishes else {},
            'by_hand': by_hand.is_switched_on(),
            'publishes': publishes}})
    return page.as_view()(request, number=number)


@login_required
def weiter(request, number):
    """From the finished reel to the page that publishes it by hand."""
    _studio()
    from tools.models import Reel
    from tools.services.reels import post_of

    if not by_hand.may_post_reels(request.user):
        raise PermissionDenied
    made = Reel.objects.filter(license__number=number).exclude(filename='').first()
    post = post_of(made) if made else None
    channels = by_hand.reel_channels(post) if post and by_hand.is_switched_on() else []
    if not channels:
        messages.info(request, _('This reel is not published by hand.'))
        return redirect('beitraege:reel', number)
    channel = next((one for one in channels if one.state == by_hand.OPEN), channels[0])
    return redirect('beitraege:von_hand', by_hand.REEL, post.pk, channel.platform)
