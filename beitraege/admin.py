"""Admin of posts, topics and the post configuration."""

from . import workflow
from .models import MODE_AUTO
from .models import PLATFORM_ORDER
from .models import Beitrag
from .models import BeitragFoto
from .models import BeitragZiel
from .models import BeitragsConfig
from .models import Thema
from .models import in_platform_order
from .models import person_name
from django import forms
from django.contrib import admin
from django.contrib.admin.widgets import FilteredSelectMultiple
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.core.exceptions import ValidationError
from django.shortcuts import redirect
from django.urls import path
from django.urls import reverse
from django.utils.html import format_html
from django.utils.translation import gettext_lazy as _
from django.utils.translation import pgettext
from ok_tools.admin_base import ModelAdmin
from ok_tools.admin_base import TabularInline
from ok_tools.admin_secrets import SecretFieldsMixin


WRITERS_GROUP = 'Posts schreiben'


def writers_group():
    """The group whose members may write posts (it carries ``add_beitrag``)."""
    from django.contrib.auth.models import Group
    from django.contrib.auth.models import Permission

    group, _created = Group.objects.get_or_create(name=WRITERS_GROUP)
    group.permissions.add(Permission.objects.get(content_type__app_label='beitraege',
                                                 codename='add_beitrag'))
    return group


def staff_choices(also=None):
    """Active staff sorted by name, plus the users in ``also`` (chosen earlier)."""
    from django.contrib.auth import get_user_model
    from django.db.models import Q

    wanted = Q(is_staff=True, is_active=True)
    if also is not None:
        wanted |= Q(pk__in=also.values('pk'))
    return (get_user_model().objects.filter(wanted).select_related('profile').distinct()
            .order_by('profile__last_name', 'profile__first_name', 'email'))


def approver_label(user) -> str:
    """"First Last (mail)" for the staff pickers."""
    name = person_name(user)
    return f'{name} ({user.email})' if user.email and name != user.email else name


class BeitragsConfigForm(forms.ModelForm):
    """The configuration plus the people who may write posts."""

    autoren = forms.ModelMultipleChoiceField(
        queryset=None, required=False, label=_('Authors'),
        widget=FilteredSelectMultiple(_('Authors'), is_stacked=False),
    )

    class Meta:
        model = BeitragsConfig
        fields = '__all__'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        members = writers_group().user_set.all()
        field = self.fields['autoren']
        field.queryset = staff_choices(also=members)
        field.label_from_instance = approver_label
        field.help_text = _('May write posts on the phone and by mail (group "%(group)s"). Superusers '
                            'and people who have the right "Can add Post" otherwise may write too.') % {
            'group': WRITERS_GROUP}
        field.initial = list(members.values_list('pk', flat=True))

    def save_writers(self):
        writers_group().user_set.set(self.cleaned_data['autoren'])


@admin.register(BeitragsConfig)
class BeitragsConfigAdmin(SecretFieldsMixin, ModelAdmin):
    """Channels for posts; Instagram and Facebook use the Tools credentials."""

    form = BeitragsConfigForm
    secret_fields = ('wordpress_app_password', 'imap_password', 'mastodon_token')
    fieldsets = (
        (_('Who may write'), {'fields': ('autoren',)}),
        (_('Platforms'), {
            'fields': ('instagram_mode', 'facebook_mode', 'instagram_shares_to_facebook', 'website_enabled',
                       'mastodon_enabled',
                       'approval_mail', 'hand_reminder_time'),
            'description': _('Instagram and Facebook use the account, page and token entered '
                             'in the Tools configuration (section Instagram).'),
        }),
        (_('Website (WordPress)'), {
            'fields': ('wordpress_url', 'wordpress_user', 'wordpress_app_password', 'wordpress_comments',
                       'connection'),
        }),
        (_('Mastodon'), {
            'fields': ('mastodon_url', 'mastodon_token', 'mastodon_visibility', 'mastodon_max_characters',
                       'mastodon_max_photos'),
        }),
        (_('Posts by mail'), {
            'fields': ('mail_enabled', 'mail_address', 'mail_code', 'imap_host', 'imap_port',
                       'imap_user', 'imap_password', 'imap_folder'),
            'description': _('Every 5 minutes OK-Tools reads new mails of this mailbox. Only mails '
                             'with the code in the subject from staff allowed to add posts are taken; '
                             'all others are marked as read and ignored without an answer.'),
        }),
    )
    readonly_fields = ('connection',)

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        form.save_writers()
        if set(form.changed_data) & {'instagram_mode', 'facebook_mode'} and obj.hand_platforms():
            from . import by_hand
            by_hand.collect_reels()

    def has_add_permission(self, request):
        return not BeitragsConfig.objects.exists()

    def has_delete_permission(self, request, obj=None):
        return False

    @admin.display(description=_('Connection'))
    def connection(self, obj):
        if not obj or not obj.pk:
            return '-'
        return format_html('<a class="button" href="{}">{}</a>',
                           reverse('admin:beitraege_beitragsconfig_test'), _('Test connections'))

    def get_urls(self):
        return [
            path('test/', self.admin_site.admin_view(self.test_view), name='beitraege_beitragsconfig_test'),
        ] + super().get_urls()

    def test_view(self, request):
        from .services import wordpress

        if not request.user.is_superuser:
            raise PermissionDenied
        config = BeitragsConfig.get_config()
        if config.is_website_configured():
            try:
                user = wordpress.check(config)
            except wordpress.WordPressError as exc:
                messages.error(request, _('Website: %(error)s') % {'error': exc})
            else:
                messages.success(request, _('Website: connected as %(name)s (%(roles)s).') % {
                    'name': user['name'], 'roles': ', '.join(user['roles']) or '-'})
        if config.is_mastodon_configured():
            from .services import mastodon
            try:
                account = mastodon.check(config)
                chars, photos = mastodon.limits(config)
            except mastodon.MastodonError as exc:
                messages.error(request, _('Mastodon: %(error)s') % {'error': exc})
            else:
                config.mastodon_max_characters, config.mastodon_max_photos = chars, photos
                config.save(update_fields=['mastodon_max_characters', 'mastodon_max_photos'])
                messages.success(request, _('Mastodon: @%(name)s, up to %(chars)s characters and '
                                            '%(photos)s photos per post.') % {
                    'name': account.get('acct') or '?', 'chars': chars, 'photos': photos})
        if config.is_mail_configured():
            from . import mailin
            try:
                unseen = mailin.check(config)
            except Exception as exc:
                messages.error(request, _('Mailbox: %(error)s') % {'error': exc})
            else:
                messages.success(request, _('Mailbox: connected, %(count)s unread mail(s).') % {
                    'count': unseen})
        elif config.mail_enabled:
            messages.warning(request, _('Posts by mail is switched on but server, user, password '
                                        'or the code is missing.'))
        meta = config.meta_config()
        if config.is_instagram_configured():
            from tools.services import instagram
            try:
                info = instagram.account_info(meta)
            except instagram.InstagramError as exc:
                messages.error(request, _('Instagram: %(error)s') % {'error': exc})
            else:
                messages.success(request, _('Instagram: @%(name)s.') % {'name': info.get('username') or '?'})
        if config.is_facebook_configured():
            from tools.services import facebook
            try:
                page = facebook.page_info(meta)
            except facebook.FacebookError as exc:
                messages.error(request, _('Facebook: %(error)s') % {'error': exc})
            else:
                messages.success(request, _('Facebook: page "%(name)s".') % {'name': page.get('name')})
        for flag, ready, label in (
                (config.instagram_mode == MODE_AUTO, config.is_instagram_configured(), 'Instagram'),
                (config.facebook_mode == MODE_AUTO, config.is_facebook_configured(), 'Facebook'),
                (config.website_enabled, config.is_website_configured(), _('Website')),
                (config.mastodon_enabled, config.is_mastodon_configured(), 'Mastodon')):
            if flag and not ready:
                messages.warning(request, _('%(platform)s is switched on but not set up completely.') % {
                    'platform': label})
        return redirect('admin:beitraege_beitragsconfig_change', config.pk)


@admin.register(Thema)
class ThemaAdmin(ModelAdmin):
    list_display = ['name', 'hashtags', 'instagram', 'facebook', 'website', 'mastodon', 'is_active',
                    'position']
    list_editable = ['position', 'is_active']
    search_fields = ['name', 'hashtags']
    filter_horizontal = ['freigeber']
    fieldsets = (
        (None, {'fields': ('name', 'is_active', 'position')}),
        (_('Texts'), {'fields': ('hashtags', 'signatur_instagram', 'signatur_facebook', 'signatur_website',
                                'signatur_mastodon')}),
        (_('Website'), {'fields': ('wordpress_categories', 'wordpress_tags')}),
        (_('Platforms by default'), {'fields': ('instagram', 'facebook', 'website', 'mastodon')}),
        (_('Approval'), {'fields': ('freigeber',)}),
    )

    def formfield_for_manytomany(self, db_field, request, **kwargs):
        """Approvers: only active staff, shown as "First Last (mail)".

        Approvers already chosen stay in the list even if they are no
        longer staff, so saving the topic does not drop them silently.
        """
        if db_field.name == 'freigeber':
            object_id = request.resolver_match.kwargs.get('object_id') if request.resolver_match else None
            thema = None
            if object_id and str(object_id).isdigit():
                thema = Thema.objects.filter(pk=int(object_id)).first()
            kwargs['queryset'] = staff_choices(also=thema.freigeber.all() if thema else None)
        field = super().formfield_for_manytomany(db_field, request, **kwargs)
        if db_field.name == 'freigeber' and field is not None:
            field.label_from_instance = approver_label
        return field


class BeitragFotoInline(TabularInline):
    model = BeitragFoto
    extra = 0
    fields = ('preview', 'bild', 'position', 'fokus_y')
    readonly_fields = ('preview',)

    @admin.display(description=_('Preview'))
    def preview(self, obj):
        if not obj or not obj.pk:
            return '-'
        from .links import preview_url

        url = preview_url(obj, 'instagram')
        return format_html('<img src="{}" style="height:90px;border-radius:4px" alt="">', url)


class BeitragZielInline(TabularInline):
    model = BeitragZiel
    extra = 0
    can_delete = False
    fields = ('plattform', 'aktiv', 'text', 'status', 'link_display', 'error')
    readonly_fields = ('plattform', 'status', 'link_display', 'error')

    def has_add_permission(self, request, obj=None):
        return False

    def get_queryset(self, request):
        from django.db.models import Case
        from django.db.models import IntegerField
        from django.db.models import When

        order = Case(*[When(plattform=code, then=index) for index, code in enumerate(PLATFORM_ORDER)],
                     output_field=IntegerField())
        return super().get_queryset(request).order_by(order)

    @admin.display(description=_('Link'))
    def link_display(self, obj):
        if not obj.permalink:
            return '-'
        return format_html('<a href="{}" target="_blank" rel="noopener">{}</a>', obj.permalink,
                           pgettext('link', 'Open'))


@admin.register(Beitrag)
class BeitragAdmin(ModelAdmin):
    """Posts: write, check, approve, follow up."""

    list_display = ['titel', 'thema', 'status_badge', 'publish_at', 'autor', 'created_at', 'links']
    list_filter = ['status', 'thema']
    search_fields = ['titel', 'text']
    date_hierarchy = 'created_at'
    inlines = [BeitragFotoInline, BeitragZielInline]
    change_list_template = 'admin/beitraege/beitrag/change_list.html'
    actions = ['submit_action', 'approve_action', 'retry_action', 'unapprove_action', 'withdraw_action']
    readonly_fields = ['status', 'created_by', 'approved_by', 'approved_at', 'rejection_note',
                       'created_at', 'updated_at', 'check_link']
    fieldsets = (
        (None, {'fields': ('status', 'check_link', 'thema', 'titel', 'text', 'link', 'einwilligung',
                           'publish_at')}),
        (_('Approval'), {'fields': ('created_by', 'approved_by', 'approved_at', 'rejection_note',
                                    'created_at', 'updated_at')}),
    )

    def get_readonly_fields(self, request, obj=None):
        fields = list(super().get_readonly_fields(request, obj))
        if obj and obj.status in (Beitrag.STATUS_PUBLISHING, Beitrag.STATUS_PUBLISHED):
            fields += ['thema', 'titel', 'text', 'link', 'einwilligung', 'publish_at']
        return fields

    def save_model(self, request, obj, form, change):
        if not change:
            obj.created_by = request.user
        if change and obj.status == Beitrag.STATUS_APPROVED and form.changed_data:
            obj.status = Beitrag.STATUS_SUBMITTED
            obj.approved_by = None
            obj.approved_at = None
            messages.warning(request, _('The post was changed and needs a new approval.'))
        super().save_model(request, obj, form, change)

    def save_formset(self, request, form, formset, change):
        instances = formset.save(commit=False)
        for instance in instances:
            if isinstance(instance, BeitragZiel):
                workflow.mark_edited(instance)
            instance.save()
        for deleted in formset.deleted_objects:
            deleted.delete()
        formset.save_m2m()

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        # New posts and changed posts get their platform texts (re)built.
        workflow.ensure_ziele(form.instance)

    @admin.display(description=_('Status'), ordering='status')
    def status_badge(self, obj):
        colours = {
            Beitrag.STATUS_SUBMITTED: 'var(--ok-warning, #8a5a00)',
            Beitrag.STATUS_APPROVED: 'var(--ok-brand, #417690)',
            Beitrag.STATUS_PUBLISHED: 'var(--ok-success, #0a6b2d)',
            Beitrag.STATUS_PARTIAL: 'var(--ok-warning, #8a5a00)',
            Beitrag.STATUS_FAILED: 'var(--ok-danger, #c62828)',
            Beitrag.STATUS_REJECTED: 'var(--ok-danger, #c62828)',
            Beitrag.STATUS_WITHDRAWN: 'var(--ok-muted, #6b7280)',
            Beitrag.STATUS_BY_HAND: 'var(--ok-warning, #8a5a00)',
        }
        return format_html('<strong style="color:{}">{}</strong>',
                           colours.get(obj.status, 'inherit'), obj.get_status_display())

    @admin.display(description=_('Created by'), ordering='created_by')
    def autor(self, obj):
        return person_name(obj.created_by)

    @admin.display(description=_('Links'))
    def links(self, obj):
        parts = [format_html('<a href="{}" target="_blank" rel="noopener">{}</a>', z.permalink,
                             z.get_plattform_display())
                 for z in sorted(obj.ziele.all(), key=lambda z: PLATFORM_ORDER.index(z.plattform))
                 if z.permalink]
        return format_html(' · '.join(['{}'] * len(parts)), *parts) if parts else '-'

    @admin.display(description=_('Check and approve'))
    def check_link(self, obj):
        if not obj or not obj.pk:
            return '-'
        return format_html('<a class="button" href="{}">{}</a>',
                           reverse('beitraege:pruefen', args=[obj.pk]), _('Open the check page'))

    @admin.action(description=_('Submit for approval'))
    def submit_action(self, request, queryset):
        count = 0
        for beitrag in queryset.filter(status__in=[Beitrag.STATUS_DRAFT, Beitrag.STATUS_REJECTED]):
            workflow.submit(beitrag)
            count += 1
        self.message_user(request, _('%(count)s post(s) submitted; the approvers have been told.') % {
            'count': count})

    @admin.action(description=_('Approve'))
    def approve_action(self, request, queryset):
        done = 0
        for beitrag in queryset:
            try:
                workflow.approve(beitrag, request.user)
            except (PermissionDenied, ValidationError) as exc:
                text = '; '.join(getattr(exc, 'messages', [str(exc)]))
                self.message_user(request, f'{beitrag}: {text}', level=messages.ERROR)
                continue
            done += 1
        if done:
            self.message_user(request, _('%(count)s post(s) approved.') % {'count': done})

    @admin.action(description=_('Publish failed platforms again'))
    def retry_action(self, request, queryset):
        count = 0
        for beitrag in queryset:
            if not beitrag.may_approve(request.user):
                continue
            if workflow.retry(beitrag):
                count += 1
        self.message_user(request, _('%(count)s post(s) are being published again.') % {'count': count})

    @admin.action(description=_('Take the approval back (not published yet)'))
    def unapprove_action(self, request, queryset):
        count = 0
        for beitrag in queryset.filter(status=Beitrag.STATUS_APPROVED):
            if beitrag.may_approve(request.user) and workflow.unapprove(beitrag, request.user):
                count += 1
        self.message_user(request, _('%(count)s approval(s) taken back.') % {'count': count})

    @admin.action(description=_('Withdraw from all platforms'))
    def withdraw_action(self, request, queryset):
        from .notify import tell_author_withdrawn

        for beitrag in queryset:
            if not beitrag.may_withdraw(request.user):
                continue
            before = {z.pk for z in beitrag.ziele.filter(status=BeitragZiel.STATUS_PUBLISHED)}
            errors = workflow.withdraw(beitrag, request.user)
            done = [z.get_plattform_display() for z in in_platform_order(beitrag.ziele.filter(
                pk__in=before, status=BeitragZiel.STATUS_WITHDRAWN))]
            if done:
                tell_author_withdrawn(beitrag, request.user, done)
                self.message_user(request, _('%(post)s: withdrawn from %(platforms)s.') % {
                    'post': beitrag, 'platforms': ', '.join(done)})
            for error in errors:
                self.message_user(request, f'{beitrag}: {error}', level=messages.ERROR)
