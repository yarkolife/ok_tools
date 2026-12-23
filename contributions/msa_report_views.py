"""Admin page for the monthly report to the media authority."""

from . import msa_report
from datetime import timedelta
from django import forms
from django.core.exceptions import PermissionDenied
from django.http import HttpResponse
from django.template.response import TemplateResponse
from django.utils import timezone
from django.utils.dates import MONTHS
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy
from registration.models import MediaAuthority
from registration.models import OrganizationConfig
from registration.organization_config import get_organization_name


XLSX = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'


def can_use_msa_report(user) -> bool:
    """Staff who may see the contributions may use the page."""
    return user.is_active and user.is_staff and user.has_perm('contributions.view_contribution')


class ReportForm(forms.Form):
    """Month and channel of the report."""

    monat = forms.TypedChoiceField(label=gettext_lazy('Month'), coerce=int, choices=list(MONTHS.items()))
    jahr = forms.IntegerField(label=gettext_lazy('Year'), min_value=2000, max_value=2100)
    ok = forms.ModelChoiceField(
        label=gettext_lazy('Media Authority'), queryset=MediaAuthority.objects.order_by('name'), empty_label=None)
    untertitel = forms.BooleanField(label=gettext_lazy('Append subtitles to the title'), required=False)


class ExportForm(ReportForm):
    """The report as checked by the staff."""

    nutzer_gesamt = forms.IntegerField(min_value=0, required=False)
    nutzer_neu = forms.IntegerField(min_value=0, required=False)


def _defaults() -> dict:
    year, month = msa_report.previous_month(timezone.localdate())
    config = OrganizationConfig.objects.first()
    authority = getattr(config, 'media_authority', None) or MediaAuthority.objects.order_by('name').first()
    return {'monat': month, 'jahr': year, 'ok': authority.pk if authority else None}


def msa_report_view(request, admin_site):
    """Show the premieres of a month; export the chosen ones on POST."""
    if not can_use_msa_report(request.user):
        raise PermissionDenied

    if request.method == 'POST':
        form = ExportForm(request.POST)
    else:
        form = ReportForm({**_defaults(), **request.GET.dict()})

    context = {**admin_site.each_context(request), 'title': _('Report to the MSA'), 'form': form}
    if not form.is_valid():
        return TemplateResponse(request, 'admin/contributions/msa_report.html', context, status=400)

    data = form.cleaned_data
    year, month, authority = data['jahr'], data['monat'], data['ok']
    rows = msa_report.collect_rows(year, month, authority, with_subtitle=data['untertitel'])

    if request.method == 'POST':
        chosen = set(request.POST.getlist('sendung'))
        content = msa_report.build_workbook(
            [row for row in rows if str(row.contribution_id) in chosen],
            year, month, get_organization_name(), data['nutzer_gesamt'], data['nutzer_neu'])
        response = HttpResponse(content, content_type=XLSX)
        response['Content-Disposition'] = f'attachment; filename="MSA-Abfrage_{year}-{month:02d}.xlsx"'
        return response

    # Material of global producers is not made in the channel and not reported.
    chosen = [row for row in rows if not row.global_producer]
    total, new = msa_report.user_counts(year, month, authority)
    context.update({
        'rows': rows,
        'chosen': len(chosen),
        'duration': sum((row.duration for row in chosen), timedelta()),
        'users_total': total,
        'users_new': new,
        'manual': sum(not row.infoblock for row in chosen),
    })
    return TemplateResponse(request, 'admin/contributions/msa_report.html', context)
