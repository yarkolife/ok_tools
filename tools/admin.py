"""Admin configuration for Tools module."""

import json
import logging
from ok_tools.admin_base import ModelAdmin
from ok_tools.admin_secrets import SecretFieldsMixin
from pathlib import Path

from django.conf import settings
from django.contrib import admin
from django.contrib import messages
from django.shortcuts import redirect
from django.utils.translation import gettext_lazy as _
from django.urls import path, reverse
from django.utils.html import format_html

from .models import (
    AudioNormalizeJob,
    InstagramPartner,
    ReelPost,
    SlideshowProject,
    SlideshowMedia,
    SlideshowAudio,
    ToolsConfig,
    VideoEncodePreset,
)


# Hide models from admin - use custom interface instead
# Only register ToolsConfig for configuration

@admin.register(SlideshowProject)
class SlideshowProjectAdmin(ModelAdmin):
    """Admin interface for SlideshowProject - hidden from regular users."""
    
    def has_module_permission(self, request):
        """Hide from admin index for non-superusers."""
        return request.user.is_superuser
    
    def has_view_permission(self, request, obj=None):
        """Only superusers can view."""
        return request.user.is_superuser
    
    def has_add_permission(self, request):
        """Only superusers can add."""
        return request.user.is_superuser
    
    def has_change_permission(self, request, obj=None):
        """Only superusers can change."""
        return request.user.is_superuser
    
    def has_delete_permission(self, request, obj=None):
        """Only superusers can delete."""
        return request.user.is_superuser


@admin.register(SlideshowMedia)
class SlideshowMediaAdmin(ModelAdmin):
    """Admin interface for SlideshowMedia - hidden from regular users."""
    
    list_display = ['id', 'name', 'media_type', 'is_library', 'project', 'order', 'uploaded_at']
    list_filter = ['is_library', 'media_type', 'uploaded_at']
    search_fields = ['name', 'project__name']
    readonly_fields = ['media_type', 'uploaded_at']
    list_editable = ['is_library', 'order']
    
    def has_module_permission(self, request):
        """Hide from admin index for non-superusers."""
        return request.user.is_superuser
    
    def has_view_permission(self, request, obj=None):
        """Only superusers can view."""
        return request.user.is_superuser
    
    def has_add_permission(self, request):
        """Only superusers can add."""
        return request.user.is_superuser
    
    def has_change_permission(self, request, obj=None):
        """Only superusers can change."""
        return request.user.is_superuser
    
    def has_delete_permission(self, request, obj=None):
        """Only superusers can delete."""
        return request.user.is_superuser


@admin.register(SlideshowAudio)
class SlideshowAudioAdmin(ModelAdmin):
    """Admin interface for SlideshowAudio - hidden from regular users."""
    
    list_display = ['id', 'name', 'is_library', 'project', 'duration', 'created_at']
    list_filter = ['is_library', 'created_at']
    search_fields = ['name', 'project__name']
    readonly_fields = ['duration', 'created_at']
    list_editable = ['is_library']
    
    def has_module_permission(self, request):
        """Hide from admin index for non-superusers."""
        return request.user.is_superuser
    
    def has_view_permission(self, request, obj=None):
        """Only superusers can view."""
        return request.user.is_superuser
    
    def has_add_permission(self, request):
        """Only superusers can add."""
        return request.user.is_superuser
    
    def has_change_permission(self, request, obj=None):
        """Only superusers can change."""
        return request.user.is_superuser
    
    def has_delete_permission(self, request, obj=None):
        """Only superusers can delete."""
        return request.user.is_superuser


@admin.register(ToolsConfig)
class ToolsConfigAdmin(SecretFieldsMixin, ModelAdmin):
    """Admin interface for ToolsConfig."""

    # The Instagram token has its own handling below (refresh timestamp).
    secret_fields = ('reel_render_api_key',)

    fieldsets = (
        (_('Storage'), {
            'fields': (
                'storage_path_storage',
                'storage_path',
                'output_path_storage',
                'output_path',
                'max_upload_size',
            ),
            'description': _(
                'Storage Location (optional): when set, overrides the path below. '
                'Storage Path and Output Path are required when no Storage Location is selected.'
            ),
        }),
        (_('Allowed formats'), {
            'fields': ('allowed_image_formats', 'allowed_video_formats', 'allowed_audio_formats'),
        }),
        (_('FFmpeg'), {
            'fields': ('ffmpeg_path', 'ffprobe_path'),
        }),
        (_('Audio normalize'), {
            'fields': (
                'audio_normalize_input_storage',
                'audio_normalize_input_path',
                'audio_normalize_output_storage',
                'audio_normalize_output_path',
                'audio_normalize_default_preset',
                'audio_normalize_default_bitrate',
                'arnndn_model_path',
            ),
            'description': _(
                'Storage Location (optional): when set, overrides the path below; output can be outside MEDIA_ROOT. '
                'Path fields are used when no storage is selected. Output path can be empty (output next to input). '
                'ARNNDN Model Path: default path to RNN model (.rnnn) for AI-based denoising. System automatically detects and uses recommended models (std.rnnn, bd.rnnn, lq.rnnn) from tools/rnn_models/ directory. Leave empty to use FFT-based denoising.'
            ),
        }),
        (_('Reel Studio'), {
            'fields': (
                'reel_studio_enabled',
                'reel_render_url',
                'reel_render_api_key',
                'reel_render_timeout',
                'reel_output_name_pattern',
                'reel_default_mediathek_zeile1',
                'reel_default_mediathek_zeile2',
                'reel_output_storage',
                'reel_output_subdir',
                'reel_reminder_enabled',
                'reel_reminder_recipient_email',
                'reel_reminder_time',
                'reel_suggestions_enabled',
                'reel_suggestions_from',
                'reel_suggestions_until',
                'reel_repeats',
            ),
            'description': _(
                'External reel renderer. The tool card, page and license admin action '
                'are only shown when "Reel Studio enabled" is on AND URL + API key are set.'
            ),
        }),
        (_('Instagram'), {
            'fields': (
                'instagram_enabled',
                'instagram_api_host',
                'instagram_api_version',
                'instagram_account_id',
                'instagram_access_token',
                'instagram_token_refreshed_at',
                'instagram_caption_template',
                'instagram_fixed_hashtags',
                'instagram_share_to_feed',
                'facebook_enabled',
                'facebook_page_id',
                'instagram_connection',
            ),
            'description': _(
                'Every rendered reel gets an Instagram post draft, to be published on the '
                'broadcast day at the daily reel reminder time (Reel Studio section). '
                'Approved posts are published at their time. Instagram downloads the '
                'video from SITE_BASE_URL, so it must be a public https address.'
            ),
        }),
    )
    readonly_fields = ('instagram_token_refreshed_at', 'instagram_connection')

    def get_fieldsets(self, request, obj=None):
        """Instagram belongs to the Reel Studio; without it the section is not shown."""
        fieldsets = super().get_fieldsets(request, obj)
        if obj is None or not obj.is_reel_configured():
            fieldsets = [fs for fs in fieldsets if str(fs[0]) != str(_('Instagram'))]
        return fieldsets

    def get_form(self, request, obj=None, **kwargs):
        """Never send the stored token back to the browser."""
        from django import forms

        form = super().get_form(request, obj, **kwargs)
        field = form.base_fields.get('instagram_access_token')
        if field is not None:
            field.widget = forms.PasswordInput(render_value=False, attrs={'autocomplete': 'off'})
            field.required = False
            if obj and obj.instagram_access_token:
                field.help_text = _('A token is stored. Leave empty to keep it; enter a new one to replace it.')
        return form

    def save_model(self, request, obj, form, change):
        from django.utils import timezone

        if not form.cleaned_data.get('instagram_access_token'):
            # An empty password field means "keep the stored token".
            obj.instagram_access_token = ToolsConfig.objects.filter(pk=obj.pk).values_list(
                'instagram_access_token', flat=True).first() or ''
        elif 'instagram_access_token' in form.changed_data:
            obj.instagram_token_refreshed_at = timezone.now()
        super().save_model(request, obj, form, change)

    @admin.display(description=_('Connection'))
    def instagram_connection(self, obj):
        if not obj or not obj.is_instagram_configured():
            return _('Switch posting on and enter account ID and token first.')
        return format_html(
            '<a class="button" href="{}">{}</a>',
            reverse('admin:tools_toolsconfig_instagram_test'),
            _('Test connection'),
        )

    def get_urls(self):
        return [
            path('instagram-test/', self.admin_site.admin_view(self.instagram_test_view),
                 name='tools_toolsconfig_instagram_test'),
        ] + super().get_urls()

    def instagram_test_view(self, request):
        from .services import instagram

        if not request.user.is_superuser:
            messages.error(request, _('Only superusers may test the Instagram connection.'))
            return redirect('admin:index')
        config = ToolsConfig.get_config()
        try:
            info = instagram.account_info(config)
        except instagram.InstagramError as exc:
            messages.error(request, _('Instagram connection failed: %(error)s') % {'error': exc})
        else:
            text = _('Connected to Instagram account @%(username)s.') % {
                'username': info.get('username') or '?'}
            if info.get('quota_total'):
                text += ' ' + _('Posts in the last 24 hours: %(used)s of %(total)s.') % {
                    'used': info.get('quota_usage') or 0, 'total': info['quota_total']}
            messages.success(request, text)
        if config.is_facebook_configured():
            from .services import facebook

            try:
                page = facebook.page_info(config)
            except facebook.FacebookError as exc:
                messages.error(request, _('Facebook page not reachable: %(error)s') % {'error': exc})
            else:
                messages.success(request, _('Reels are also published on the Facebook page "%(name)s".') % {
                    'name': page.get('name') or config.facebook_page_id})
        elif config.facebook_enabled:
            messages.warning(request, _(
                'Facebook is switched on but not used: it needs Facebook Login as Instagram API '
                'and the page ID.'))
        return redirect('admin:tools_toolsconfig_change', config.pk)

    def formfield_for_foreignkey(self, db_field, request, **kwargs):
        storage_fields = (
            'storage_path_storage',
            'output_path_storage',
            'audio_normalize_input_storage',
            'audio_normalize_output_storage',
            'reel_output_storage',
        )
        if db_field.name in storage_fields:
            try:
                from media_files.models import StorageLocation
                kwargs.setdefault('queryset', StorageLocation.objects.filter(is_active=True).order_by('storage_type', 'name'))
            except Exception:
                pass
        return super().formfield_for_foreignkey(db_field, request, **kwargs)

    def has_add_permission(self, request):
        """Only one config instance allowed."""
        try:
            return not ToolsConfig.objects.exists()
        except Exception:
            # Table doesn't exist yet (migrations not applied)
            return True

    def has_delete_permission(self, request, obj=None):
        """Prevent deletion of config."""
        return False

    def has_module_permission(self, request):
        """Show config only to superusers."""
        return request.user.is_superuser


@admin.register(AudioNormalizeJob)
class AudioNormalizeJobAdmin(ModelAdmin):
    """Admin interface for AudioNormalizeJob - hidden from regular users."""

    list_display = [
        'id',
        'created_by',
        'status',
        'preset_id',
        'target',
        'progress',
        'created_at',
        'completed_at',
    ]
    list_filter = ['status', 'preset_id', 'target', 'created_at']
    search_fields = ['id', 'created_by__email']
    readonly_fields = ['created_at', 'started_at', 'completed_at', 'progress']

    def has_module_permission(self, request):
        return request.user.is_superuser

    def has_view_permission(self, request, obj=None):
        return request.user.is_superuser

    def has_add_permission(self, request):
        return request.user.is_superuser

    def has_change_permission(self, request, obj=None):
        return request.user.is_superuser

    def has_delete_permission(self, request, obj=None):
        return request.user.is_superuser


logger = logging.getLogger("django")


@admin.register(VideoEncodePreset)
class VideoEncodePresetAdmin(ModelAdmin):
    """Admin interface for video encode presets."""

    list_display = ["display_name", "name", "width", "height", "fps", "video_bitrate_k", "audio_bitrate_k", "updated_at"]
    list_filter = ["vcodec", "acodec", "x264_preset", "x264_profile"]
    search_fields = ["name", "display_name", "description"]
    readonly_fields = ["created_at", "updated_at"]

    fieldsets = (
        (None, {"fields": ("name", "display_name", "description")}),
        (
            _("Video Settings"),
            {"fields": ("width", "height", "fps", "vcodec", "video_bitrate_k", "pix_fmt", "x264_preset", "x264_profile")},
        ),
        (_("Audio Settings"), {"fields": ("acodec", "audio_bitrate_k", "audio_sample_rate", "audio_channels")}),
        (_("Information"), {"fields": ("created_at", "updated_at")}),
    )

    def save_model(self, request, obj, form, change):
        """Auto-generate display_name if not provided and save to JSON file."""
        if not obj.display_name:
            obj.display_name = f"{obj.height}p ({obj.video_bitrate_k}k)"
        super().save_model(request, obj, form, change)

        # Export to JSON file after saving
        try:
            encode_dir = Path(settings.BASE_DIR) / "media_files" / "video_presets" / "encode"
            encode_dir.mkdir(parents=True, exist_ok=True)
            json_file = encode_dir / f"{obj.name}.json"
            with open(json_file, "w", encoding="utf-8") as f:
                json.dump(obj.to_json(), f, indent=2, ensure_ascii=False)
        except Exception as e:
            logger.error(f"Failed to save encode preset to JSON: {e}")


class InstagramOnlyMixin:
    """Hidden and closed unless the Reel Studio works and Instagram posting is on."""

    @staticmethod
    def _instagram_on() -> bool:
        try:
            return ToolsConfig.get_config().is_instagram_switched_on()
        except Exception:
            return False

    def has_module_permission(self, request):
        return self._instagram_on() and super().has_module_permission(request)

    def has_view_permission(self, request, obj=None):
        return self._instagram_on() and super().has_view_permission(request, obj)

    def has_add_permission(self, request):
        return self._instagram_on() and super().has_add_permission(request)

    def has_change_permission(self, request, obj=None):
        return self._instagram_on() and super().has_change_permission(request, obj)

    def has_delete_permission(self, request, obj=None):
        return self._instagram_on() and super().has_delete_permission(request, obj)


@admin.register(InstagramPartner)
class InstagramPartnerAdmin(InstagramOnlyMixin, ModelAdmin):
    """Partners whose reels are posted as an Instagram collab."""

    list_display = ['name', 'keywords', 'match_in', 'usernames', 'is_active']
    list_filter = ['is_active', 'match_in']
    search_fields = ['name', 'keywords', 'usernames']


@admin.register(ReelPost)
class ReelPostAdmin(InstagramOnlyMixin, ModelAdmin):
    """Instagram posts of rendered reels: check, approve, follow up."""

    list_display = ['filename', 'license_title', 'scheduled_at', 'status_badge',
                    'collaborators', 'instagram_link', 'facebook_column']
    list_filter = ['status', 'facebook_status', 'scheduled_at']
    search_fields = ['filename', 'caption', 'license__title', 'license__number']
    date_hierarchy = 'scheduled_at'
    raw_id_fields = ['license']
    actions = ['approve_action', 'publish_now_action', 'back_to_draft_action',
               'facebook_again_action']
    change_list_template = 'admin/tools/reelpost/change_list.html'
    readonly_fields = ['status', 'reel_preview', 'caption_info', 'approved_by', 'approved_at',
                       'instagram_link', 'published_at', 'media_id', 'container_id',
                       'error_message', 'created_at', 'updated_at',
                       'facebook_status', 'facebook_column', 'facebook_published_at',
                       'facebook_video_id', 'facebook_error']
    fieldsets = (
        (None, {
            'fields': ('status', 'error_message', 'filename', 'license', 'reel_preview'),
        }),
        (_('Post'), {
            'fields': ('caption', 'caption_info', 'collaborators', 'share_to_feed',
                       'thumb_offset_ms', 'scheduled_at'),
        }),
        (_('Instagram'), {
            'fields': ('approved_by', 'approved_at', 'instagram_link', 'published_at',
                       'media_id', 'container_id', 'created_at', 'updated_at'),
        }),
        (_('Facebook'), {
            'fields': ('facebook_status', 'facebook_column', 'facebook_published_at',
                       'facebook_video_id', 'facebook_error'),
            'description': _('Published on the Facebook page after Instagram, with the same '
                             'caption and without collab accounts.'),
        }),
    )

    def get_fieldsets(self, request, obj=None):
        """The Facebook section only where reels also go to the page, or went there."""
        fieldsets = super().get_fieldsets(request, obj)
        if not self._facebook_on() and not (obj and obj.facebook_status):
            fieldsets = [fs for fs in fieldsets if str(fs[0]) != str(_('Facebook'))]
        return fieldsets

    def get_list_display(self, request):
        columns = list(super().get_list_display(request))
        if not self._facebook_on():
            columns.remove('facebook_column')
        return columns

    @staticmethod
    def _facebook_on() -> bool:
        try:
            return ToolsConfig.get_config().is_facebook_configured()
        except Exception:
            return False

    def get_readonly_fields(self, request, obj=None):
        fields = list(super().get_readonly_fields(request, obj))
        if obj and obj.status in (ReelPost.STATUS_PUBLISHING, ReelPost.STATUS_PUBLISHED):
            # What is on Instagram (or on the way) can no longer be edited here.
            fields += ['filename', 'license', 'caption', 'collaborators', 'share_to_feed',
                       'thumb_offset_ms', 'scheduled_at']
        elif obj:
            fields.append('filename')
        return fields

    def save_model(self, request, obj, form, change):
        # An edited approved post needs a new approval.
        if change and obj.status == ReelPost.STATUS_APPROVED and form.changed_data:
            obj.status = ReelPost.STATUS_DRAFT
            obj.approved_by = None
            obj.approved_at = None
            messages.warning(request, _('The post was changed and is a draft again; approve it once more.'))
        super().save_model(request, obj, form, change)

    @admin.display(description=_('License'), ordering='license__number')
    def license_title(self, obj):
        if not obj.license:
            return '-'
        return f'{obj.license.number} {obj.license.title}'

    @admin.display(description=_('Status'), ordering='status')
    def status_badge(self, obj):
        colours = {
            ReelPost.STATUS_DRAFT: 'var(--ok-ink-3, #666)',
            ReelPost.STATUS_APPROVED: 'var(--ok-brand, #417690)',
            ReelPost.STATUS_PUBLISHING: 'var(--ok-warning-ink, #8a5a00)',
            ReelPost.STATUS_PUBLISHED: 'var(--ok-success-ink, #0a6b2d)',
            ReelPost.STATUS_FAILED: 'var(--ok-danger, #c62828)',
        }
        return format_html('<strong style="color:{}">{}</strong>',
                           colours.get(obj.status, 'inherit'), obj.get_status_display())

    @admin.display(description=_('Instagram link'))
    def instagram_link(self, obj):
        if not obj.permalink:
            return '-'
        return format_html('<a href="{}" target="_blank" rel="noopener">{}</a>',
                           obj.permalink, _('Open page'))

    @admin.display(description=_('Facebook'))
    def facebook_column(self, obj):
        if obj.facebook_permalink:
            return format_html('<a href="{}" target="_blank" rel="noopener">{}</a>',
                               obj.facebook_permalink, _('Open page'))
        if not obj.facebook_status:
            return '-'
        colour = {
            ReelPost.FACEBOOK_FAILED: 'var(--ok-danger, #c62828)',
            ReelPost.FACEBOOK_SKIPPED: 'var(--ok-warning-ink, #8a5a00)',
        }.get(obj.facebook_status, 'inherit')
        return format_html('<span style="color:{}" title="{}">{}</span>', colour,
                           obj.facebook_error, obj.get_facebook_status_display())

    @admin.display(description=_('Reel'))
    def reel_preview(self, obj):
        if not obj or not obj.filename:
            return '-'
        url = reverse('tools:reel_output_stream', args=[obj.filename])
        return format_html(
            '<video src="{}" controls preload="metadata" style="max-height:420px;max-width:100%;'
            'border-radius:8px;background:#000"></video>', url)

    @admin.display(description=_('Length'))
    def caption_info(self, obj):
        import re

        caption = (obj.caption if obj else '') or ''
        text = _('%(chars)s of %(max_chars)s characters, %(tags)s of %(max_tags)s hashtags') % {
            'chars': len(caption), 'max_chars': ReelPost.CAPTION_MAX_LENGTH,
            'tags': len(re.findall(r'#\w', caption)), 'max_tags': ReelPost.MAX_HASHTAGS,
        }
        late = ['{%s}' % k for k in ('sendetermin', 'uhrzeit', 'mediathek') if '{%s}' % k in caption]
        if late:
            text += '. ' + str(_('%(placeholders)s are filled in when the post is published '
                                 '(broadcast day and time from the plan, Mediathek link).')) % {
                'placeholders': ', '.join(late)}
        return text

    def _may_publish(self, request):
        if request.user.has_perm('tools.publish_reelpost'):
            return True
        self.message_user(request, _('You may not approve or publish reels.'),
                          level=messages.ERROR)
        return False

    def _approve(self, request, queryset, *, now):
        from django.core.exceptions import ValidationError

        from .reel_posts import approve
        if not self._may_publish(request):
            return
        done = 0
        for post in queryset.filter(status__in=[ReelPost.STATUS_DRAFT, ReelPost.STATUS_FAILED,
                                                ReelPost.STATUS_APPROVED]):
            try:
                approve(post, request.user, now=now)
            except ValidationError as exc:
                self.message_user(request, '%s: %s' % (post, '; '.join(exc.messages)),
                                  level=messages.ERROR)
                continue
            done += 1
            if self._facebook_on():
                from .reel_posts import facebook_problem
                problem = facebook_problem(post)
                if problem:
                    self.message_user(request, _('%(post)s goes to Instagram only: %(reason)s') % {
                        'post': post, 'reason': problem}, level=messages.WARNING)
        if not done:
            return
        if now:
            from .tasks import publish_due_reel_posts
            publish_due_reel_posts.delay()
            self.message_user(request, _('%(count)s post(s) are being published now.') % {'count': done})
        else:
            self.message_user(request, _('%(count)s post(s) approved; they are published at their time.') % {
                'count': done})

    @admin.action(description=_('Approve (publish at its time)'))
    def approve_action(self, request, queryset):
        self._approve(request, queryset, now=False)

    @admin.action(description=_('Publish now'))
    def publish_now_action(self, request, queryset):
        self._approve(request, queryset, now=True)

    def get_urls(self):
        urls = [
            path('create-drafts/', self.admin_site.admin_view(self.create_drafts_view),
                 name='tools_reelpost_create_drafts'),
        ]
        return urls + super().get_urls()

    def create_drafts_view(self, request):
        """Drafts for reels rendered before posting was switched on (POST only)."""
        from django.core.exceptions import PermissionDenied
        from django.http import HttpResponseNotAllowed

        from .reel_posts import drafts_for_existing_reels
        if request.method != 'POST':
            return HttpResponseNotAllowed(['POST'])
        if not self.has_add_permission(request):
            raise PermissionDenied
        created = drafts_for_existing_reels()
        if created:
            self.message_user(request, _('%(count)s draft(s) created.') % {'count': len(created)})
        else:
            self.message_user(request, _('No new drafts: every finished reel from today on already has a post.'),
                              level=messages.WARNING)
        return redirect('admin:tools_reelpost_changelist')

    @admin.action(description=_('Publish on Facebook again'))
    def facebook_again_action(self, request, queryset):
        from .tasks import publish_reel_to_facebook
        if not self._may_publish(request):
            return
        if not self._facebook_on():
            self.message_user(request, _('Facebook posting is switched off or not configured.'),
                              level=messages.ERROR)
            return
        posts = queryset.filter(status=ReelPost.STATUS_PUBLISHED, facebook_status__in=[
            ReelPost.FACEBOOK_FAILED, ReelPost.FACEBOOK_SKIPPED, ''])
        count = 0
        for post in posts:
            if not post.facebook_status:
                post.facebook_status = ReelPost.FACEBOOK_FAILED
                post.save(update_fields=['facebook_status', 'updated_at'])
            publish_reel_to_facebook.delay(post.pk, retry=True)
            count += 1
        if count:
            self.message_user(request, _('%(count)s reel(s) are being published on Facebook.') % {
                'count': count})
        else:
            self.message_user(request, _('Only reels published on Instagram and not on Facebook yet '
                                         'can be sent to Facebook.'), level=messages.WARNING)

    @admin.action(permissions=['change'], description=_('Back to draft'))
    def back_to_draft_action(self, request, queryset):
        from .reel_posts import back_to_draft
        count = 0
        for post in queryset.filter(status__in=[ReelPost.STATUS_APPROVED, ReelPost.STATUS_FAILED]):
            back_to_draft(post)
            count += 1
        self.message_user(request, _('%(count)s post(s) are drafts again.') % {'count': count})
