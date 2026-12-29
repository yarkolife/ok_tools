from . import accounts
from . import change_requests
from .models import ChangeRequest
from .models import Gender
from .models import MediaAuthority
from .models import Notification
from .models import OrganizationConfig
from .models import Profile
from .models import RegistrationConfig
from .print import generate_registration_form
try:
    from dashboard.cache_invalidation import invalidate_user_related_cache
except Exception:
    def invalidate_user_related_cache(*args, **kwargs):
        """Fallback when dashboard module is disabled."""
        return None
from django.contrib import admin
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from django.contrib.auth.models import Group
from django import forms
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import PermissionDenied
from django.db.models import Case
from django.db.models import Value
from django.db.models import When
from django.shortcuts import redirect
from django.template.response import TemplateResponse
from django.utils.dateparse import parse_datetime
from django.utils.html import format_html
from django.utils.translation import gettext_lazy as _
from django.utils.translation import ngettext as _p
from django_admin_listfilter_dropdown.filters import DropdownFilter
from import_export import resources
from import_export.fields import Field
from ok_tools.admin_base import AdminPasswordChangeForm
from ok_tools.admin_base import ExportForm
from ok_tools.admin_base import ExportMixin
from ok_tools.admin_base import ModelAdmin
from ok_tools.admin_base import UserChangeForm
from ok_tools.datetime import TZ
from notifications.utils import admin_url
from registration.signals import signal
import datetime
import logging


logger = logging.getLogger('django')

# register user
User = get_user_model()

admin.site.unregister(Group)


class EmailAddressMixin:
    """A new address is stored in lower case and belongs to one account."""

    def clean_email(self):
        """See ``accounts.clean_address``."""
        return accounts.clean_address(self.cleaned_data['email'], self.instance)


class UserAddForm(EmailAddressMixin, BaseUserAdmin.add_form):
    """Form for a new user."""


class UserAdminForm(EmailAddressMixin, UserChangeForm):
    """Form for User with hidden signature fields."""

    class Meta:
        model = User
        fields = '__all__'
        widgets = {
            'staff_signature_svg': forms.HiddenInput(),
            'staff_signature_points': forms.HiddenInput(),
        }


class UserAdmin(BaseUserAdmin, ModelAdmin):
    """How should the user be shown on the admin site."""

    form = UserAdminForm
    add_form = UserAddForm
    change_password_form = AdminPasswordChangeForm
    change_form_template = 'admin/registration/okuser/change_form.html'

    fieldsets = (
        (_('E-Mail address'), {
            'fields': ('email',)
        }),
        (_('Password'), {
            'fields': ('password',)
        }),
        (_('Admin'), {
            'fields': ('is_superuser',)
        }),
        (_('permissions'), {
            'fields': ('user_permissions',)
        }),
        (_('Staff'), {
            'fields': ('is_staff',)
        }),
        (_('Staff signature'), {
            'fields': ('staff_signature_svg', 'staff_signature_points'),
            'description': _('Draw the staff member\'s signature below. It appears on Freistellung PDFs when this user confirms a license.'),
        }),
    )

    def get_fieldsets(self, request, obj=None):
        """Show the staff signature only for staff and whoever may change it."""
        fieldsets = list(super().get_fieldsets(request, obj))
        if obj is None or not obj.is_staff or not self.has_change_permission(request, obj):
            fieldsets = [
                fs for fs in fieldsets
                if fs[0] != _('Staff signature')
            ]
        return fieldsets

    def get_readonly_fields(self, request, obj=None):
        """Only superusers give rights."""
        fields = super().get_readonly_fields(request, obj)
        if request.user.is_superuser:
            return fields
        return (*fields, 'is_superuser', 'is_staff', 'user_permissions', 'groups')

    def has_change_permission(self, request, obj=None):
        """Also for the password; see ``accounts.may_manage``."""
        return (super().has_change_permission(request, obj)
                and accounts.may_manage(request.user, obj))

    def has_delete_permission(self, request, obj=None):
        """Also for the bulk action, which asks for every account."""
        return (super().has_delete_permission(request, obj)
                and accounts.may_manage(request.user, obj))

    add_fieldsets = (
        (_('E-Mail address'), {
            'fields': ('email',)
        }),
        (_('Password'), {
            'fields': ('password1', 'password2')
        }),
        (_('Staff'), {
            'fields': ('is_staff',)
        }),
    )
    list_display = ['email', 'last_login', 'is_superuser', 'is_staff']
    ordering = ['email']
    search_fields = ['email', 'profile__first_name', 'profile__last_name']


admin.site.register(User, UserAdmin)


class ProfileResource(resources.ModelResource):
    """Define the export for Profile."""

    def _f(field=None, name=None):
        """Shortcut for field creation."""
        return Field(attribute=field, column_name=name)

    id = _f('id', _('ID'))
    first_name = _f('first_name', _('first name'))
    last_name = _f('last_name', _('last name'))
    gender = _f('gender', _('gender'))
    email = _f('okuser__email', _('email address'))
    phone_number = _f('phone_number', _('phone number'))
    mobile_number = _f('mobile_number', _('mobile number'))
    ausweisnummer = _f('ausweisnummer', _('ID document number'))
    birthday = _f('birthday', _('birthday'))
    street = _f('street', _('street'))
    house_number = _f('house number', _('house number'))
    zipcode = _f('zipcode', _('zipcode'))
    city = _f('city', _('city'))
    created_at = _f('created_at', _('created at'))
    member = _f('member', _('member'))
    media_authority = _f('media_authority__name', _('Media Authority'))
    comment = _f('comment', _('comment'))

    class Meta:
        """Define meta properties for the Profile export."""

        model = Profile
        fields = [
            'id', 'first_name', 'last_name', 'gender', 'email',
            'phone_number', 'mobile_number', 'ausweisnummer', 'birthday',
            'street', 'house_number', 'zipcode', 'city', 'created_at',
            'member', 'media_authority', 'comment'
        ]
        export_order = fields

    def dehydrate_created_at(self, profile: Profile):
        """Export the created_at datetime object in the current time zone."""
        created_at = profile.created_at.astimezone(TZ)
        return f'{created_at.date()} {created_at.time()}'

    def dehydrate_gender(self, profile: Profile):
        """Export gender as verbose name."""
        return Gender.verbose_name(profile.gender)


class BirthmonthFilter(admin.SimpleListFilter):
    """Filter profiles using a given birth month."""

    template = 'django_admin_listfilter_dropdown/dropdown_filter.html'
    title = _('birthmonth')
    parameter_name = 'birthday'

    def lookups(self, request, model_admin):
        """Labels for the possible months."""
        return (
            (1, _('January')),
            (2, _('February')),
            (3, _('March')),
            (4, _('April')),
            (5, _('May')),
            (6, _('June')),
            (7, _('July')),
            (8, _('August')),
            (9, _('September')),
            (10, _('October')),
            (11, _('November')),
            (12, _('December')),
        )

    def queryset(self, request, queryset):
        """Filter the profiles using the given month."""
        if self.value() is None:
            return

        try:
            value = int(self.value())
        except ValueError:
            raise ValueError(f'Unsupported filter option {self.value()}')

        if value < 1 or value > 12:
            raise ValueError(f'Unsupported filter option {self.value()}')

        return queryset.filter(birthday__month=int(value))


class YearFilter(admin.SimpleListFilter):
    """Filter after this or last year."""

    title = _('created year')

    parameter_name = 'created_year'

    def lookups(self, request, model_admin):
        """Define labels to filter after this or last year."""
        return (
            ('this', _('This year')),
            ('last', _('Last year')),
        )

    def queryset(self, request, queryset):
        """Filter after creation date for this or last year."""
        match self.value():
            case None:
                return
            case 'this':
                return queryset.filter(
                    created_at__year=datetime.datetime.now().year)
            case 'last':
                return queryset.filter(
                    created_at__year=datetime.datetime.now().year-1)
            case _:
                msg = f'Invalid value {self.value()}.'
                logger.error(msg)
                raise ValueError(msg)


# register profile
class ProfileAdmin(ExportMixin, ModelAdmin):
    """How should the profile be shown on the admin site."""

    resource_classes = [ProfileResource]
    export_form_class = ExportForm

    change_form_template = 'admin/registration_change_form_edit.html'

    list_display = [
        'okuser',
        'first_name',
        'last_name',
        'birthday',
        'verified',
        'member',
        'rental_only',
        'created_at',
    ]
    autocomplete_fields = ['okuser', 'media_authority']
    ordering = ['-created_at']

    search_fields = ['okuser__email', 'first_name', 'last_name']
    search_help_text = _('e-mail, first name, last name')

    list_filter = [
        BirthmonthFilter,
        ('media_authority__name', DropdownFilter),
        'member',
        'rental_only',
        YearFilter,
    ]
    actions = ['verify', 'unverify']
    
    fieldsets = (
        (_('Basic Information'), {
            'fields': ('okuser', 'first_name', 'last_name', 'gender', 'birthday')
        }),
        (_('Contact Information'), {
            'fields': ('phone_number', 'mobile_number', 'instagram', 'street', 'house_number', 'zipcode', 'city')
        }),
        (_('ID Document'), {
            'fields': ('ausweisnummer',),
            'classes': ('collapse',)
        }),
        (_('Organization'), {
            'fields': ('media_authority', 'member', 'rental_only',
                       'global_producer', 'verified'),
            'description': _('A profile is either a member or rental only, '
                             'not both.')
        }),
        (_('Data Sharing Permissions'), {
            'fields': ('phone_data_sharing_allowed', 'email_data_sharing_allowed'),
            'classes': ('collapse',),
            'description': _('Admin-only: Permissions for sharing data with third parties')
        }),
        (_('Additional Information'), {
            'fields': ('comment', 'created_at'),
            'classes': ('collapse',)
        }),
    )
    
    readonly_fields = ['created_at']

    # PERFORMANCE OPTIMIZATION: Reduce N+1 queries in list view
    def get_queryset(self, request):
        """Optimize queryset with select_related for foreign keys."""
        return super().get_queryset(request).select_related(
            'okuser', 
            'media_authority'
        )

    # inspired from https://stackoverflow.com/a/54579134
    def save_model(self, request, obj, form, change):
        """
        Set update_fields.

        Observed field is 'verified'.
        Set update_fields to use the post_save signal to set permissions.
        Necessary for registration/signals.py/verify_profile.
        """
        if form and form.changed_data:
            initial = form.initial.get('verified')
            new = form.cleaned_data.get('verified')
            if (not (initial is None or new is None)
                    and initial != new
                    and new is True):
                signal.send(sender=self, obj=obj, request=request)

        return super().save_model(request, obj, form, change)

    @admin.action(description=_('Verify selected profiles'))
    def verify(self, request, queryset):
        """Verify all selected profiles."""
        updated = self._set_verified(queryset, True, request)
        self.message_user(request, _p(
            '%d profile was successfully verified.',
            '%d profiles were successfully verified.',
            updated,
        ) % updated, messages.SUCCESS)

    @admin.action(description=_('Unverify selected profiles'))
    def unverify(self, request, queryset):
        """Unverify all selected profiles."""
        updated = self._set_verified(queryset, False, request)
        self.message_user(request, _p(
            '%d profile was successfully unverified.',
            '%d profiles were successfully unverified.',
            updated,
        ) % updated, messages.SUCCESS)

    def _set_verified(self, queryset, value: bool, request) -> int:
        """Set the `verified` attribute.

        Return the amount of updated objects.
        """
        updated = 0
        for obj in queryset:
            if obj.verified == value:
                continue
            obj.verified = value
            obj.save()
            invalidate_user_related_cache()
            if obj.verified:
                signal.send(sender=self, obj=obj, request=request)
            updated += 1
        return updated

    def change_view(self, request, object_id, form_url='', extra_context=None):
        """Point to the open change request of this profile."""
        profile = self.get_object(request, object_id)
        context = {
            **(extra_context or {}),
            **(change_requests.admin_state(profile) if profile else {}),
        }
        return super().change_view(request, object_id, form_url, context)

    def response_change(self, request, obj):
        """Add 'Print application' button to profile view."""
        if '_print_application' in request.POST:
            return generate_registration_form(obj.okuser, obj)
        return super().response_change(request, obj)


admin.site.register(Profile, ProfileAdmin)


class ChangeRequestKindFilter(admin.SimpleListFilter):
    """Profile or another kind of record; hidden while there is only one."""

    title = _('Kind')
    parameter_name = 'kind'

    def lookups(self, request, model_admin):
        """Kinds this person may decide about."""
        kinds = [(key, handler.label) for key, handler in change_requests.HANDLERS.items()
                 if request.user.has_perm('{}.change_{}'.format(*key.split('.')))]
        return kinds if len(kinds) > 1 else []

    def queryset(self, request, queryset):
        """Filter by the model of the record."""
        if self.value() not in change_requests.HANDLERS:
            return queryset
        app_label, model = self.value().split('.')
        return queryset.filter(content_type__app_label=app_label, content_type__model=model)


@admin.register(ChangeRequest)
class ChangeRequestAdmin(ModelAdmin):
    """Change requests: a list and one page to decide; nothing is edited by hand."""

    list_display = ['record', 'state', 'changes', 'kind', 'created_at', 'decided_by']
    list_filter = ['status', ChangeRequestKindFilter]
    list_select_related = ['profile', 'content_type', 'decided_by']
    list_per_page = 50
    search_fields = [
        'profile__first_name', 'profile__last_name', 'profile__okuser__email']
    search_help_text = _('Name, e-mail or number')
    actions = None

    def _kinds(self, request):
        """Whoever may change the records decides about the requests."""
        return [
            ContentType.objects.get_by_natural_key(*key.split('.'))
            for key in change_requests.HANDLERS
            if request.user.has_perm('{}.change_{}'.format(*key.split('.')))]

    def has_view_permission(self, request, obj=None):
        """See ``_kinds``."""
        if not request.user.is_staff:
            return False
        kinds = self._kinds(request)
        return obj.content_type in kinds if obj else bool(kinds)

    has_change_permission = has_view_permission

    def has_module_permission(self, request):
        """See ``_kinds``."""
        return self.has_view_permission(request)

    def has_add_permission(self, request):
        """Only users write requests."""
        return False

    def has_delete_permission(self, request, obj=None):
        """Requests go only together with the record, from its own page."""
        match = request.resolver_match
        if match is None or (match.url_name or '').startswith('registration_changerequest'):
            return False
        if obj is None:
            return False
        kind = obj.content_type
        return request.user.has_perm(f'{kind.app_label}.delete_{kind.model}')

    def get_queryset(self, request):
        """Only the kinds this person decides about."""
        return super().get_queryset(request).filter(
            content_type__in=self._kinds(request)
        ).defer('signature', 'old_signature').prefetch_related('target')

    def get_search_results(self, request, queryset, search_term):
        """Find also the records, e.g. a license by its number."""
        found, duplicates = super().get_search_results(request, queryset, search_term)
        term = search_term.strip()
        for kind in self._kinds(request) if term else []:
            handler = change_requests.HANDLERS[f'{kind.app_label}.{kind.model}']
            found |= queryset.filter(content_type=kind, object_id__in=handler.search(term))
        return found, duplicates

    def get_ordering(self, request):
        """The open ones first."""
        return [Case(When(status=ChangeRequest.OPEN, then=Value(0)), default=Value(1)),
                '-created_at', '-pk']

    @admin.display(description=_('Record'))
    def record(self, obj):
        """Name of the record."""
        return change_requests.handler_for(obj).title(obj.target)

    @admin.display(description=_('Kind'))
    def kind(self, obj):
        """Kind of the record."""
        return change_requests.handler_for(obj).label

    @admin.display(description=_('Changes'))
    def changes(self, obj):
        """Names of the fields, the values are on the page."""
        handler = change_requests.handler_for(obj)
        return ', '.join(str(handler.field(name).verbose_name)
                         for name in handler.fields if name in obj.new_values)

    @admin.display(description=_('Status'), ordering='status')
    def state(self, obj):
        """Coloured status."""
        look = {ChangeRequest.OPEN: ' ok-badge--warning', ChangeRequest.ACCEPTED: ' ok-badge--success',
                ChangeRequest.REJECTED: ' ok-badge--danger'}.get(obj.status, '')
        return format_html('<span class="ok-badge{}">{}</span>', look, obj.get_status_display())

    def _signatures(self, handler, change):
        """Pictures of the new signature and of the one before."""
        if not handler.needs_signature:
            return {}
        from licenses.change_requests import signature_image
        old = handler.signature(change.target) if change.is_open else change.old_signature
        return {
            'signed': change.signature,
            'signed_at': change.signature and parse_datetime(change.signature['signature_signed_at']),
            'new_signature': signature_image(change.signature),
            'old_signature': signature_image(old),
            'show_old_signature': change.status in (change.OPEN, change.ACCEPTED),
        }

    def change_view(self, request, object_id, form_url='', extra_context=None):
        """Show what was and what is wanted, and take the decision."""
        change = self.get_object(request, object_id)
        if change is None:
            return self._get_obj_does_not_exist_redirect(request, self.opts, object_id)
        if not self.has_change_permission(request, change):
            raise PermissionDenied
        note = ''
        if request.method == 'POST':
            note = request.POST.get('note', '')
            try:
                if request.POST.get('action') == 'accept':
                    change_requests.accept(
                        change, request.user, seen=request.POST.get('seen', ''),
                        id_seen='id_seen' in request.POST, moved_ok='moved_ok' in request.POST)
                    invalidate_user_related_cache()
                    messages.success(request, _('The change was accepted, the data are in use now.'))
                else:
                    change_requests.reject(change, request.user, note)
                    messages.success(request, _('The request was declined. The user gets an e-mail with the reason.'))
                return redirect('admin:registration_changerequest_changelist')
            except change_requests.ChangeRequestError as error:
                messages.error(request, str(error))
                change = self.get_object(request, object_id)
        handler = change_requests.handler_for(change)
        rows = change_requests.rows(change)
        return TemplateResponse(request, 'admin/registration/changerequest/decide.html', {
            **self.admin_site.each_context(request), **(extra_context or {}),
            'opts': self.opts, 'title': _('Change request'), 'change': change, 'rows': rows,
            'kind': handler.label, 'target_title': handler.title(change.target),
            'target_url': admin_url(change.target), 'note': note,
            'may_decide': change_requests.may_decide(request.user, change),
            'is_own': change.profile.okuser_id == request.user.pk,
            'needs_id': bool(handler.identity & set(change.new_values)),
            'moved': any(row.moved for row in rows),
            'seen': change_requests.fingerprint(change) if change.is_open else '',
            'notes': handler.notes(change.target, change) if change.is_open else [],
            **self._signatures(handler, change),
        })


class MediaAuthorityAdmin(ModelAdmin):
    """Define search_fields."""

    search_fields = ['name', 'full_name', 'target_channel']
    list_display = ['name', 'full_name', 'target_channel']
    fields = ['name', 'full_name', 'target_channel']


admin.site.register(MediaAuthority, MediaAuthorityAdmin)


class NotificationAdmin(ModelAdmin):
    """Admin interface for Notification model."""

    list_display = [
        'title',
        'notification_type',
        'icon',
        'is_active',
        'priority',
        'start_date',
        'end_date',
        'created_by',
        'created_at'
    ]

    list_filter = [
        'notification_type',
        'is_active',
        'priority',
        'start_date',
        'created_at'
    ]

    search_fields = ['title', 'message']

    list_editable = ['is_active', 'priority']

    fieldsets = (
        (_('Basic Information'), {
            'fields': ('title', 'message', 'notification_type', 'icon')
        }),
        (_('Display Settings'), {
            'fields': ('is_active', 'priority', 'start_date', 'end_date')
        }),
        (_('Metadata'), {
            'fields': ('created_at',),
            'classes': ('collapse',)
        }),
    )

    readonly_fields = ['created_at', 'created_by']

    def get_readonly_fields(self, request, obj=None):
        """Make created_by readonly when editing existing notification."""
        if obj:  # Editing existing notification
            return self.readonly_fields
        else:  # Creating new notification
            return ['created_at']  # created_by will be auto-filled

    def save_model(self, request, obj, form, change):
        """Set created_by to current user if not set."""
        if not change:  # Creating new notification
            obj.created_by = request.user
        super().save_model(request, obj, form, change)

    def get_queryset(self, request):
        """Show all notifications for superusers, only active for staff."""
        qs = super().get_queryset(request)
        if request.user.is_superuser:
            return qs
        return qs.filter(is_active=True)


admin.site.register(Notification, NotificationAdmin)


class RegistrationConfigAdminForm(forms.ModelForm):
    """Custom form for RegistrationConfig with PDF file selection."""
    
    class Meta:
        model = RegistrationConfig
        fields = '__all__'
    
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Get available PDF files and create choices
        pdf_files = RegistrationConfig.get_available_pdf_files()
        choices = [(pdf, pdf) for pdf in pdf_files]
        
        # If current value is not in list, add it (for backward compatibility)
        # Check both instance.form_pdf and initial data
        current_value = None
        if self.instance and hasattr(self.instance, 'form_pdf') and self.instance.form_pdf:
            current_value = self.instance.form_pdf
        elif 'form_pdf' in self.initial:
            current_value = self.initial['form_pdf']
        
        if current_value and current_value not in pdf_files:
            choices.insert(0, (current_value, f"{current_value} (not found)"))
        
        # Add empty choice at the beginning
        choices.insert(0, ('', '---------'))
        
        # Replace CharField with Select widget
        self.fields['form_pdf'].widget = forms.Select(choices=choices)
        self.fields['form_pdf'].help_text = _(
            'Select PDF template file from files/ directory. '
            'Only .pdf files are shown.'
        )


class RegistrationConfigAdmin(ModelAdmin):
    """Admin interface for RegistrationConfig model."""

    form = RegistrationConfigAdminForm

    def get_model_perms(self, request):
        """Hide model from the admin index."""
        return {}

    def has_add_permission(self, request):
        """Only one config instance allowed."""
        return not RegistrationConfig.objects.exists()

    def has_delete_permission(self, request, obj=None):
        """Prevent deletion of config."""
        return False


class OrganizationConfigAdmin(ModelAdmin):
    """Admin for OrganizationConfig singleton."""
    
    fieldsets = (
        (_('Basic Information'), {
            'fields': ('name', 'short_name', 'description', 'logo_large', 'logo_small')
        }),
        (_('Contact Information'), {
            'fields': ('website', 'email', 'phone', 'fax', 'address', 'opening_hours')
        }),
        (_('Regulatory & Ownership'), {
            'fields': ('state_media_institution', 'organization_owner', 'bundesland')
        }),
        (_('Broadcasting Schedule'), {
            'fields': ('broadcast_start', 'broadcast_end')
        }),
        (_('Integration'), {
            'fields': ('peertube_channel',)
        }),
        (_('Legal Texts (Optional)'), {
            'fields': ('datenschutz', 'impressum', 'agb'),
            'classes': ('collapse',)
        }),
    )
    
    def has_add_permission(self, request):
        """Only allow one config instance."""
        return not OrganizationConfig.objects.exists()
    
    def has_delete_permission(self, request, obj=None):
        """Prevent deletion of config."""
        return False

    def get_model_perms(self, request):
        """Hide model from the admin index."""
        return {}


admin.site.register(RegistrationConfig, RegistrationConfigAdmin)
admin.site.register(OrganizationConfig, OrganizationConfigAdmin)
