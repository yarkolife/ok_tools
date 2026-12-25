"""The page with all background jobs and its buttons."""

from .library_api import LibraryAPIView
from .services import jobs
from .views import _reel_studio_configured
from .views import check_tools_enabled
from django.contrib.auth.mixins import LoginRequiredMixin
from django.contrib.auth.mixins import UserPassesTestMixin
from django.urls import reverse
from django.views.generic import RedirectView
from django.views.generic import TemplateView
from rest_framework import status
from rest_framework.response import Response


class JobsView(LoginRequiredMixin, UserPassesTestMixin, TemplateView):
    """What the server is doing, what went wrong and what is finished."""

    template_name = 'tools/jobs.html'

    def test_func(self):
        """Staff only."""
        return self.request.user.is_staff

    def dispatch(self, request, *args, **kwargs):
        """The page belongs to the tools."""
        check_tools_enabled()
        return super().dispatch(request, *args, **kwargs)

    def get_template_names(self):
        """The page asks for its rows alone to stay up to date."""
        return ['tools/jobs_rows.html' if 'part' in self.request.GET else self.template_name]

    def get_context_data(self, **kwargs):
        """The three parts, filtered as the address says."""
        context = super().get_context_data(**kwargs)
        asked = self.request.GET
        group = asked.get('kind', '')
        group = group if group in jobs.GROUPS else ''
        page = int(asked['page']) if asked.get('page', '').isdigit() else 1
        page = min(max(page, 1), 50)
        chosen = {'mine': asked.get('mine') == '1', 'group': group, 'words': asked.get('q', '').strip()[:100]}
        work = jobs.find(jobs.OPEN, self.request.user, **chosen)
        done = jobs.find(jobs.READY, self.request.user, most=page * jobs.PER_PAGE + 1, **chosen)
        keep = asked.copy()
        for name in ('page', 'part'):
            keep.pop(name, None)
        context.update({
            **chosen, 'work': work, 'attention': jobs.find(jobs.ATTENTION, self.request.user, **chosen),
            'done': done[(page - 1) * jobs.PER_PAGE:page * jobs.PER_PAGE], 'page_number': page,
            'has_more': len(done) > page * jobs.PER_PAGE, 'address': keep.urlencode(),
            'groups': [one for one in jobs.GROUPS.items() if one[0] != 'reel' or _reel_studio_configured()],
            'done_days': jobs.DONE_DAYS, 'filtered': any(chosen.values())})
        return context


class OldListView(LoginRequiredMixin, UserPassesTestMixin, RedirectView):
    """Addresses of the lists this page replaced in 4.113.0."""

    kind = ''

    def test_func(self):
        """Staff only."""
        return self.request.user.is_staff

    def get_redirect_url(self, *args, **kwargs):
        """The same jobs on the new page."""
        return f"{reverse('tools:jobs')}?kind={self.kind}"


class JobActionView(LibraryAPIView):
    """Repeat, cancel or settle one job."""

    action = None

    def post(self, request, key):
        """Answer with a sentence for the page."""
        try:
            return Response({'message': self.action(key, request.user)})
        except jobs.JobError as error:
            return Response({'error': str(error)}, status=status.HTTP_409_CONFLICT)
