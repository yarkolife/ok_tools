"""Reel Studio: the start page, the page of one reel and its requests.

Addresses carry the number of the license, because that is the broadcast.
"""

from .library_api import LibraryAPIView
from .models import Reel
from .models import ReelPost
from .models import ReelPreparation
from .models import ToolsConfig
from .reel_posts import hook_is_missing
from .services import okmq_reel
from .services import reel_parts
from .services import reel_search
from .services import reel_suggestions
from .services import reels
from .views import _reel_studio_configured
from .views import _serve_file_with_range
from .views import check_tools_enabled
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.mixins import UserPassesTestMixin
from django.core.paginator import Paginator
from django.db import transaction
from django.http import Http404
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.shortcuts import redirect
from django.urls import NoReverseMatch
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.generic import TemplateView
from licenses.models import License
from rest_framework import status
from rest_framework.response import Response
import logging
import threading


logger = logging.getLogger('django')

PER_PAGE = 25


def _license(number: int) -> License:
    return get_object_or_404(License.objects.select_related('profile', 'category'), number=number)


def _name(user) -> str:
    return (user.get_full_name() or str(user)) if user else ''


def file_urls(filename: str) -> dict:
    """Addresses to watch and to download a finished reel."""
    url = reverse('tools:reel_output_stream', args=[filename])
    return {'url': url, 'download': f'{url}?download=1'}


class _StudioPage(LoginRequiredMixin, UserPassesTestMixin, TemplateView):
    def test_func(self):
        """Staff only."""
        return self.request.user.is_staff

    def dispatch(self, request, *args, **kwargs):
        """The pages exist only with a working renderer."""
        check_tools_enabled()
        if not _reel_studio_configured():
            raise Http404(_('Reel Studio is not enabled'))
        return super().dispatch(request, *args, **kwargs)


class ReelListView(_StudioPage):
    """Broadcasts without a reel, drafts, reels in work and finished ones."""

    template_name = 'tools/reel_list.html'
    page_name = 'tools:reel_edit'
    per_page = PER_PAGE

    def get(self, request, *args, **kwargs):
        """Addresses from before 4.111.0 name a video file."""
        video = request.GET.get('video_id', '')
        if video.isdigit():
            from media_files.models import VideoFile
            number = VideoFile.objects.filter(pk=int(video)).values_list('number', flat=True).first()
            if number and License.objects.filter(number=number).exists():
                return redirect(self.page_name, number)
        query = request.GET.get('q', '').strip()
        if query.isdigit() and len(query) < 10 and License.objects.filter(number=int(query)).exists():
            return redirect(self.page_name, int(query))
        return super().get(request, *args, **kwargs)

    def get_context_data(self, **kwargs):
        """Every row is a broadcast; the reel is one part of it."""
        context = super().get_context_data(**kwargs)
        query = self.request.GET.get('q', '').strip()
        context['query'] = query
        if query:
            context['found'] = self.rows(list(
                reels.matching_licenses(query).select_related('profile', 'category')[:self.per_page]))
            return context
        for reel in Reel.objects.filter(render_state=Reel.RENDERING):
            reels.forget_lost(reel)
        known = Reel.objects.select_related('license')
        work = known.filter(render_state=Reel.RENDERING).order_by('render_started_at')
        drafts = known.filter(filename='').exclude(render_state=Reel.RENDERING).order_by('-edited_at', '-pk')
        done = known.exclude(filename='').exclude(render_state=Reel.RENDERING).order_by('-rendered_at', '-pk')
        page = Paginator(done, self.per_page).get_page(self.request.GET.get('page'))
        taken = set(known.values_list('license__number', flat=True))
        wanted = reels.missing_numbers(repeats=True)
        if wanted and not ToolsConfig.get_config().reel_repeats:
            # A repeat somebody asked suggestions for stays in the list.
            kept = {*reels.missing_numbers(repeats=False), *reel_suggestions.ready_numbers(wanted)}
            wanted = [number for number in wanted if number in kept]
        wanted += reel_suggestions.ready_ahead()
        missing = {
            license.number: license for license in License.objects.filter(
                number__in=[number for number in wanted if number not in taken])}
        groups = {
            'missing': list(missing.values()), 'work': [reel.license for reel in work],
            'drafts': [reel.license for reel in drafts], 'done': [reel.license for reel in page]}
        # The day plans are read once for the whole page.
        rows = {row['number']: row for row in self.rows([one for group in groups.values() for one in group])}
        for name, licenses in groups.items():
            context[name] = [rows[license.number] for license in licenses]
        context['missing'].sort(key=lambda row: (row['day'] or timezone.localdate(), row['time']))
        ready = reel_suggestions.ready_numbers([row['number'] for row in context['missing']])
        for row in context['missing']:
            row['ready'] = row['number'] in ready
        context['page'] = page
        context['empty'] = not rows
        return context

    @staticmethod
    def rows(licenses: list) -> list[dict]:
        """What the page shows of some broadcasts."""
        times = reels.broadcasts(licenses)
        known = {reel.license_id: reel for reel in Reel.objects.filter(
            license__in=licenses).select_related('edited_by', 'rendered_by', 'render_by')}
        found = []
        for license in licenses:
            day, start = reels.coming_broadcast(times[license.pk])
            row = {'number': license.number, 'title': license.title, 'day': day, 'time': start, 'state': 'missing'}
            reel = known.get(license.pk) or reels.attach_existing(license)
            if reel:
                state = 'done' if reel.filename else 'draft'
                if reel.render_state == Reel.RENDERING:
                    state = 'work'
                wanted = reel.settings if state == 'draft' else (
                    reel.render_job.get('settings') if state == 'work' else reel.rendered_settings)
                hook = (wanted or {}).get('hook') or {}
                user = {'draft': reel.edited_by, 'work': reel.render_by, 'done': reel.rendered_by}[state]
                row.update({
                    'state': state, 'hook': ' '.join(filter(None, (hook.get('zeile1'), hook.get('zeile2')))),
                    'by': _name(user),
                    'at': {'draft': reel.edited_at, 'work': reel.render_started_at, 'done': reel.rendered_at}[state],
                    'error': reel.render_error if reel.render_state == Reel.FAILED else '',
                    'file': file_urls(reel.filename) if reel.filename else None,
                })
            found.append(row)
        return found


class ReelEditView(_StudioPage):
    """The reel of one broadcast."""

    template_name = 'tools/reel_studio.html'
    list_name = 'tools:reel_studio'
    part_scripts = ('tools/reel_part.js',)

    def get_context_data(self, **kwargs):
        """The page starts with the complete state."""
        context = super().get_context_data(**kwargs)
        license = _license(kwargs['number'])
        # The model for the hooks needs a while; it is loaded while somebody reads.
        threading.Thread(target=okmq_reel.warmup, kwargs={'spoken': reel_suggestions.is_on()}, daemon=True).start()
        context.update({
            'license': license, 'state': state_of(reels.reel_of(license)),
            'list_url': reverse(self.list_name), 'part_scripts': self.part_scripts,
            'fields': [
                ('title', _('Title')), ('author', _('Author')), ('show', _('Show (kicker, optional)')),
                ('day', _('TV day')), ('time', _('TV time')), ('description', _('Description'))],
            'strip': range(reel_parts.STRIP_FRAMES), 'steps': [('-5', '−5 s'), ('-1', '−1 s'), ('1', '+1 s'), ('5', '+5 s')],
            'hook_types': [
                ('frage', _('Question')), ('intrige', _('Curiosity')), ('kontrast', _('Contrast')), ('naehe', _('Local ties')),
                ('emotion', _('Emotion')), ('sachlich', _('Factual (editorial)'))],
        })
        return context


def _videos(license) -> list[dict]:
    found = []
    for video in reels.full_videos(license):
        try:
            stream = reverse('admin:media_files_videofile_stream', args=[video.pk])
        except NoReverseMatch:
            stream = ''
        found.append({
            'id': video.pk, 'name': video.filename, 'place': video.storage_location.name,
            'seconds': round(reels.seconds_of(video), 2) or None,
            'stream': stream if video.is_browser_compatible else ''})
    return found


def _version(filename, at, user, hook) -> dict:
    return {'at': at.isoformat() if at else '', 'by': _name(user), **file_urls(filename),
            'hook': ' '.join(filter(None, ((hook or {}).get('zeile1'), (hook or {}).get('zeile2'))))}


def state_of(reel: Reel) -> dict:
    """Everything the page shows."""
    license, post = reel.license, reels.post_of(reel)
    settings = reels.clean_settings(reel.settings)
    done = previous = None
    if reel.filename:
        known = reel.rendered_settings
        done = {
            **_version(reel.filename, reel.rendered_at, reel.rendered_by, (known or {}).get('hook')),
            'name': reel.filename, 'known': known is not None,
            'changed': bool(reel.revision) and known is not None and reels.clean_settings(known) != settings}
        if reel.previous:
            user = type(reel)._meta.get_field('rendered_by').related_model.objects.filter(
                pk=reel.previous.get('by')).first()
            previous = {
                **_version(reel.previous['filename'], None, user, (reel.previous.get('settings') or {}).get('hook')),
                'at': reel.previous.get('at', ''), 'until': reel.previous_until.isoformat()}
    return {
        'license': reels.license_texts(license), 'videos': _videos(license), 'cuts': reels.can_cut(),
        'settings': settings, 'revision': reel.revision, 'saved': bool(reel.pk),
        'edited': {'at': reel.edited_at.isoformat() if reel.edited_at else '', 'by': _name(reel.edited_by)},
        'hooks': reel.hooks, 'hooksType': reel.hooks_type, 'hooksRunning': bool(reel.hooks_token), 'hooksError': reel.hooks_error,
        'hooksListen': reel_suggestions.is_on(),
        'rendering': reel.render_state == Reel.RENDERING, 'renderBy': _name(reel.render_by),
        'renderError': reel.render_error if reel.render_state == Reel.FAILED else '',
        'done': done, 'previous': previous, 'suggestions': reel_suggestions.state_of(license),
        'post': {
            'status': post.status, 'label': str(post.get_status_display()),
            'published': post.status == ReelPost.STATUS_PUBLISHED,
            'noHook': hook_is_missing(post, (reel.rendered_settings or {}).get('hook')),
            'url': reverse('admin:tools_reelpost_change', args=[post.pk]),
        } if post and ToolsConfig.get_config().is_instagram_switched_on() else None,
    }


class _ReelAPIView(LibraryAPIView):
    """Requests about the reel of one broadcast."""

    def initial(self, request, *args, **kwargs):
        """Load the broadcast named in the address."""
        super().initial(request, *args, **kwargs)
        if not _reel_studio_configured():
            raise Http404
        self.license = _license(kwargs['number'])

    def handle_exception(self, exc):
        """Reasons the staff can act on are shown as they are."""
        if isinstance(exc, (reels.ReelError, reel_parts.PartError)):
            return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return super().handle_exception(exc)

    def refuse_old(self, request, reel: Reel):
        """The answer for a page that did not see the last change, or None."""
        if request.data.get('revision') == reel.revision:
            return None
        return Response({'code': 'changed', 'error': _(
            '{name} has changed this reel in the meantime. Please reload the page.').format(
                name=_name(reel.edited_by) or _('Somebody else'))}, status=status.HTTP_409_CONFLICT)

    def answer(self):
        """The new state."""
        return Response(state_of(reels.reel_of(self.license)))


class _ReelVideoView(_ReelAPIView):
    """Pictures of a video of the broadcast."""

    def video(self, given):
        """The video file with this number."""
        video = next((one for one in reels.full_videos(self.license) if str(one.pk) == str(given)), None)
        if video is None:
            raise Http404
        return video

    def second(self, video, given) -> float:
        """Start of a part inside the video."""
        try:
            second = float(given)
        except (TypeError, ValueError):
            raise Http404
        if not 0 <= second < (reels.seconds_of(video) or 86400):
            raise reels.ReelError(_('The start lies behind the end of the video.'))
        return round(second, 2)


class ReelStripView(_ReelVideoView):
    """Small frames of the whole video."""

    def get(self, request, number):
        """One frame; the page asks for one after the other."""
        video, frame = self.video(request.GET.get('video')), request.GET.get('frame', '')
        if not frame.isdecimal() or int(frame) >= reel_parts.STRIP_FRAMES or not video.duration:
            raise Http404
        response = HttpResponse(
            reel_parts.strip_frame(video.full_path, reels.seconds_of(video), int(frame)), content_type='image/jpeg')
        response['Cache-Control'] = 'private, max-age=3600'
        return response


class ReelPartView(_ReelVideoView):
    """The 15 seconds: a small copy to watch, its shots and where the frame is."""

    def post(self, request, number):
        """Prepared at once, not in the queue behind long films."""
        video = self.video(request.data.get('video'))
        return Response(reel_parts.part_of(video.full_path, self.second(video, request.data.get('second')))[1])

    def get(self, request, number):
        """The small copy itself."""
        video = self.video(request.GET.get('video'))
        file = reel_parts.part_of(video.full_path, self.second(video, request.GET.get('second')))[0]
        return _serve_file_with_range(request, file)     # Safari plays nothing without ranges


class ReelSuggestionsView(_ReelAPIView):
    """Parts and hooks prepared at night, or at once by day."""

    def get(self, request, number):
        """The picture of one card."""
        found = ReelPreparation.objects.filter(license=self.license).values_list('parts', flat=True).first() or []
        place = request.GET.get('part', '')
        if not place.isdecimal() or int(place) >= len(found):
            raise Http404
        response = HttpResponse(reel_search.picture_of(found[int(place)]), content_type='image/jpeg')
        response['Cache-Control'] = 'private, max-age=3600'
        return response

    def post(self, request, number):
        """Find the parts in a replaced video, or ask for new suggestions."""
        if request.data.get('action') == 'fit':
            reel_suggestions.fit(self.license)
        elif reel_suggestions.is_on():
            reel_suggestions.ask_for(self.license, at_once=request.data.get('action') == 'now', made=str(request.data.get('made') or ''))
        return self.answer()


class ReelStateView(_ReelAPIView):
    """Read and save the draft."""

    def get(self, request, number):
        """The page asks while something is running."""
        return self.answer()

    def post(self, request, number):
        """Keep the settings."""
        settings = reels.clean_settings(request.data.get('settings'))
        with transaction.atomic():
            Reel.objects.get_or_create(license=self.license)
            reel = Reel.objects.select_for_update().get(license=self.license)
            refused = self.refuse_old(request, reel)
            if refused:
                return refused
            Reel.objects.filter(pk=reel.pk).update(
                settings=settings, revision=reel.revision + 1, edited_by=request.user, edited_at=timezone.now())
        return Response({
            'revision': reel.revision + 1,
            'changed': bool(reel.rendered_settings) and reels.clean_settings(reel.rendered_settings) != settings})


class ReelActionView(_ReelAPIView):
    """Everything started with a button."""

    action = None

    def post(self, request, number):
        """Work with exactly what the page shows."""
        reel = reels.reel_of(self.license)
        refused = self.refuse_old(request, reel)
        if refused:
            return refused
        if not reel.pk:
            reel.save()
        if self.action == 'hooks':
            reels.start_hooks(reel)
        elif self.action == 'render':
            reels.start_render(reel, request.user)
        elif self.action == 'restore':
            reels.restore_previous(reel, request.user)
        elif self.action == 'discard':
            reels.discard_draft(reel)
        return self.answer()
