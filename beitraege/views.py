"""Mobile pages: write, edit, check and approve a post; photos for Meta.

None of these pages lives below /admin, which a channel may only open from
its office network: staff on the road log in at /profile/login/.

- "Neuer Beitrag" needs a login and the right to add posts.
- "Meine Beiträge" lists the own posts and those waiting for the approver.
- "Bearbeiten": the author and the approvers change a post until it is
  approved; approvers also the text per platform and the crop of a photo,
  and they may save and approve in one go. From the approval mail the
  approver edits without logging in (the personal link already allows
  approving); the author is told about the change.
- "Zurueckziehen": an approver takes a published post off the platforms
  (website: WordPress trash; Facebook and Instagram: deleted). An approved
  post that waits for its time can be held back on the check page.
- The check page opens for approvers (logged in, or from the personal link
  in the approval mail) and read-only for the author. Opening only shows
  the post; approving needs the button (POST), because mail scanners open
  links on their own.
- "Veroeffentlichen": approvers publish reels and posts on Instagram and
  Facebook themselves with the share sheet of the phone (see by_hand.py).
- Photo renditions: public under their token once the post is approved
  (Instagram and Facebook download them), before that only with a signed
  preview link.
"""

from . import by_hand
from . import workflow
from .forms import BeitragForm
from .links import preview_allowed
from .links import preview_url
from .links import previews
from .models import PLATFORM_INSTAGRAM
from .models import Beitrag
from .models import BeitragFoto
from .models import BeitragZiel
from .models import BeitragsConfig
from .models import approves_all
from .models import in_platform_order
from .models import person_name
from .workflow import INSTAGRAM_CAPTION_MAX
from .services import images
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.decorators import permission_required
from django.core.exceptions import PermissionDenied
from django.core.exceptions import ValidationError
from django.core.validators import URLValidator
from django.db import transaction
from django.http import FileResponse
from django.http import Http404
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.shortcuts import redirect
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from django.views.decorators.http import require_http_methods
from pathlib import Path


CROP_CHOICES = [(0, gettext_lazy('top')), (25, '25 %'), (50, gettext_lazy('middle')),
                (75, '75 %'), (100, gettext_lazy('bottom'))]


def _works_with_posts(user) -> bool:
    """Staff who write or approve posts."""
    return bool(user.has_perm('beitraege.add_beitrag') or user.has_perm('beitraege.freigeben_alle')
                or user.beitrag_themen.exists())


@login_required
@permission_required('beitraege.add_beitrag', raise_exception=True)
@require_http_methods(['GET', 'POST'])
def neu(request):
    draft = request.POST.get('aktion') == 'entwurf'
    form = BeitragForm(request.POST or None, request.FILES or None, draft=draft)
    if request.method == 'POST' and form.is_valid():
        data = form.cleaned_data
        with transaction.atomic():
            beitrag = Beitrag.objects.create(
                titel=data['titel'], text=data['text'], link=data['link'] or '',
                thema=data['thema'], einwilligung=data['einwilligung'],
                publish_at=data['publish_at'], created_by=request.user)
            for position, upload in enumerate(data['fotos']):
                BeitragFoto.objects.create(beitrag=beitrag, bild=upload, position=position)
            workflow.ensure_ziele(beitrag, platforms=data['plattformen'] or None)
            if not draft:
                workflow.submit(beitrag)
        if draft:
            messages.success(request, _('Saved as a draft. Tap it below to go on.'))
            return redirect('beitraege:meine')
        return redirect('beitraege:eingereicht', pk=beitrag.pk)
    from .models import BeitragsConfig

    config = BeitragsConfig.get_config()
    return render(request, 'beitraege/neu.html', {
        'form': form, 'title': _('New post'),
        'mail': config if config.is_mail_configured() and config.mail_address else None,
    })


@login_required
def meine(request):
    """The own posts and, for approvers, the posts waiting for them."""
    from django.db.models import Q

    if not _works_with_posts(request.user):
        if by_hand.is_switched_on() and by_hand.may_publish(request.user):
            return redirect('beitraege:veroeffentlichen')  # publishes reels only
        if by_hand.may_make_reels(request.user):
            return redirect('beitraege:reels')
        raise PermissionDenied
    own = Beitrag.objects.filter(created_by=request.user).select_related('thema')[:30]
    waiting = []
    submitted = Beitrag.objects.filter(status=Beitrag.STATUS_SUBMITTED).select_related('thema', 'created_by')
    if not approves_all(request.user):  # superusers see only topics they are named for
        submitted = submitted.filter(Q(thema__freigeber=request.user))
    for beitrag in submitted.distinct().order_by('created_at'):
        beitrag.autor_name = person_name(beitrag.created_by)
        waiting.append(beitrag)
    # What I approved and is (or will be) online: to look at it or withdraw it on the phone.
    approved = Beitrag.objects.filter(approved_by=request.user, status__in=[
        Beitrag.STATUS_APPROVED, Beitrag.STATUS_PUBLISHING, Beitrag.STATUS_PUBLISHED,
        Beitrag.STATUS_PARTIAL, Beitrag.STATUS_FAILED, Beitrag.STATUS_BY_HAND,
    ]).select_related('thema').order_by('-approved_at')[:20]
    return render(request, 'beitraege/meine.html', {
        'title': _('My posts'),
        'own': own,
        'waiting': waiting,
        'approved': approved,
        'may_write': request.user.has_perm('beitraege.add_beitrag'),
    })


@login_required
def eingereicht(request, pk):
    beitrag = get_object_or_404(Beitrag, pk=pk)
    if beitrag.created_by_id != request.user.pk and not beitrag.may_approve(request.user):
        raise PermissionDenied
    return render(request, 'beitraege/eingereicht.html', {
        'beitrag': beitrag, 'title': _('Post submitted'),
        'may_approve': beitrag.may_approve(request.user),
    })


@login_required
@require_http_methods(['GET', 'POST'])
def bearbeiten(request, pk):
    beitrag = get_object_or_404(Beitrag.objects.select_related('thema'), pk=pk)
    return _edit_page(request, beitrag, request.user)


@require_http_methods(['GET', 'POST'])
def freigabe_bearbeiten(request, token):
    """The approver corrects the post from the link in the mail (no login)."""
    beitrag, user = _from_token_or_404(token)
    if not beitrag.may_approve(user):
        raise PermissionDenied
    return _edit_page(request, beitrag, user, token=token)


def _edit_page(request, beitrag, user, token=None):
    if not beitrag.may_edit(user):
        raise PermissionDenied
    is_approver = beitrag.may_approve(user)
    fotos = list(beitrag.fotos.all())
    ziele = in_platform_order(beitrag.ziele.all())
    initial = {
        'thema': beitrag.thema, 'titel': beitrag.titel, 'text': beitrag.text, 'link': beitrag.link,
        'einwilligung': beitrag.einwilligung, 'publish_at': beitrag.publish_at,
        'plattformen': [z.plattform for z in ziele if z.aktiv],
    }
    open_draft = beitrag.status in (Beitrag.STATUS_DRAFT, Beitrag.STATUS_REJECTED)
    keep_draft = open_draft and request.POST.get('aktion') == 'entwurf'
    form = BeitragForm(request.POST or None, request.FILES or None, initial=initial,
                       existing_photos=len(fotos), draft=keep_draft)
    if request.method == 'POST' and form.is_valid():
        data = form.cleaned_data
        remove = {f.pk for f in fotos if request.POST.get(f'entfernen_{f.pk}')}
        kept = [f for f in fotos if f.pk not in remove]
        if len(kept) + len(data['fotos']) > Beitrag.MAX_PHOTOS:
            form.add_error('fotos', _('At most %(max)s photos.') % {'max': Beitrag.MAX_PHOTOS})
        elif (kept or data['fotos']) and not data['einwilligung'] and not keep_draft:
            form.add_error('einwilligung', _('Confirm the consent before sending photos.'))
        else:
            # The multi-file field always counts as changed; new photos are checked themselves.
            changed = bool(set(form.changed_data) - {'fotos'} or remove or data['fotos'])
            with transaction.atomic():
                for field in ('thema', 'titel', 'text', 'einwilligung', 'publish_at'):
                    setattr(beitrag, field, data[field])
                beitrag.link = data['link'] or ''
                beitrag.save()
                BeitragFoto.objects.filter(beitrag=beitrag, pk__in=remove).delete()
                for foto in kept:
                    value = request.POST.get(f'fokus_{foto.pk}')
                    if value is not None and value.isdigit() and int(value) != foto.fokus_y:
                        foto.fokus_y = max(0, min(100, int(value)))
                        foto.save(update_fields=['fokus_y'])
                        changed = True
                start = max([f.position for f in kept], default=-1) + 1
                for offset, upload in enumerate(data['fotos']):
                    BeitragFoto.objects.create(beitrag=beitrag, bild=upload, position=start + offset)
                if is_approver:
                    for ziel in beitrag.ziele.all():
                        text = request.POST.get(f'text_{ziel.plattform}')
                        if text is not None and text.strip() != ziel.text.strip():
                            ziel.text = text.strip()
                            workflow.mark_edited(ziel)
                            ziel.save()
                            changed = True
                workflow.ensure_ziele(beitrag, platforms=data['plattformen'] or None)
                resubmit = open_draft and not keep_draft
                if resubmit:
                    workflow.submit(beitrag)
            if keep_draft:
                messages.success(request, _('Saved as a draft. Tap it below to go on.'))
                return redirect('beitraege:meine')
            if resubmit and not is_approver:
                return redirect('beitraege:eingereicht', pk=beitrag.pk)
            if changed and is_approver and beitrag.created_by_id != user.pk:
                from .notify import tell_author_changed
                tell_author_changed(beitrag, user)
            check = (redirect('beitraege:freigabe', token=token) if token
                     else redirect('beitraege:pruefen', pk=beitrag.pk))
            if is_approver and request.POST.get('aktion') == 'freigeben':
                try:
                    workflow.approve(beitrag, user)
                except ValidationError as exc:
                    messages.error(request, '; '.join(exc.messages))
                    return check
                messages.success(request, _('Saved and approved.') if beitrag.publish_at
                                 else _('Saved and approved; the post is being published now.'))
            else:
                messages.success(request, _('Saved.'))
            return check
    return render(request, 'beitraege/bearbeiten.html', {
        'title': _('Edit post'),
        'beitrag': beitrag,
        'form': form,
        'fotos': previews(fotos),
        'crop_choices': CROP_CHOICES,
        'ziele': ziele if is_approver else [],
        'resubmit': open_draft,
        'may_delete': beitrag.may_delete(user),
        'is_approver': is_approver,
        'token': token,
        'back_url': (reverse('beitraege:freigabe', args=[token]) if token
                     else reverse('beitraege:pruefen', args=[beitrag.pk])),
    })


@login_required
@require_http_methods(['GET', 'POST'])
def loeschen(request, pk):
    """The author drops a post that is not approved yet (asks first)."""
    beitrag = get_object_or_404(Beitrag.objects.select_related('thema'), pk=pk)
    if not beitrag.may_delete(request.user):
        raise PermissionDenied
    if request.method == 'POST':
        titel = beitrag.titel
        beitrag.delete()
        messages.success(request, _('"%(titel)s" has been deleted.') % {'titel': titel})
        return redirect('beitraege:meine')
    return render(request, 'beitraege/loeschen.html', {'beitrag': beitrag, 'title': _('Delete post')})


@login_required
@require_http_methods(['GET', 'POST'])
def pruefen(request, pk):
    beitrag = get_object_or_404(Beitrag.objects.select_related('thema'), pk=pk)
    return _check_page(request, beitrag, request.user)


@require_http_methods(['GET', 'POST'])
def freigabe(request, token):
    from .notify import from_token

    beitrag, user = from_token(token)
    if beitrag is None:
        return render(request, 'beitraege/pruefen.html', {
            'state': 'invalid', 'title': _('Invalid or expired link'),
            'message': _('This link is invalid or has expired. Open the post in OK-Tools instead.'),
        }, status=400)
    return _check_page(request, beitrag, user, token=token)


def _from_token_or_404(token):
    from .notify import from_token

    beitrag, user = from_token(token)
    if beitrag is None:
        raise Http404()
    return beitrag, user


@login_required
@require_http_methods(['GET', 'POST'])
def zurueckziehen(request, pk):
    beitrag = get_object_or_404(Beitrag.objects.select_related('thema'), pk=pk)
    return _withdraw_page(request, beitrag, request.user)


@require_http_methods(['GET', 'POST'])
def freigabe_zurueckziehen(request, token):
    beitrag, user = _from_token_or_404(token)
    return _withdraw_page(request, beitrag, user, token=token)


def _withdraw_page(request, beitrag, user, token=None):
    """Take a published post off the platforms again (asks first)."""
    if not beitrag.may_withdraw(user):
        raise PermissionDenied
    published = in_platform_order(beitrag.ziele.filter(status=BeitragZiel.STATUS_PUBLISHED))
    back = (reverse('beitraege:freigabe', args=[token]) if token
            else reverse('beitraege:pruefen', args=[beitrag.pk]))
    if request.method == 'POST':
        chosen = [z.plattform for z in published if request.POST.get(f'p_{z.plattform}')]
        if not chosen:
            messages.error(request, _('Choose at least one platform.'))
            return redirect(request.path)
        workflow.withdraw(beitrag, user, platforms=chosen)
        ziele = in_platform_order(beitrag.ziele.filter(plattform__in=chosen))
        done = [z.get_plattform_display() for z in ziele if z.status == BeitragZiel.STATUS_WITHDRAWN]
        if done:
            from .notify import tell_author_withdrawn
            tell_author_withdrawn(beitrag, user, done)
            messages.success(request, _('Withdrawn from: %(platforms)s.') % {'platforms': ', '.join(done)})
        by_hand = [z.get_plattform_display() for z in published
                   if z.plattform in chosen and z.published_by_hand]
        if by_hand:
            messages.warning(request, _('Please delete the post yourself in the app: %(platforms)s.') % {
                'platforms': ', '.join(by_hand)})
        for ziel in ziele:
            if ziel.status != BeitragZiel.STATUS_WITHDRAWN:
                messages.error(request, f'{ziel.get_plattform_display()}: {ziel.error}')
        return redirect(back)
    return render(request, 'beitraege/zurueckziehen.html', {
        'beitrag': beitrag, 'ziele': published, 'back_url': back,
        'title': _('Withdraw post'),
    })


def _check_page(request, beitrag, user, token=None):
    may_edit = beitrag.may_edit(user)
    context = {
        'beitrag': beitrag,
        'ziele': in_platform_order(beitrag.ziele.filter(aktiv=True)),
        'autor': person_name(beitrag.created_by),
        'fotos': previews(beitrag.fotos.all()),
        'mastodon_photos': BeitragsConfig.get_config().mastodon_max_photos,
        'may_edit': may_edit,
        'edit_url': ((reverse('beitraege:freigabe_bearbeiten', args=[token]) if token
                      else reverse('beitraege:bearbeiten', args=[beitrag.pk])) if may_edit else ''),
        'withdraw_url': ((reverse('beitraege:freigabe_zurueckziehen', args=[token]) if token
                          else reverse('beitraege:zurueckziehen', args=[beitrag.pk]))
                         if beitrag.may_withdraw(user) else ''),
        'may_unapprove': beitrag.may_unapprove(user),
    }
    if not beitrag.may_approve(user):
        # The author may look at the own post (status, links), not approve it.
        if beitrag.created_by_id is None or beitrag.created_by_id != getattr(user, 'pk', None):
            raise PermissionDenied
        context.update(state='view', title=beitrag.get_status_display(),
                       message=beitrag.rejection_note if beitrag.status == Beitrag.STATUS_REJECTED else '')
        return render(request, 'beitraege/pruefen.html', context)
    context.update(problems=workflow.problems(beitrag), approver=user)
    open_states = Beitrag.EDITABLE
    if request.method == 'POST' and request.POST.get('aktion') == 'zurueckhalten':
        if workflow.unapprove(beitrag, user):
            messages.success(request, _('The approval is taken back; the post is not published.'))
        else:
            messages.error(request, _('Too late: the post is already being published.'))
        return redirect(request.path)
    if request.method == 'POST' and beitrag.status in open_states:
        if request.POST.get('aktion') == 'ablehnen':
            workflow.reject(beitrag, user, request.POST.get('grund', '').strip())
            context.update(state='done', title=_('Sent back'),
                           message=_('The author has been told.'), may_edit=False, edit_url='')
            return render(request, 'beitraege/pruefen.html', context)
        try:
            workflow.approve(beitrag, user)
        except ValidationError as exc:
            context.update(state='error', title=_('The post cannot be approved'),
                           message='; '.join(exc.messages))
            return render(request, 'beitraege/pruefen.html', context, status=400)
        context.update(state='done', may_edit=False, edit_url='', withdraw_url='',
                       may_unapprove=beitrag.may_unapprove(user), title=_('Approved'), message=(
            _('The post is being published now.') if beitrag.publish_at is None
            else _('The post is published at its time.')))
        return render(request, 'beitraege/pruefen.html', context)
    if beitrag.status not in open_states:
        context.update(state='done', title=_('Nothing to do'),
                       message=_('This post is already %(status)s.') % {
                           'status': beitrag.get_status_display().lower()})
        return render(request, 'beitraege/pruefen.html', context)
    context.update(state='confirm', title=_('Check the post'))
    return render(request, 'beitraege/pruefen.html', context)


# ---------------------------------------------------------------------------
# Publishing by hand
# ---------------------------------------------------------------------------

@login_required
def veroeffentlichen(request):
    """What somebody has to publish on Instagram or Facebook with the phone."""
    if not by_hand.may_publish(request.user):
        raise PermissionDenied
    today = timezone.localdate()
    cards = by_hand.cards(request.user)
    return render(request, 'beitraege/veroeffentlichen.html', {
        'title': _('Publish'),
        'today': today,
        'due': [c for c in cards if c.is_open and c.day <= today],
        'coming': [c for c in cards if c.is_open and c.day > today],
        'done': [c for c in reversed(cards) if not c.is_open],
        'switched_on': by_hand.is_switched_on(),
    })


def _reel_or_404(user, pk):
    if not by_hand.may_post_reels(user):
        raise PermissionDenied
    from tools.models import ReelPost

    return get_object_or_404(ReelPost.objects.select_related('license'), pk=pk)


@login_required
@require_http_methods(['GET', 'POST'])
def von_hand(request, art, pk, plattform):
    """One reel or post on one platform: share it, then mark it."""
    reel = ziel = None
    if art == by_hand.REEL:
        reel = _reel_or_404(request.user, pk)
        channels = by_hand.reel_channels(reel)
    elif art == by_hand.POST:
        beitrag = get_object_or_404(Beitrag.objects.select_related('thema'), pk=pk)
        if not beitrag.may_approve(request.user):
            raise PermissionDenied
        ziel = beitrag.ziele.filter(plattform=plattform).first()
        channels = by_hand.post_channels(beitrag)
    else:
        raise Http404()
    channel = next((c for c in channels if c.platform == plattform), None)
    if channel is None:
        raise Http404()
    is_open = channel.state == by_hand.OPEN
    if request.method == 'GET' and request.GET.get('stand'):
        return JsonResponse({'open': is_open})
    if request.method == 'POST':
        return _hand_action(request, channel, reel, ziel)

    if reel:
        title = getattr(reel.license, 'title', '') or reel.filename
        files = [{'url': reverse('beitraege:reel_datei', args=[reel.pk]), 'name': reel.filename,
                  'type': 'video/mp4'}]
        images_ = [reverse('beitraege:reel_bild', args=[reel.pk])]
        text = ready_reel_text(reel) if is_open else ''
    else:
        title = beitrag.titel
        variant = 'instagram' if plattform == PLATFORM_INSTAGRAM else 'web'
        images_ = [preview_url(f, variant) for f in beitrag.fotos.all()]
        files = [{'url': url, 'name': f'foto-{number}.jpg', 'type': 'image/jpeg'}
                 for number, url in enumerate(images_, start=1)]
        text = ziel.text
    along = by_hand.serves_facebook(plattform) and any(
        c.platform != plattform and c.state == by_hand.OPEN for c in channels)
    return render(request, 'beitraege/von_hand.html', {
        'along': along,
        'title': title, 'channel': channel, 'is_open': is_open, 'reel': reel, 'images': images_,
        'text': text, 'collaborators': reel.collaborator_list() if reel else [],
        'others': [c for c in channels if c.platform != plattform],
        'max_length': INSTAGRAM_CAPTION_MAX if plattform == PLATFORM_INSTAGRAM else None,
        'config': {'files': files, 'platform': plattform, 'state': f'{request.path}?stand=1'},
    })


def ready_reel_text(reel) -> str:
    from tools.reel_posts import ready_caption

    return ready_caption(reel)


def _hand_action(request, channel, reel, ziel):
    """Keep the text, mark as published or not needed, or take the mark back."""
    aktion = request.POST.get('aktion')
    is_open = channel.state == by_hand.OPEN
    text = request.POST.get('text')
    if text is not None and is_open:
        text = text.replace('\r\n', '\n').strip()
        if reel and text != ready_reel_text(reel):
            reel.caption = text[:reel.CAPTION_MAX_LENGTH]
            reel.save(update_fields=['caption', 'updated_at'])
        elif ziel and text != ziel.text.strip():
            ziel.text = text
            workflow.mark_edited(ziel)
            ziel.save(update_fields=['text', 'text_bearbeitet'])
    if aktion == 'text':
        return JsonResponse({'open': is_open})
    states = {'veroeffentlicht': by_hand.PUBLISHED, 'nicht-noetig': by_hand.SKIPPED}
    if aktion == 'zurueck':
        if reel:
            by_hand.unmark_reel(reel, channel.platform)
        else:
            by_hand.unmark_post(ziel)
        messages.success(request, _('The mark is taken back; it waits again.'))
        return redirect(request.path)
    if aktion not in states:
        raise Http404()
    link = request.POST.get('link', '').strip()
    try:
        if link:
            URLValidator(schemes=['http', 'https'])(link)
            BeitragZiel._meta.get_field('permalink').run_validators(link)
    except ValidationError:
        messages.error(request, _('This is no web address. Leave the field empty or paste the link again.'))
        return redirect(request.path)
    both = aktion == 'veroeffentlicht' and by_hand.serves_facebook(channel.platform)
    try:
        if reel:
            by_hand.mark_reel(reel, channel.platform, request.user, states[aktion], link)
        else:
            by_hand.mark_post(ziel, request.user, states[aktion], link)
    except ValidationError as exc:
        messages.error(request, '; '.join(exc.messages))
        return redirect(request.path)
    messages.success(request, _('Marked as published on Instagram and Facebook.') if both
                     else _('Marked as published on %(platform)s.') % {'platform': channel.label}
                     if aktion == 'veroeffentlicht'
                     else _('%(platform)s is left out.') % {'platform': channel.label})
    return redirect('beitraege:veroeffentlichen')


@login_required
def reel_datei(request, pk):
    """The finished reel for the share sheet of the phone."""
    from tools.models import ToolsConfig
    from tools.views import _serve_file_with_range

    reel = _reel_or_404(request.user, pk)
    path = ToolsConfig.get_config().resolve_reel_output_file(reel.filename)
    if path is None:
        raise Http404()
    response = _serve_file_with_range(request, path, as_attachment=bool(request.GET.get('speichern')))
    response['Cache-Control'] = 'private, no-store'
    return response


@login_required
def reel_bild(request, pk):
    """The cover frame of a reel, cut once."""
    from tools.models import ToolsConfig
    from tools.reel_posts import cover_frame

    reel = _reel_or_404(request.user, pk)
    path = ToolsConfig.get_config().resolve_reel_output_file(reel.filename)
    if path is None:
        raise Http404()
    cache = Path(settings.MEDIA_ROOT) / '.beitraege' / 'cache'
    target = cache / f'reel-{reel.pk}-{reel.thumb_offset_ms}-{int(path.stat().st_mtime)}.jpg'
    if not target.exists():
        frame = cover_frame(reel)
        if not frame:
            raise Http404()
        cache.mkdir(parents=True, exist_ok=True)
        for old in cache.glob(f'reel-{reel.pk}-*.jpg'):
            old.unlink(missing_ok=True)
        target.write_bytes(frame)
    response = FileResponse(target.open('rb'), content_type='image/jpeg')
    response['Cache-Control'] = 'private, max-age=3600'
    return response


def foto(request, token, variant):
    """A JPEG rendition of a photo, made once and kept out of the public media."""
    if variant not in images.VARIANTS:
        raise Http404()
    photo = BeitragFoto.objects.select_related('beitrag').filter(token=token).first()
    if photo is None:
        raise Http404()
    if photo.beitrag.status not in Beitrag.PHOTOS_PUBLIC and not preview_allowed(photo, request.GET.get('s')):
        raise Http404()
    cache = Path(settings.MEDIA_ROOT) / '.beitraege' / 'cache'
    target = cache / f'{photo.token}-{variant}-{photo.fokus_y}-v{images.RENDITION_VERSION}.jpg'
    if not target.exists():
        cache.mkdir(parents=True, exist_ok=True)
        with photo.bild.open('rb') as handle:
            target.write_bytes(images.rendition(handle, variant, photo.fokus_y))
    response = FileResponse(target.open('rb'), content_type='image/jpeg')
    response['Cache-Control'] = 'private, max-age=3600'
    return response
