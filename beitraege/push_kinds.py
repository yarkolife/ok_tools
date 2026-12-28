"""The notifications of the post pages on the phone (see notifications/push.py).

The subject of a message is ``<post>:<outcome>:<who did it>``. The text shows
up on a locked phone: only the matter and the title of the post, never names,
reasons or error texts.
"""

from . import notify
from .models import Beitrag
from .models import approves_all
from django.contrib.auth import get_user_model
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from notifications import push


APPROVAL = 'beitraege.approval'
OWN = 'beitraege.own'

TITLES = {
    'submitted': _('Post waiting for approval'),
    'rejected': _('Your post was sent back'),
    'changed': _('Your post was changed'),
    'withdrawn': _('Your post was withdrawn'),
    'failed': _('Post could not be published'),
}
# Nothing to report any more once the post has left this state.
OPEN = {
    'submitted': (Beitrag.STATUS_SUBMITTED,),
    'rejected': (Beitrag.STATUS_REJECTED,),
    'failed': (Beitrag.STATUS_FAILED, Beitrag.STATUS_PARTIAL),
}


def _writes(user) -> bool:
    return user.has_perm('beitraege.add_beitrag')


def _approves(user) -> bool:
    return approves_all(user) or user.beitrag_themen.exists()


def _parts(message):
    """``(post, outcome, who did it)``; the post is None when it is deleted."""
    pk, what, by = message.subject.split(':')
    beitrag = Beitrag.objects.select_related('thema', 'created_by').filter(pk=pk).first()
    return beitrag, what, get_user_model().objects.filter(pk=by).first() if by else None


def _still(message) -> bool:
    beitrag, what, _by = _parts(message)
    if beitrag is None or beitrag.status not in OPEN.get(what, (beitrag.status,)):
        return False
    return what != 'submitted' or beitrag.may_approve(message.user)


def _mail(message) -> bool:
    beitrag, what, by = _parts(message)
    if what == 'submitted':
        return notify.mail_approver(beitrag, message.user)
    if what == 'rejected':
        return notify.mail_rejected(beitrag, message.user, by)
    return notify.mail_changed(beitrag, message.user, by)


push.register(push.Kind(
    code=APPROVAL, label=_('Posts waiting for my approval'),
    help=_('As soon as somebody submits a post.'),
    may=_approves, still=_still, mail=_mail))
push.register(push.Kind(
    code=OWN, label=_('News about my posts'),
    help=_('Sent back, changed, withdrawn or not published. Approvers also hear when a post '
           'they approved could not be published.'),
    may=lambda user: _writes(user) or _approves(user), still=_still, mail=_mail))


def tell(code: str, users, beitrag: Beitrag, what: str, *, by=None, no_mail=()) -> set[int]:
    with push.site_language():
        title = str(TITLES[what])
    return push.tell(
        code, users, title=title, body=beitrag.titel,
        url=reverse('beitraege:pruefen', args=[beitrag.pk]),
        subject=f'{beitrag.pk}:{what}:{getattr(by, "pk", None) or ""}',
        dedup_key=f'{what}|{beitrag.pk}|{timezone.localtime(beitrag.updated_at):%Y%m%d%H%M%S%f}',
        actor=by, no_mail=no_mail)
