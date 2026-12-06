"""The review page and its pictures, opened with the personal link from the mail.

The link carries the review's random token, so it opens without logging in
(also on the phone, where people share the pictures). Pictures are kept in a
dot folder of the media that nginx does not serve; only these views give
them out.

The channel's own review has a token as well, but opens only for staff
until it is made public; then also at ``kanal/<year>/``.
"""

from .models import KanalRueckblick
from .models import Rueckblick
from .models import RueckblickConfig
from .services.build import download_name
from .services.build import file_prefix
from .services.build import zip_bytes
from .services.render import FORMATS
from django.contrib.auth.decorators import login_required
from django.http import FileResponse
from django.http import Http404
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.shortcuts import redirect
from django.shortcuts import render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.cache import never_cache


def _review(request, token):
    """The personal review of the token, or the channel's for staff and once it is public."""
    review = Rueckblick.objects.filter(token=token).first()
    if review is None:
        review = get_object_or_404(KanalRueckblick, token=token)
        if not review.public and not getattr(request.user, 'is_staff', False):
            raise Http404()
    if not review.rendered_at:
        raise Http404()
    return review


@never_cache
def show(request, token, fmt=None):
    """Show the cards one after another, with download and share buttons.

    With ``fmt`` the page keeps to one format: ``story`` fills a phone's
    screen, ``wide`` shows the 16:9 pictures. Without it the visitor chooses.
    """
    review = _review(request, token)
    if isinstance(review, Rueckblick) and not review.opened_at:
        Rueckblick.objects.filter(pk=review.pk).update(opened_at=timezone.now())
    return _page(request, review, fmt)


@never_cache
def channel(request, year, fmt=None):
    """The channel's review of a year at a plain address, once it is public."""
    review = get_object_or_404(KanalRueckblick, year=year, public=True, rendered_at__isnull=False)
    return _page(request, review, fmt)


def _page(request, review, fmt):
    if isinstance(review, KanalRueckblick):
        from .services.build import organization_name

        name = organization_name() or _('Our channel')
    else:
        name = review.name
    cards = [
        {
            'number': number,
            'key': card['key'],
            'text': card.get('text', ''),
            'formats': {fmt: _picture_url(review, card['key'], fmt) for fmt in FORMATS},
            'names': {fmt: download_name(review, number, card['key'], fmt) for fmt in FORMATS},
        }
        for number, card in enumerate(review.cards, 1)
    ]
    return render(request, 'rueckblick/show.html', {
        'review': review, 'cards': cards, 'fixed': fmt, 'name': name,
        'channel': isinstance(review, KanalRueckblick),
    })


def _picture_url(review, key, fmt) -> str:
    from django.urls import reverse

    # The address changes with every new rendering, so a browser never keeps showing old cards.
    version = int(review.rendered_at.timestamp()) if review.rendered_at else 0
    return reverse('rueckblick:picture', args=[review.token, key, fmt]) + f'?v={version}'


def picture(request, token, key, fmt):
    """One card picture; ``?download=1`` saves it under a readable name."""
    review = _review(request, token)
    keys = [card['key'] for card in review.cards]
    if fmt not in FORMATS or key not in keys:
        raise Http404()
    path = review.picture(key, fmt)
    if not path.exists():
        raise Http404()
    response = FileResponse(
        path.open('rb'), content_type='image/png',
        as_attachment=bool(request.GET.get('download')),
        filename=download_name(review, keys.index(key) + 1, key, fmt))
    response['Cache-Control'] = 'private, max-age=3600'
    return response


def archive(request, token):
    """All pictures of the review as one ZIP."""
    review = _review(request, token)
    response = HttpResponse(zip_bytes(review), content_type='application/zip')
    response['Content-Disposition'] = f'attachment; filename="{file_prefix(review)}.zip"'
    return response


@login_required
def mine(request):
    """Open the logged-in user's review of the configured year (dashboard banner)."""
    year = RueckblickConfig.get_config().year
    review = Rueckblick.objects.filter(user=request.user, year=year, rendered_at__isnull=False).first()
    if review is None:
        raise Http404()
    return redirect('rueckblick:show', token=review.token)


def banner_review(user):
    """Return the review the dashboard banner points to, or None."""
    if not getattr(user, 'is_authenticated', False):
        return None
    config = RueckblickConfig.get_config()
    if not config.banner_open():
        return None
    return Rueckblick.objects.filter(user=user, year=config.year, rendered_at__isnull=False).first()
