"""Models for the Tools module."""

from datetime import time
from datetime import timedelta
from django.conf import settings
from django.core.validators import FileExtensionValidator
from django.core.validators import RegexValidator
from django.db import IntegrityError
from django.db import models
from django.db import transaction
from django.db.models.functions import Lower
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from ok_tools.jobs import JobMarks
from pathlib import Path
import json
import unicodedata
import uuid


AUTH_USER = settings.AUTH_USER_MODEL  # Reel has a field called settings


def slideshow_media_upload_path(instance, filename):
    """Generate upload path for slideshow media files."""
    if instance.project:
        return f"tools/slideshow/{instance.project.id}/media/{filename}"
    return f"tools/library/media/{filename}"


def slideshow_audio_upload_path(instance, filename):
    """Generate upload path for slideshow audio files."""
    if instance.project:
        return f"tools/slideshow/{instance.project.id}/audio/{filename}"
    return f"tools/library/audio/{filename}"


def slideshow_output_path(instance, filename):
    """Generate output path for generated slideshow videos."""
    return f"tools/slideshow/{instance.id}/output/{filename}"


def audio_normalize_input_upload_path(instance, filename):
    """Generate upload path for audio normalize input files."""
    # Keep original filename. Avoid prefixes; use a _vN suffix only if needed.
    # This is best-effort and assumes local FileSystemStorage under MEDIA_ROOT.
    filename = Path(filename).name
    ext = Path(filename).suffix
    safe_stem = Path(filename).stem
    rel_dir = Path("tools/audio_normalize/input")

    media_root = Path(getattr(settings, "MEDIA_ROOT", "media/"))
    if media_root.is_absolute():
        media_root_abs = media_root
    else:
        base_dir = Path(getattr(settings, "BASE_DIR", Path.cwd()))
        media_root_abs = base_dir / media_root

    base = media_root_abs / rel_dir
    candidate = rel_dir / f"{safe_stem}{ext}"
    if not (base / f"{safe_stem}{ext}").exists():
        return str(candidate).replace("\\", "/")

    for i in range(1, 100):
        name = f"{safe_stem}_v{i}{ext}"
        if not (base / name).exists():
            return str(rel_dir / name).replace("\\", "/")

    token = uuid.uuid4().hex[:8]
    return str(rel_dir / f"{safe_stem}_v{token}{ext}").replace("\\", "/")


def audio_normalize_output_upload_path(instance, filename):
    """Generate upload path for audio normalize output files."""
    return f"tools/audio_normalize/{instance.id}/output/{filename}"


def _values(instance, skip) -> dict:
    """Field values for a copy of ``instance``, without its key and ``skip``."""
    return {
        field.name: getattr(instance, field.name)
        for field in instance._meta.concrete_fields
        if not field.primary_key and field.name not in skip}


def staff_name(user) -> str:
    """Name of a staff member as shown to colleagues."""
    if user is None:
        return str(_('Deleted account'))
    profile = getattr(user, 'profile', None)
    name = f'{profile.first_name or ""} {profile.last_name or ""}'.strip() if profile else ''
    return name or str(user)


def clean_text(text: str, lines: int = 1) -> str:
    """Text for a slide: no stray spaces, at most ``lines`` lines.

    Umlauts pasted from a Mac may consist of two characters; the font needs one.
    """
    rows = [' '.join(row.split()) for row in unicodedata.normalize('NFC', text).splitlines()]
    rows = [row for row in rows if row]
    return '\n'.join([*rows[:lines - 1], ' '.join(rows[lines - 1:])]).strip()


validate_colour = RegexValidator(r'^#[0-9a-fA-F]{6}\Z', _('Please choose a colour.'))


class LibraryFolder(models.Model):
    """A folder of the shared slideshow library; there is one level only."""

    KIND_CHOICES = [
        ('media', _('Pictures and videos')),
        ('audio', _('Music')),
    ]

    kind = models.CharField(
        max_length=10,
        choices=KIND_CHOICES,
        verbose_name=_('Kind'),
    )
    name = models.CharField(
        max_length=80,
        verbose_name=_('Name'),
    )
    # Filled by tools.services.user_pictures; nobody renames or deletes it.
    is_for_users = models.BooleanField(default=False, editable=False)

    USERS_NAME = 'Von Nutzern'

    class Meta:
        verbose_name = _('Library folder')
        verbose_name_plural = _('Library folders')
        ordering = [Lower('name')]
        constraints = [
            models.UniqueConstraint(
                'kind', Lower('name'),
                name='tools_libraryfolder_name',
                violation_error_message=_('There is already a folder with this name.')),
            models.UniqueConstraint(
                'is_for_users', condition=models.Q(is_for_users=True),
                name='tools_libraryfolder_one_for_users'),
        ]

    def __str__(self):
        """Return string representation."""
        return str(_('From users')) if self.is_for_users else self.name

    @classmethod
    def for_users(cls) -> 'LibraryFolder':
        """The folder with the pictures of users; made when it is needed first.

        A folder the staff already gave this name is used for it.
        """
        folder = cls.objects.filter(is_for_users=True).first()
        if folder is None:
            try:
                with transaction.atomic():
                    if not cls.objects.filter(kind='media', name__iexact=cls.USERS_NAME).update(is_for_users=True):
                        cls.objects.create(kind='media', name=cls.USERS_NAME, is_for_users=True)
            except IntegrityError:
                pass  # another process was faster
            folder = cls.objects.get(is_for_users=True)
        return folder


class SlideshowProject(JobMarks):
    """Model representing a slideshow project."""

    JOB_BUSY = {'status': 'processing'}
    JOB_FAILED = {'status': 'failed'}
    JOB_SINCE = 'updated_at'

    BUSY_HOURS = 12
    # An editor whose page is closed or offline gives the slideshow free.
    EDITOR_SECONDS = 120

    STATUS_CHOICES = [
        ('draft', _('Draft')),
        ('processing', _('Processing')),
        ('completed', _('Completed')),
        ('failed', _('Failed')),
    ]
    
    TRANSITION_CHOICES = [
        ('fade', _('Crossfade')),
        ('fadeblack', _('Fade to Black')),
        ('fadewhite', _('Fade to White')),
        ('wipeleft', _('Wipe Left')),
        ('wiperight', _('Wipe Right')),
        ('wipeup', _('Wipe Up')),
        ('wipedown', _('Wipe Down')),
        ('slideleft', _('Slide Left')),
        ('slideright', _('Slide Right')),
        ('slideup', _('Slide Up')),
        ('slidedown', _('Slide Down')),
        ('smoothleft', _('Smooth Left')),
        ('smoothright', _('Smooth Right')),
        ('circleopen', _('Circle Open')),
        ('circleclose', _('Circle Close')),
        ('radial', _('Radial')),
        ('random', _('Random')),
    ]
    # Offered first; the others stand below "More".
    CALM_TRANSITIONS = ('fade', 'fadeblack', 'fadewhite', 'smoothleft', 'smoothright')

    BACKGROUND_CHOICES = [
        ('blur', _('Blurred copy')),
        ('black', _('Black')),
        ('color', _('Own colour')),
        ('crop', _('Fill the picture, cut the edges')),
    ]
    CAPTION_STYLE_CHOICES = [
        ('box', _('On a dark plate')),
        ('shadow', _('Text with shadow')),
        ('large', _('Large in the centre')),
    ]
    CAPTION_POSITION_CHOICES = [
        ('left', _('Bottom left')),
        ('center', _('Bottom centre')),
    ]
    LOGO_CORNER_CHOICES = [
        ('', _('No logo')),
        ('top_left', _('Top Left')),
        ('top_right', _('Top Right')),
        ('bottom_left', _('Bottom Left')),
        ('bottom_right', _('Bottom Right')),
    ]

    DURATION_MODE_CHOICES = [
        ('music', _('By Music Duration')),
        ('images', _('By Image Duration')),
    ]

    AUDIO_TRIM_MODE_CHOICES = [
        ('fade', _('Fade Out')),
        ('trim', _('Trim to Fit')),
    ]
    
    # Basic info
    name = models.CharField(
        max_length=255,
        verbose_name=_('Project Name'),
        help_text=_('Name of the slideshow project')
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        # All staff work on it, so it outlives the account of its author.
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='slideshow_projects',
        verbose_name=_('Created By')
    )
    # Who had the video made; all staff work on a slideshow.
    started_by = models.ForeignKey(
        AUTH_USER, null=True, blank=True, editable=False, on_delete=models.SET_NULL, related_name='+')
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default='draft',
        db_index=True,
        verbose_name=_('Status')
    )
    
    # Video settings
    slide_duration = models.FloatField(
        default=20.0,
        verbose_name=_('Slide Duration (seconds)'),
        help_text=_('Duration of each slide in seconds')
    )
    fps = models.IntegerField(
        default=25,
        verbose_name=_('FPS'),
        help_text=_('Frames per second')
    )
    width = models.IntegerField(
        default=1920,
        verbose_name=_('Width'),
        help_text=_('Video width in pixels')
    )
    height = models.IntegerField(
        default=1080,
        verbose_name=_('Height'),
        help_text=_('Video height in pixels')
    )
    
    # Transition settings
    use_transitions = models.BooleanField(
        default=True,
        verbose_name=_('Use Transitions'),
        help_text=_('Enable transitions between slides')
    )
    transition_type = models.CharField(
        max_length=20,
        choices=TRANSITION_CHOICES,
        default='fade',
        verbose_name=_('Transition Type')
    )
    transition_duration = models.FloatField(
        default=2.0,
        verbose_name=_('Transition Duration (seconds)'),
        help_text=_('Duration of transitions in seconds')
    )

    # Design
    background = models.CharField(
        max_length=10,
        choices=BACKGROUND_CHOICES,
        default='blur',
        verbose_name=_('Background'),
        help_text=_('Behind pictures that do not fill the frame')
    )
    background_color = models.CharField(
        max_length=7,
        default='#1f3a4d',
        validators=[validate_colour],
        verbose_name=_('Colour')
    )
    zoom = models.BooleanField(
        default=False,
        verbose_name=_('Slow zoom'),
        help_text=_('Pictures slowly come closer and move away in turn')
    )
    caption_style = models.CharField(
        max_length=10,
        choices=CAPTION_STYLE_CHOICES,
        default='box',
        verbose_name=_('Style of the captions')
    )
    caption_position = models.CharField(
        max_length=10,
        choices=CAPTION_POSITION_CHOICES,
        default='left',
        verbose_name=_('Place of the captions')
    )
    logo_corner = models.CharField(
        max_length=15,
        choices=LOGO_CORNER_CHOICES,
        default='',
        blank=True,
        verbose_name=_('Logo')
    )
    
    # Encoding settings
    video_bitrate = models.CharField(
        max_length=20,
        default='5M',
        verbose_name=_('Video Bitrate'),
        help_text=_('Video bitrate (e.g., 5M, 10M)')
    )
    audio_bitrate = models.CharField(
        max_length=20,
        default='256k',
        verbose_name=_('Audio Bitrate'),
        help_text=_('Audio bitrate (e.g., 128k, 256k)')
    )
    video_codec = models.CharField(
        max_length=50,
        blank=True,
        verbose_name=_('Video Codec'),
        help_text=_('Video codec (auto-detect if empty)')
    )

    # Duration mode settings
    duration_mode = models.CharField(
        max_length=10,
        choices=DURATION_MODE_CHOICES,
        default='music',
        verbose_name=_('Duration Mode'),
        help_text=_('Calculate video length by music or by image duration')
    )
    audio_trim_mode = models.CharField(
        max_length=10,
        choices=AUDIO_TRIM_MODE_CHOICES,
        default='fade',
        verbose_name=_('Audio Trim Mode'),
        help_text=_('How to handle audio when images are shorter than music')
    )
    
    # Output
    output_file = models.FileField(
        upload_to=slideshow_output_path,
        null=True,
        blank=True,
        verbose_name=_('Output Video File')
    )
    error_message = models.TextField(
        blank=True,
        verbose_name=_('Error Message'),
        help_text=_('Error message if generation failed')
    )
    
    # Duration mode settings
    DURATION_MODE_CHOICES = [
        ('music', _('By Music Duration')),
        ('images', _('By Image Duration')),
    ]
    duration_mode = models.CharField(
        max_length=10,
        choices=DURATION_MODE_CHOICES,
        default='music',
        verbose_name=_('Duration Mode'),
        help_text=_('How to calculate video duration')
    )
    AUDIO_TRIM_MODE_CHOICES = [
        ('fade', _('Fade Out')),
        ('trim', _('Trim to Fit')),
    ]
    audio_trim_mode = models.CharField(
        max_length=10,
        choices=AUDIO_TRIM_MODE_CHOICES,
        default='fade',
        verbose_name=_('Audio Trim Mode'),
        help_text=_('What to do when images are shorter than music')
    )
    
    # Last change of what the video shows; the name and "Keep" do not count.
    edited_at = models.DateTimeField(null=True, blank=True, editable=False)

    # The open page that edits the slideshow, see tools.editor_api.
    editor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        related_name='+',
        null=True,
        blank=True,
        editable=False,
    )
    editor_token = models.CharField(max_length=36, blank=True, editable=False)
    editor_seen_at = models.DateTimeField(null=True, blank=True, editable=False)

    # Short sample in low quality, removed after a day.
    preview_file = models.FileField(max_length=200, blank=True, editable=False)
    preview_status = models.CharField(max_length=10, blank=True, editable=False)
    preview_error = models.TextField(blank=True, editable=False)
    preview_at = models.DateTimeField(null=True, blank=True, editable=False)

    keep = models.BooleanField(
        default=False,
        verbose_name=_('Keep'),
        help_text=_('The automatic cleanup does not delete this project')
    )

    # Timestamps
    created_at = models.DateTimeField(
        auto_now_add=True,
        db_index=True,
        verbose_name=_('Created At')
    )
    updated_at = models.DateTimeField(
        auto_now=True,
        verbose_name=_('Updated At')
    )
    completed_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name=_('Completed At')
    )
    
    class Meta:
        verbose_name = _('Slideshow Project')
        verbose_name_plural = _('Slideshow Projects')
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['created_by', 'status']),
            models.Index(fields=['status', 'created_at']),
        ]
    
    def __str__(self):
        """Return string representation."""
        return f"{self.name} ({self.get_status_display()})"
    
    @property
    def author_name(self) -> str:
        """Name of the author as shown to the staff."""
        return staff_name(self.created_by)

    def slides(self):
        """The slides as they are shown; removed ones can still be brought back."""
        return self.media_files.filter(removed_at=None).order_by('order', 'pk')

    def last_order(self) -> int:
        """Order number after which new slides are added."""
        return self.media_files.aggregate(last=models.Max('order'))['last'] or 0

    @property
    def editor_name(self) -> str:
        """Who edits the slideshow on an open page now; empty if nobody does."""
        if not self.editor_id or not self.editor_token or not self.editor_seen_at:
            return ''
        limit = timezone.now() - timedelta(seconds=self.EDITOR_SECONDS)
        return staff_name(self.editor) if self.editor_seen_at > limit else ''

    def claim(self, user, token: str, take: bool = False) -> bool:
        """Let a page edit the slideshow unless another one does."""
        now = timezone.now()
        free = models.Q(editor_token__in=('', token)) | models.Q(editor_seen_at=None) | models.Q(
            editor_seen_at__lte=now - timedelta(seconds=self.EDITOR_SECONDS))
        return bool(token) and bool(
            type(self).objects.filter(pk=self.pk).filter(models.Q() if take else free).update(
                editor=user, editor_token=token, editor_seen_at=now))

    def renew(self, token: str) -> bool:
        """Note that the page is still open; False if it is not the editor."""
        return bool(type(self).objects.filter(pk=self.pk, editor_token=token).update(
            editor_seen_at=timezone.now()))

    def release(self, token: str) -> None:
        """The page was closed."""
        type(self).objects.filter(pk=self.pk, editor_token=token).update(
            editor=None, editor_token='', editor_seen_at=None)

    @property
    def changed_after_render(self) -> bool:
        """Whether the finished video no longer shows the current state."""
        return bool(
            self.output_file and self.completed_at
            and self.edited_at and self.edited_at > self.completed_at)

    @property
    def is_preview_busy(self) -> bool:
        """Whether a sample is being made; a lost one blocks for an hour."""
        return bool(
            self.preview_status == 'processing' and self.preview_at
            and self.preview_at > timezone.now() - timedelta(hours=1))

    def can_be_deleted_by(self, user) -> bool:
        """All staff work on every slideshow; only the author and admins delete it."""
        return user.is_superuser or self.created_by_id == user.pk

    def copy_for(self, user) -> 'SlideshowProject':
        """Copy the settings, slides and music; the files themselves are shared."""
        copy = type(self)(created_by=user, **_values(self, (
            'created_by', 'started_by', 'status', 'output_file', 'error_message', 'keep',
            *(field.name for field in JobMarks._meta.fields),
            'created_at', 'updated_at', 'completed_at', 'edited_at',
            'editor', 'editor_token', 'editor_seen_at',
            'preview_file', 'preview_status', 'preview_error', 'preview_at')))
        limit = self._meta.get_field('name').max_length
        copy.name = _('Copy of {name}').format(name=self.name)[:limit]
        with transaction.atomic():
            copy.save()
            for item in (*self.slides(), *self.audio_files.all()):
                type(item).objects.create(
                    project=copy, is_library=False,
                    **_values(item, ('project', 'is_library', 'folder', 'uploaded_at', 'created_at')))
        return copy

    @property
    def media_count(self):
        """Return count of media files."""
        return self.slides().count()
    
    @property
    def is_busy(self) -> bool:
        """Whether a render is queued or running.

        A render that was lost, e.g. with a restarted worker, would lock the
        project forever; after ``BUSY_HOURS`` it can be changed again.
        """
        return (
            self.status == 'processing'
            and self.updated_at > timezone.now() - timedelta(hours=self.BUSY_HOURS))

    def touch(self) -> None:
        """Note a change of what the video shows; the cleanup goes by it, too."""
        self.updated_at = self.edited_at = timezone.now()
        type(self).objects.filter(pk=self.pk).update(
            updated_at=self.updated_at, edited_at=self.edited_at)

    @property
    def has_audio(self):
        """Check if project has audio file."""
        return self.audio_files.filter(project=self).exists()


class SlideshowMedia(models.Model):
    """Model representing media files (images/videos) for slideshow."""
    
    MEDIA_TYPE_CHOICES = [
        ('image', _('Image')),
        ('video', _('Video')),
        ('title', _('Title slide')),
    ]
    ZOOM_CHOICES = [
        ('', _('As in the slideshow')),
        ('none', _('No zoom')),
        ('in', _('Come closer')),
        ('out', _('Move away')),
    ]
    
    project = models.ForeignKey(
        SlideshowProject,
        on_delete=models.CASCADE,
        related_name='media_files',
        null=True,
        blank=True,
        verbose_name=_('Project'),
        help_text=_('Project this media belongs to (null for library files)')
    )
    file = models.FileField(
        upload_to=slideshow_media_upload_path,
        blank=True,  # a title slide on a plain colour has none
        verbose_name=_('Media File'),
        validators=[
            FileExtensionValidator(
                allowed_extensions=['jpg', 'jpeg', 'png', 'mp4', 'mov', 'avi', 'mkv', 'webm', 'flv', 'wmv', 'm4v']
            )
        ]
    )
    name = models.CharField(
        max_length=255,
        blank=True,
        verbose_name=_('Name'),
        help_text=_('Name of the media file')
    )
    media_type = models.CharField(
        max_length=10,
        choices=MEDIA_TYPE_CHOICES,
        verbose_name=_('Media Type')
    )
    order = models.IntegerField(
        default=0,
        verbose_name=_('Order'),
        help_text=_('Order in slideshow sequence')
    )
    duration_override = models.FloatField(
        null=True,
        blank=True,
        verbose_name=_('Duration Override (seconds)'),
        help_text=_('Override default slide duration for this file')
    )
    caption = models.CharField(max_length=160, blank=True, verbose_name=_('Caption'))
    # Empty: as set for the slideshow. A title slide uses only the colour.
    background = models.CharField(
        max_length=10,
        choices=SlideshowProject.BACKGROUND_CHOICES,
        blank=True,
        verbose_name=_('Background')
    )
    background_color = models.CharField(
        max_length=7,
        blank=True,
        validators=[validate_colour],
        verbose_name=_('Colour')
    )
    zoom = models.CharField(
        max_length=5,
        choices=ZOOM_CHOICES,
        blank=True,
        verbose_name=_('Zoom')
    )
    # Only on title slides.
    title = models.CharField(max_length=120, blank=True, verbose_name=_('Title'))
    subtitle = models.CharField(max_length=160, blank=True, verbose_name=_('Subtitle'))

    # Removed in the editor; deleted for good a day later.
    removed_at = models.DateTimeField(null=True, blank=True, editable=False)
    is_library = models.BooleanField(
        default=False,
        verbose_name=_('Library File'),
        help_text=_('Is this a library media file available to all projects?')
    )
    folder = models.ForeignKey(
        LibraryFolder,
        on_delete=models.PROTECT,
        related_name='media_files',
        null=True,
        blank=True,
        verbose_name=_('Folder'),
        help_text=_('Folder in the library')
    )
    uploaded_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name=_('Uploaded At')
    )
    
    class Meta:
        verbose_name = _('Slideshow Media')
        verbose_name_plural = _('Slideshow Media')
        ordering = ['project', 'order', 'uploaded_at']
        indexes = [
            models.Index(fields=['project', 'order']),
            models.Index(fields=['is_library', 'media_type']),
        ]
    
    def __str__(self):
        """Return string representation."""
        if self.project:
            return f"{self.project.name} - {Path(self.file.name).name} ({self.order})"
        return f"{self.name or Path(self.file.name).name} (Library)"
    
    def get_file_url(self):
        """Get file URL, handling mounted storage paths."""
        from django.urls import reverse

        if not self.file:
            return ''
        # Use tools_media_stream for files that might be in mounted storage
        return reverse('tools:media_stream', args=[self.file.name])
    
    def save(self, *args, **kwargs):
        """Auto-detect media type on save and set default name."""
        if not self.media_type:
            ext = Path(self.file.name).suffix.lower()
            if ext in ['.jpg', '.jpeg', '.png']:
                self.media_type = 'image'
            elif ext in ['.mp4', '.mov', '.avi', '.mkv', '.webm', '.flv', '.wmv', '.m4v']:
                self.media_type = 'video'
        
        # Set default name if not provided
        if not self.name and self.file:
            self.name = Path(self.file.name).stem
        
        super().save(*args, **kwargs)


class UserPicture(models.Model):
    """Where a picture in the folder "From users" comes from.

    It stays when the staff delete the copy, so that the copy does not return
    by itself. The licenses app is optional: keys instead of relations.
    """

    media = models.OneToOneField(
        SlideshowMedia, on_delete=models.SET_NULL, null=True, related_name='user_picture')
    nextcloud_file = models.PositiveBigIntegerField(unique=True)
    license = models.PositiveBigIntegerField()
    # Shown once the license is deleted.
    number = models.PositiveBigIntegerField()
    title = models.CharField(max_length=255)

    def __str__(self):
        """Return string representation."""
        return f'{self.number} {self.title}'


class SlideshowAudio(models.Model):
    """Model representing audio files for slideshow background music."""
    
    project = models.ForeignKey(
        SlideshowProject,
        on_delete=models.CASCADE,
        related_name='audio_files',
        null=True,
        blank=True,
        verbose_name=_('Project'),
        help_text=_('Project this audio belongs to (null for library files)')
    )
    file = models.FileField(
        upload_to=slideshow_audio_upload_path,
        verbose_name=_('Audio File'),
        validators=[
            FileExtensionValidator(
                allowed_extensions=['mp3', 'wav', 'm4a', 'flac', 'ogg']
            )
        ]
    )
    name = models.CharField(
        max_length=255,
        verbose_name=_('Name'),
        help_text=_('Name of the audio track')
    )
    duration = models.FloatField(
        null=True,
        blank=True,
        verbose_name=_('Duration (seconds)'),
        help_text=_('Duration of audio in seconds')
    )
    is_library = models.BooleanField(
        default=False,
        verbose_name=_('Library File'),
        help_text=_('Is this a library audio file available to all projects?')
    )
    folder = models.ForeignKey(
        LibraryFolder,
        on_delete=models.PROTECT,
        related_name='audio_files',
        null=True,
        blank=True,
        verbose_name=_('Folder'),
        help_text=_('Folder in the library')
    )
    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name=_('Created At')
    )
    
    class Meta:
        verbose_name = _('Slideshow Audio')
        verbose_name_plural = _('Slideshow Audio')
        ordering = ['name']
        indexes = [
            models.Index(fields=['project', 'is_library']),
        ]
    
    def __str__(self):
        """Return string representation."""
        if self.project:
            return f"{self.project.name} - {self.name}"
        return f"{self.name} (Library)"
    
    def get_file_url(self):
        """Get file URL, handling mounted storage paths."""
        from django.urls import reverse

        # Use tools_media_stream for files that might be in mounted storage
        return reverse('tools:media_stream', args=[self.file.name])


class VideoEncodePreset(models.Model):
    """
    Video encoding preset (resolution/codec/bitrate).

    Moved from `media_files` to `tools`, table kept as `media_files_videoencodepreset`.
    """

    name = models.CharField(
        max_length=255,
        unique=True,
        verbose_name=_("Preset Name"),
        help_text=_('Unique name for this encoding preset (e.g., "1080p25_9000k")'),
    )
    display_name = models.CharField(
        max_length=255,
        blank=True,
        verbose_name=_("Display Name"),
        help_text=_("Human-readable name shown in UI (auto-generated if empty)"),
    )
    description = models.TextField(
        blank=True,
        verbose_name=_("Description"),
        help_text=_("Optional description of this encoding preset"),
    )

    width = models.IntegerField(verbose_name=_("Width"), help_text=_("Video width in pixels"))
    height = models.IntegerField(verbose_name=_("Height"), help_text=_("Video height in pixels"))
    fps = models.IntegerField(verbose_name=_("FPS"), help_text=_("Frames per second"))

    vcodec = models.CharField(
        max_length=50,
        default="libx264",
        verbose_name=_("Video Codec"),
        help_text=_('Video codec (e.g., "libx264")'),
    )
    video_bitrate_k = models.IntegerField(
        default=9000,
        verbose_name=_("Video Bitrate (kbps)"),
        help_text=_("Video bitrate in kilobits per second"),
    )

    acodec = models.CharField(
        max_length=50,
        default="aac",
        verbose_name=_("Audio Codec"),
        help_text=_('Audio codec (e.g., "aac")'),
    )
    audio_bitrate_k = models.IntegerField(
        default=192,
        verbose_name=_("Audio Bitrate (kbps)"),
        help_text=_("Audio bitrate in kilobits per second"),
    )
    audio_sample_rate = models.IntegerField(
        default=48000,
        verbose_name=_("Audio Sample Rate (Hz)"),
        help_text=_("Audio sample rate in Hz"),
    )
    audio_channels = models.IntegerField(
        default=2,
        verbose_name=_("Audio Channels"),
        help_text=_("Number of audio channels"),
    )

    pix_fmt = models.CharField(
        max_length=50,
        default="yuv420p",
        verbose_name=_("Pixel Format"),
        help_text=_('Pixel format (e.g., "yuv420p")'),
    )
    x264_preset = models.CharField(
        max_length=50,
        default="veryfast",
        verbose_name=_("x264 Preset"),
        help_text=_('x264 encoding preset (e.g., "veryfast", "medium", "slow")'),
    )
    x264_profile = models.CharField(
        max_length=50,
        default="high",
        verbose_name=_("x264 Profile"),
        help_text=_('x264 profile (e.g., "baseline", "main", "high")'),
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _("Video Encode Preset")
        verbose_name_plural = _("Video Encode Presets")
        ordering = ["name"]
        db_table = "media_files_videoencodepreset"

    def __str__(self):
        if self.display_name:
            return self.display_name
        return f"{self.height}p ({self.video_bitrate_k}k)"

    def save(self, *args, **kwargs):
        if not self.display_name:
            self.display_name = f"{self.height}p ({self.video_bitrate_k}k)"
        super().save(*args, **kwargs)

    def to_json(self) -> dict:
        """Export preset to JSON format compatible with the rendering system."""
        return {
            "name": self.name,
            "width": self.width,
            "height": self.height,
            "fps": self.fps,
            "vcodec": self.vcodec,
            "acodec": self.acodec,
            "video_bitrate_k": self.video_bitrate_k,
            "audio_bitrate_k": self.audio_bitrate_k,
            "audio_sample_rate": self.audio_sample_rate,
            "audio_channels": self.audio_channels,
            "pix_fmt": self.pix_fmt,
            "x264_preset": self.x264_preset,
            "x264_profile": self.x264_profile,
        }


class ToolsConfig(models.Model):
    """Configuration for tools module (singleton)."""

    REEL_REMINDER_TASK_NAME = 'tools.tasks.send_daily_reel_reminder'
    
    # Storage paths
    storage_path_storage = models.ForeignKey(
        'media_files.StorageLocation',
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='+',
        verbose_name=_('Storage Path (Storage Location)'),
        help_text=_('Optional. Storage location for uploads. Overrides the path below when set.'),
    )
    storage_path = models.CharField(
        max_length=500,
        verbose_name=_('Storage Path'),
        help_text=_('Required when no Storage Location is selected. Base path for storing uploaded media files.')
    )
    output_path_storage = models.ForeignKey(
        'media_files.StorageLocation',
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='+',
        verbose_name=_('Output Path (Storage Location)'),
        help_text=_('Optional. Storage location for generated videos. Overrides the path below when set.'),
    )
    output_path = models.CharField(
        max_length=500,
        verbose_name=_('Output Path'),
        help_text=_('Required when no Storage Location is selected. Base path for storing generated videos.')
    )
    
    # Upload limits
    max_upload_size = models.IntegerField(
        default=500,
        verbose_name=_('Max Upload Size (MB)'),
        help_text=_('Maximum file upload size in megabytes')
    )
    
    # Allowed formats
    allowed_image_formats = models.CharField(
        max_length=100,
        default='jpg,jpeg,png',
        verbose_name=_('Allowed Image Formats'),
        help_text=_('Comma-separated list of allowed image extensions')
    )
    allowed_video_formats = models.CharField(
        max_length=200,
        default='mp4,mov,avi,mkv,webm,flv,wmv,m4v',
        verbose_name=_('Allowed Video Formats'),
        help_text=_('Comma-separated list of allowed video extensions')
    )
    allowed_audio_formats = models.CharField(
        max_length=100,
        default='mp3,wav,m4a,flac,ogg',
        verbose_name=_('Allowed Audio Formats'),
        help_text=_('Comma-separated list of allowed audio extensions')
    )
    
    # FFmpeg paths
    ffmpeg_path = models.CharField(
        max_length=500,
        default='ffmpeg',
        verbose_name=_('FFmpeg Path'),
        help_text=_('Path to ffmpeg executable')
    )
    ffprobe_path = models.CharField(
        max_length=500,
        default='ffprobe',
        verbose_name=_('FFprobe Path'),
        help_text=_('Path to ffprobe executable')
    )

    # Audio normalize settings
    audio_normalize_input_storage = models.ForeignKey(
        'media_files.StorageLocation',
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='+',
        verbose_name=_('Audio Normalize Input Storage'),
        help_text=_('Optional. Storage location for input base path. Overrides the path below when set.'),
    )
    audio_normalize_input_path = models.CharField(
        max_length=500,
        default='',
        blank=True,
        verbose_name=_('Audio Normalize Input Path'),
        help_text=_('Base path when no storage is selected. Used for upload dedup and similar. Can be empty.')
    )
    audio_normalize_output_storage = models.ForeignKey(
        'media_files.StorageLocation',
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='+',
        verbose_name=_('Audio Normalize Output Storage'),
        help_text=_('Optional. Storage location for output directory. Overrides the path below when set.'),
    )
    audio_normalize_output_path = models.CharField(
        max_length=500,
        default='',
        blank=True,
        verbose_name=_('Audio Normalize Output Path'),
        help_text=_(
            'Base path when no storage is selected. Empty = next to input. '
            'Can be left empty. If storage is set, output can be outside MEDIA_ROOT.'
        )
    )
    audio_normalize_default_preset = models.CharField(
        max_length=50,
        default='tv_natural',
        verbose_name=_('Audio Normalize Default Preset'),
        help_text=_('Default audio normalize preset ID')
    )
    audio_normalize_default_bitrate = models.CharField(
        max_length=20,
        default='192k',
        verbose_name=_('Audio Normalize Default Bitrate'),
        help_text=_('Default audio bitrate for normalized files (e.g., 192k)')
    )
    arnndn_model_path = models.CharField(
        max_length=500,
        default='',
        blank=True,
        verbose_name=_('ARNNDN Model Path'),
        help_text=_('Default path to RNN model file (.rnnn) for neural network denoising (arnndn filter). System automatically detects and uses recommended models (std.rnnn, bd.rnnn, lq.rnnn) from tools/rnn_models/ directory. Leave empty to use FFT-based denoising (afftdn).')
    )

    # Reel Studio (external OKMQ reel renderer)
    reel_studio_enabled = models.BooleanField(
        default=False,
        verbose_name=_('Reel Studio enabled'),
        help_text=_(
            'Master switch for the Reel Studio tool. When off, the tool card, page '
            'and the license admin action are hidden and disabled.'
        ),
    )
    reel_render_url = models.URLField(
        blank=True,
        default='',
        verbose_name=_('Reel render URL'),
        help_text=_('Base URL of the external reel renderer, e.g. http://192.168.122.14:8011'),
    )
    reel_render_api_key = models.CharField(
        max_length=255,
        blank=True,
        default='',
        verbose_name=_('Reel render API key'),
        help_text=_('Sent as X-API-Key header to the reel renderer.'),
    )
    reel_render_timeout = models.PositiveIntegerField(
        default=360,
        verbose_name=_('Reel render timeout (seconds)'),
        help_text=_(
            'HTTP read timeout for reel render/start and hook requests. Must be '
            'generous (e.g. 360) so a cold AI model is not cut off before the '
            'renderer responds.'
        ),
    )
    reel_output_name_pattern = models.CharField(
        max_length=255,
        blank=True,
        default='{number}_Programmvorschau_Reel_{date:%y%m%d}',
        verbose_name=_('Reel output filename pattern'),
        help_text=_(
            'Python format string with {number} and {date} used to prefill the output '
            'name, e.g. {number}_Programmvorschau_Reel_{date:%y%m%d}.'
        ),
    )
    reel_default_mediathek_zeile1 = models.CharField(
        max_length=255,
        blank=True,
        default='Mehr Beiträge aus deiner Region.',
        verbose_name=_('Reel mediathek line 1'),
        help_text=_('Default first line of the mediathek badge.'),
    )
    reel_default_mediathek_zeile2 = models.CharField(
        max_length=255,
        blank=True,
        default='Jetzt in der Mediathek — lokalmedial.de',
        verbose_name=_('Reel mediathek line 2'),
        help_text=_('Default second line of the mediathek badge.'),
    )
    reel_output_storage = models.ForeignKey(
        'media_files.StorageLocation',
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='+',
        verbose_name=_('Reel output storage'),
        help_text=_(
            'Storage location where the renderer writes finished reels. When empty, '
            'the first Playout storage is used. Needed for preview/download.'
        ),
    )
    reel_output_subdir = models.CharField(
        max_length=255,
        blank=True,
        default='003_Programmvorschau',
        verbose_name=_('Reel output subdirectory'),
        help_text=_('Subdirectory inside the output storage where reels are written.'),
    )
    reel_reminder_enabled = models.BooleanField(
        default=False,
        verbose_name=_('Daily reel reminder enabled'),
        help_text=_('Send one daily email with today\'s reel download links.'),
    )
    reel_reminder_recipient_email = models.EmailField(
        blank=True,
        default='',
        verbose_name=_('Daily reel reminder recipient'),
        help_text=_('Email address that receives the daily reel reminder.'),
    )
    reel_reminder_time = models.TimeField(
        default=time(9, 0),
        verbose_name=_('Daily reel reminder time'),
        help_text=_(
            'Local time when Celery Beat should send the daily reminder. Instagram '
            'posts of the day are planned for the same time.'
        ),
    )

    # Instagram auto posting (Instagram Graph API, content publishing)
    instagram_enabled = models.BooleanField(
        default=False,
        verbose_name=_('Instagram posting enabled'),
        help_text=_(
            'Creates a post draft for every rendered reel and publishes approved '
            'posts at their time. Needs the account ID and an access token.'
        ),
    )
    instagram_api_host = models.CharField(
        max_length=40,
        choices=[
            ('graph.instagram.com', _('Instagram Login (graph.instagram.com)')),
            ('graph.facebook.com', _('Facebook Login (graph.facebook.com)')),
        ],
        default='graph.instagram.com',
        verbose_name=_('Instagram API'),
        help_text=_(
            'Instagram Login needs no Facebook page; its token lasts 60 days and is '
            'renewed automatically. Facebook Login uses a page or system user token.'
        ),
    )
    instagram_api_version = models.CharField(
        max_length=10,
        default='v27.0',
        verbose_name=_('Instagram API version'),
        help_text=_('Graph API version in the URL, e.g. v27.0.'),
    )
    instagram_account_id = models.CharField(
        max_length=40,
        blank=True,
        default='',
        verbose_name=_('Instagram account ID'),
        help_text=_('Numeric ID of the professional Instagram account (IG user ID).'),
    )
    instagram_access_token = models.TextField(
        blank=True,
        default='',
        verbose_name=_('Instagram access token'),
        help_text=_(
            'Long-lived token with the content publishing permission. Kept on the '
            'server only; it is never shown in a page.'
        ),
    )
    instagram_token_refreshed_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name=_('Instagram token renewed at'),
    )
    instagram_caption_template = models.TextField(
        blank=True,
        default=(
            '{hook}\n\n{titel}\n\n{beschreibung}\n\n'
            '📺 {sendetermin} im Offenen Kanal\n'
            '▶️ Mediathek: {mediathek}\n\n{hashtags}'
        ),
        verbose_name=_('Instagram caption template'),
        help_text=_(
            'Placeholders: {hook} (the hook shown in the reel), {titel}, {untertitel}, '
            '{beschreibung} (shortened at a sentence end if the caption gets too long), '
            '{autor}, {sendetermin} (day, date and the time if planned), {uhrzeit}, '
            '{mediathek}, {hashtags} (license tags and the fixed hashtags). '
            '{sendetermin}, {uhrzeit} and {mediathek} are filled in when the post is '
            'published. A line whose placeholders are all empty is left out.'
        ),
    )
    instagram_fixed_hashtags = models.CharField(
        max_length=500,
        blank=True,
        verbose_name=_('Fixed hashtags'),
        help_text=_('Added to {hashtags} in every post, e.g. "#OffenerKanal #Merseburg". '
                    'Duplicates of license tags are left out.'),
    )
    instagram_share_to_feed = models.BooleanField(
        default=True,
        verbose_name=_('Also show in the feed'),
        help_text=_('Off: the reel only appears in the Reels tab.'),
    )
    reel_suggestions_enabled = models.BooleanField(
        default=False,
        verbose_name=_('Prepare suggestions at night'),
        help_text=_(
            'For coming premieres without a reel the renderer listens to the video at night and suggests '
            'parts of 15 seconds with hooks. Nothing is made or published by itself. Needs a renderer with '
            'speech recognition.'
        ),
    )
    reel_suggestions_from = models.TimeField(
        default=time(19, 0),
        verbose_name=_('Suggestions: begin of the night'),
        help_text=_('From this time on the renderer may work on suggestions.'),
    )
    reel_suggestions_until = models.TimeField(
        default=time(4, 0),
        verbose_name=_('Suggestions: end of the night'),
        help_text=_('What is not finished goes on in the next night.'),
    )
    reel_repeats = models.BooleanField(
        default=False,
        verbose_name=_('Reels for repeats as well'),
        help_text=_(
            'Off: only premieres get suggestions and are listed under "Reel missing". On: repeats with a Mediathek '
            'link as well; their suggestions are prepared after those of the premieres.'
        ),
    )
    # The Instagram API cannot share a reel to Facebook, so it is published a
    # second time on the page, with the same system user token.
    facebook_enabled = models.BooleanField(
        default=False,
        verbose_name=_('Also publish on Facebook'),
        help_text=_(
            'After a reel is published on Instagram it is published on the Facebook '
            'page as well, with the same caption and without collab accounts. Needs '
            'Facebook Login and a token with pages_manage_posts for the page.'
        ),
    )
    facebook_page_id = models.CharField(
        max_length=40,
        blank=True,
        default='',
        verbose_name=_('Facebook page ID'),
        help_text=_('Numeric ID of the Facebook page linked to the Instagram account.'),
    )

    class Meta:
        verbose_name = _('Tools Configuration')
        verbose_name_plural = _('Tools Configuration')
    
    def __str__(self):
        """Return string representation."""
        return str(self._meta.verbose_name)
    
    def save(self, *args, **kwargs):
        """Ensure only one config instance exists."""
        self.pk = 1
        super().save(*args, **kwargs)
        self.sync_reel_reminder_periodic_task()
        self.sync_instagram_periodic_tasks()
        self.sync_reel_suggestions_periodic_task()

    @classmethod
    def get_config(cls):
        """Get the singleton config instance, create if doesn't exist."""
        obj, created = cls.objects.get_or_create(pk=1)
        return obj

    def get_effective_storage_path(self) -> str:
        """Return storage_path_storage.path if set, else storage_path."""
        s = getattr(self, 'storage_path_storage', None)
        if s and getattr(s, 'path', None):
            return (s.path or '').rstrip('/\\')
        return (self.storage_path or '').strip().rstrip('/\\')

    def get_effective_output_path(self) -> str:
        """Return output_path_storage.path if set, else output_path."""
        s = getattr(self, 'output_path_storage', None)
        if s and getattr(s, 'path', None):
            return (s.path or '').rstrip('/\\')
        return (self.output_path or '').strip().rstrip('/\\')

    def is_reel_configured(self) -> bool:
        """Return whether the Reel Studio can be used (enabled + URL + key)."""
        return bool(
            self.reel_studio_enabled
            and self.reel_render_url
            and self.reel_render_api_key
        )

    def get_reel_output_location(self):
        """Return the StorageLocation of the finished reels, or None.

        ``reel_output_storage`` if set, otherwise the first Playout one.
        """
        storage = self.reel_output_storage
        if storage and getattr(storage, 'path', None):
            return storage
        try:
            from media_files.models import StorageLocation
            playout = (
                StorageLocation.objects
                .filter(storage_type='PLAYOUT', is_active=True)
                .order_by('name')
                .first()
            )
            if playout and playout.path:
                return playout
        except Exception:
            pass
        return None

    def get_reel_output_base(self) -> str:
        """Return the base path where finished reels are written, or ''.

        Used to preview/download rendered reels.
        """
        storage = self.get_reel_output_location()
        return storage.path.rstrip('/\\') if storage else ''

    def get_reel_output_dir(self):
        """Return the folder with the rendered reels as an existing Path, or None."""
        from pathlib import Path
        base = self.get_reel_output_base()
        if not base:
            return None
        base_path = Path(base).resolve()
        subdir = (self.reel_output_subdir or '').strip('/\\')
        folder = (base_path / subdir).resolve() if subdir else base_path
        try:
            folder.relative_to(base_path)
        except ValueError:
            return None
        return folder if folder.is_dir() else None

    def resolve_reel_output_file(self, filename: str):
        """Resolve a rendered reel filename to an existing absolute Path or None."""
        from pathlib import Path
        base = self.get_reel_output_base()
        if not base or not filename:
            return None
        # Use the basename only -- never trust caller-supplied subpaths.
        safe_name = Path(str(filename).replace('\\', '/')).name
        if not safe_name:
            return None
        base_path = Path(base).resolve()
        subdir = (self.reel_output_subdir or '').strip('/\\')
        candidate = (base_path / subdir / safe_name).resolve() if subdir \
            else (base_path / safe_name).resolve()
        try:
            candidate.relative_to(base_path)
        except ValueError:
            return None
        if candidate.exists() and candidate.is_file():
            return candidate
        return None

    def sync_reel_reminder_periodic_task(self) -> None:
        """Create/update the Celery Beat task controlled by the reel settings."""
        try:
            from django_celery_beat.models import CrontabSchedule
            from django_celery_beat.models import PeriodicTask

            if not self.reel_reminder_enabled or not self.reel_reminder_recipient_email:
                PeriodicTask.objects.filter(task=self.REEL_REMINDER_TASK_NAME).update(enabled=False)
                return

            reminder_time = self.reel_reminder_time or time(9, 0)
            schedule, _created = CrontabSchedule.objects.get_or_create(
                minute=str(reminder_time.minute),
                hour=str(reminder_time.hour),
                day_of_month='*',
                month_of_year='*',
                day_of_week='*',
                timezone=getattr(settings, 'TIME_ZONE', 'UTC'),
            )
            PeriodicTask.objects.update_or_create(
                name=str(_('Tools: send daily reel reminder')),
                defaults={
                    'task': self.REEL_REMINDER_TASK_NAME,
                    'crontab': schedule,
                    'enabled': True,
                    'kwargs': json.dumps({}),
                },
            )
        except Exception:
            # Configuration must remain saveable during setup and migrations.
            return

    def is_instagram_switched_on(self) -> bool:
        """Instagram posting is part of the Reel Studio: without it, it does not exist."""
        return bool(self.instagram_enabled and self.is_reel_configured()
                    and not self.by_hand('instagram'))

    def by_hand(self, platform: str) -> bool:
        """Staff publish reels on this platform themselves (setting of the posts)."""
        from django.apps import apps

        if not self.is_reel_configured() or not apps.is_installed('beitraege'):
            return False
        from beitraege.models import BeitragsConfig

        return BeitragsConfig.get_config().by_hand(platform)

    def is_instagram_configured(self) -> bool:
        """True when posting is switched on and the account can be reached."""
        return bool(
            self.is_instagram_switched_on()
            and self.instagram_account_id
            and self.instagram_access_token
        )

    def is_facebook_configured(self) -> bool:
        """True when reels also go to the Facebook page."""
        return bool(
            self.is_instagram_configured()
            and self.facebook_enabled
            and not self.by_hand('facebook')
            and self.facebook_page_id
            and self.instagram_api_host == 'graph.facebook.com'
        )

    REEL_SUGGESTIONS_TASK_NAME = 'tools.tasks.prepare_reel_suggestions'

    def sync_reel_suggestions_periodic_task(self) -> None:
        """Take the next step every minute; the task itself knows when the night is."""
        try:
            from django_celery_beat.models import IntervalSchedule
            from django_celery_beat.models import PeriodicTask

            every_minute, _created = IntervalSchedule.objects.get_or_create(every=1, period=IntervalSchedule.MINUTES)
            PeriodicTask.objects.update_or_create(
                name='Tools: prepare suggestions for reels',
                defaults={
                    'task': self.REEL_SUGGESTIONS_TASK_NAME, 'interval': every_minute, 'crontab': None,
                    'enabled': self.is_reel_configured() and self.reel_suggestions_enabled,
                    'kwargs': json.dumps({}),
                },
            )
        except Exception:
            # Configuration must remain saveable during setup and migrations.
            return

    INSTAGRAM_PUBLISH_TASK_NAME = 'tools.tasks.publish_due_reel_posts'
    INSTAGRAM_REFRESH_TASK_NAME = 'tools.tasks.refresh_instagram_token'

    def sync_instagram_periodic_tasks(self) -> None:
        """Run the due-post check every 5 minutes and renew the token daily."""
        try:
            from django_celery_beat.models import CrontabSchedule
            from django_celery_beat.models import IntervalSchedule
            from django_celery_beat.models import PeriodicTask

            enabled = self.is_instagram_configured()
            every_5, _created = IntervalSchedule.objects.get_or_create(
                every=5, period=IntervalSchedule.MINUTES)
            PeriodicTask.objects.update_or_create(
                name=str(_('Tools: publish due Instagram posts')),
                defaults={
                    'task': self.INSTAGRAM_PUBLISH_TASK_NAME,
                    'interval': every_5,
                    'crontab': None,
                    'enabled': enabled,
                    'kwargs': json.dumps({}),
                },
            )
            nightly, _created = CrontabSchedule.objects.get_or_create(
                minute='30', hour='3', day_of_month='*', month_of_year='*',
                day_of_week='*', timezone=getattr(settings, 'TIME_ZONE', 'UTC'),
            )
            PeriodicTask.objects.update_or_create(
                name=str(_('Tools: renew Instagram token')),
                defaults={
                    'task': self.INSTAGRAM_REFRESH_TASK_NAME,
                    'crontab': nightly,
                    'interval': None,
                    'enabled': enabled and self.instagram_api_host == 'graph.instagram.com',
                    'kwargs': json.dumps({}),
                },
            )
        except Exception:
            # Configuration must remain saveable during setup and migrations.
            return


class InstagramPartner(models.Model):
    """A partner whose reels are posted as an Instagram collab."""

    MATCH_ANY = 'any'
    MATCH_CHOICES = [
        (MATCH_ANY, _('Title, subtitle, tags, description, further persons or author')),
        ('title', _('Title or subtitle')),
        ('tags', _('Tags')),
        ('author', _('Author (profile) or further persons')),
    ]

    name = models.CharField(max_length=100, verbose_name=_('Name'))
    keywords = models.CharField(
        max_length=255,
        verbose_name=_('Keywords'),
        help_text=_(
            'Comma separated; whole words, upper/lower case does not matter. '
            'E.g. "HoMe, Hochschule Merseburg".'
        ),
    )
    match_in = models.CharField(
        max_length=10,
        choices=MATCH_CHOICES,
        default=MATCH_ANY,
        verbose_name=_('Search in'),
    )
    usernames = models.CharField(
        max_length=255,
        verbose_name=_('Instagram accounts'),
        help_text=_('Usernames invited as collaborators, comma separated, without @.'),
    )
    is_active = models.BooleanField(default=True, verbose_name=_('Active'))

    class Meta:
        verbose_name = _('Instagram partner')
        verbose_name_plural = _('Instagram partners')
        ordering = ['name']

    def __str__(self):
        return self.name

    def keyword_list(self) -> list[str]:
        return [k.strip() for k in (self.keywords or '').split(',') if k.strip()]

    def username_list(self) -> list[str]:
        return [u.strip().lstrip('@') for u in (self.usernames or '').split(',') if u.strip().lstrip('@')]




class Reel(JobMarks):
    """The reel of a broadcast: the draft and the finished file.

    The number belongs to the license, the reel only hangs on it. See
    ``tools.services.reels``.
    """

    RENDERING, FAILED = 'rendering', 'failed'
    JOB_BUSY = {'render_state': RENDERING}
    JOB_FAILED = {'render_state': FAILED}
    JOB_ERROR = 'render_error'
    JOB_SINCE = 'render_started_at'
    JOB_QUEUES = ('celery',)

    license = models.OneToOneField(
        'licenses.License', on_delete=models.CASCADE, related_name='reel', verbose_name=_('License'))
    # The draft; ``revision`` refuses a page that did not see the last change.
    settings = models.JSONField(default=dict, blank=True)
    revision = models.PositiveIntegerField(default=0)
    edited_by = models.ForeignKey(
        AUTH_USER, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    edited_at = models.DateTimeField(null=True, blank=True)
    # Suggested hooks; the token is set while they are being generated.
    hooks = models.JSONField(default=list, blank=True)
    hooks_type = models.CharField(max_length=20, blank=True, default='')
    hooks_token = models.CharField(max_length=32, blank=True, default='')
    hooks_started_at = models.DateTimeField(null=True, blank=True)
    hooks_error = models.TextField(blank=True, default='')
    # Making the reel; the job holds the settings it was started with.
    render_state = models.CharField(max_length=10, blank=True, default='', db_index=True)
    render_token = models.CharField(max_length=32, blank=True, default='')
    render_job = models.JSONField(default=dict, blank=True)
    render_by = models.ForeignKey(
        AUTH_USER, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    render_started_at = models.DateTimeField(null=True, blank=True)
    render_error = models.TextField(blank=True, default='')
    # The finished reel. Settings are missing for reels made before 4.111.0.
    filename = models.CharField(max_length=255, blank=True, default='', db_index=True)
    rendered_settings = models.JSONField(null=True, blank=True)
    rendered_at = models.DateTimeField(null=True, blank=True)
    rendered_by = models.ForeignKey(
        AUTH_USER, null=True, blank=True, on_delete=models.SET_NULL, related_name='+')
    cover_ms = models.PositiveIntegerField(default=0)
    # The version before: file name, settings, when and by whom.
    previous = models.JSONField(default=dict, blank=True)
    previous_until = models.DateTimeField(null=True, blank=True)

    class Meta:
        """Django Meta options."""

        verbose_name = _('Reel')
        verbose_name_plural = _('Reels')

    def __str__(self) -> str:
        """The broadcast it belongs to."""
        return f'Reel {self.license.number}'


class ReelPreparation(models.Model):
    """Suggested parts and hooks for the reel of a broadcast, made at night.

    What is there says what comes next, so an interrupted night goes on where
    it stopped. See ``tools.services.reel_suggestions``.
    """

    WAITING, WORKING, DONE, EMPTY, FAILED = 'waiting', 'working', 'done', 'empty', 'failed'
    STATUS_CHOICES = [
        (WAITING, _('Waiting')), (WORKING, _('In work')), (DONE, _('Finished')),
        (EMPTY, _('Nothing found')), (FAILED, _('Failed'))]

    license = models.OneToOneField(
        'licenses.License', on_delete=models.CASCADE, related_name='reel_preparation', verbose_name=_('License'))
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=WAITING, db_index=True, verbose_name=_('Status'))
    day = models.DateField(null=True, blank=True, verbose_name=_('Broadcast date'))
    # Somebody waits for it: also by day, with the quick model.
    at_once = models.BooleanField(default=False)
    # The video file the seconds belong to, and its length then.
    video = models.PositiveIntegerField(null=True, blank=True)
    length = models.FloatField(default=0)
    doubtful = models.BooleanField(default=False)
    # What is said: [[start, end, text, sureness], ...], known up to ``until``.
    words = models.JSONField(default=list, blank=True)
    until = models.FloatField(default=0)
    heard = models.BooleanField(default=False)
    speech_job = models.CharField(max_length=64, blank=True, default='')
    speech_since = models.DateTimeField(null=True, blank=True)
    # How it sounds: [[loudness, music], ...] for every second, only while it is needed.
    sound = models.JSONField(default=list, blank=True)
    candidates = models.JSONField(null=True, blank=True)
    parts = models.JSONField(null=True, blank=True)
    errors = models.PositiveSmallIntegerField(default=0)
    error = models.TextField(blank=True, default='', verbose_name=_('Error'))
    retry_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        """Django Meta options."""

        verbose_name = _('Suggestions for a reel')
        verbose_name_plural = _('Suggestions for reels')

    def __str__(self) -> str:
        """The broadcast it belongs to."""
        return f'{self.license.number} {self.license.title}'


class ReelPost(models.Model):
    """A rendered reel waiting to be, or already, published on Instagram."""

    STATUS_DRAFT = 'draft'
    STATUS_APPROVED = 'approved'
    STATUS_PUBLISHING = 'publishing'
    STATUS_PUBLISHED = 'published'
    STATUS_FAILED = 'failed'
    STATUS_CHOICES = [
        (STATUS_DRAFT, _('Draft')),
        (STATUS_APPROVED, _('Approved')),
        (STATUS_PUBLISHING, _('Publishing')),
        (STATUS_PUBLISHED, _('Published')),
        (STATUS_FAILED, _('Failed')),
    ]

    FACEBOOK_PENDING = 'pending'
    FACEBOOK_PUBLISHING = 'publishing'
    FACEBOOK_PUBLISHED = 'published'
    FACEBOOK_FAILED = 'failed'
    FACEBOOK_SKIPPED = 'skipped'
    FACEBOOK_STATUS_CHOICES = [
        ('', _('Not planned')),
        (FACEBOOK_PENDING, _('Waiting for Instagram')),
        (FACEBOOK_PUBLISHING, _('Publishing')),
        (FACEBOOK_PUBLISHED, _('Published')),
        (FACEBOOK_FAILED, _('Failed')),
        (FACEBOOK_SKIPPED, _('Not possible')),
    ]
    # Facebook limits for reels published through the API.
    FACEBOOK_MIN_SECONDS = 3
    FACEBOOK_MAX_SECONDS = 90
    FACEBOOK_DAILY_LIMIT = 30

    # Instagram limits for a reel caption.
    CAPTION_MAX_LENGTH = 2200
    # Instagram allows 5 hashtags per post since December 2025 (it was 30).
    MAX_HASHTAGS = 5
    MAX_MENTIONS = 20
    MAX_COLLABORATORS = 3

    filename = models.CharField(
        max_length=255,
        unique=True,
        verbose_name=_('Reel file'),
        help_text=_('Finished reel in the reel output folder.'),
    )
    license = models.ForeignKey(
        'licenses.License',
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='reel_posts',
        verbose_name=_('License'),
    )
    caption = models.TextField(blank=True, verbose_name=_('Caption'))
    collaborators = models.CharField(
        max_length=255,
        blank=True,
        verbose_name=_('Collab accounts'),
        help_text=_('Up to 3 Instagram usernames, comma separated, without @. They get a collab invitation.'),
    )
    share_to_feed = models.BooleanField(default=True, verbose_name=_('Also show in the feed'))
    thumb_offset_ms = models.PositiveIntegerField(
        default=0,
        verbose_name=_('Cover frame (ms)'),
        help_text=_('Position of the cover frame in milliseconds; 0 is the first frame.'),
    )
    scheduled_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name=_('Publish at'),
    )
    status = models.CharField(
        max_length=12,
        choices=STATUS_CHOICES,
        default=STATUS_DRAFT,
        db_index=True,
        verbose_name=_('Status'),
    )
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name='+',
        verbose_name=_('Approved by'),
    )
    approved_at = models.DateTimeField(null=True, blank=True, verbose_name=_('Approved at'))
    container_id = models.CharField(max_length=40, blank=True, verbose_name=_('Instagram container'))
    container_created_at = models.DateTimeField(null=True, blank=True)
    status_checks = models.PositiveSmallIntegerField(default=0)
    media_id = models.CharField(max_length=40, blank=True, verbose_name=_('Instagram media ID'))
    permalink = models.URLField(blank=True, verbose_name=_('Instagram link'))
    published_at = models.DateTimeField(null=True, blank=True, verbose_name=_('Published at'))
    error_message = models.TextField(blank=True, verbose_name=_('Error'))
    facebook_status = models.CharField(
        max_length=12,
        blank=True,
        default='',
        choices=FACEBOOK_STATUS_CHOICES,
        db_index=True,
        verbose_name=_('Facebook'),
    )
    facebook_video_id = models.CharField(max_length=40, blank=True, verbose_name=_('Facebook video ID'))
    facebook_permalink = models.URLField(blank=True, verbose_name=_('Facebook link'))
    facebook_published_at = models.DateTimeField(
        null=True, blank=True, verbose_name=_('Published on Facebook at'))
    facebook_checks = models.PositiveSmallIntegerField(default=0)
    facebook_error = models.TextField(blank=True, verbose_name=_('Facebook error'))
    created_at = models.DateTimeField(auto_now_add=True, verbose_name=_('Created at'))
    updated_at = models.DateTimeField(auto_now=True, verbose_name=_('Updated at'))

    class Meta:
        verbose_name = _('Reel post')
        verbose_name_plural = _('Reel posts')
        ordering = ['-scheduled_at', '-id']
        permissions = [
            ('publish_reelpost', _('Can approve and publish reels')),
        ]

    def __str__(self):
        return self.filename

    @property
    def number(self):
        return getattr(self.license, 'number', None)

    def collaborator_list(self) -> list[str]:
        return [u.strip().lstrip('@') for u in (self.collaborators or '').split(',') if u.strip().lstrip('@')]

    def clean(self):
        """Check Instagram's limits before a post can fail at publish time."""
        from django.core.exceptions import ValidationError
        import re

        errors = {}
        caption = self.caption or ''
        if len(caption) > self.CAPTION_MAX_LENGTH:
            errors['caption'] = _('At most %(max)s characters (now %(count)s).') % {
                'max': self.CAPTION_MAX_LENGTH, 'count': len(caption)}
        elif len(re.findall(r'#\w', caption)) > self.MAX_HASHTAGS:
            errors['caption'] = _('At most %(max)s hashtags.') % {'max': self.MAX_HASHTAGS}
        elif len(re.findall(r'@\w', caption)) > self.MAX_MENTIONS:
            errors['caption'] = _('At most %(max)s @ mentions.') % {'max': self.MAX_MENTIONS}
        collaborators = self.collaborator_list()
        if len(collaborators) > self.MAX_COLLABORATORS:
            errors['collaborators'] = _('At most %(max)s collab accounts.') % {'max': self.MAX_COLLABORATORS}
        elif any(not re.fullmatch(r'[A-Za-z0-9._]{1,30}', u) for u in collaborators):
            errors['collaborators'] = _('Only Instagram usernames: letters, digits, dot and underscore.')
        if errors:
            raise ValidationError(errors)


class ReelByHand(models.Model):
    """What somebody did with a reel on a platform OK-Tools does not serve itself.

    No row: it still waits. One row per platform, so a reel can not be marked
    (and hardly be published) twice.
    """

    PUBLISHED = 'published'
    SKIPPED = 'skipped'

    post = models.ForeignKey(ReelPost, on_delete=models.CASCADE, related_name='by_hand',
                             verbose_name=_('Reel post'))
    platform = models.CharField(max_length=12, verbose_name=_('Platform'),
                                choices=[('instagram', 'Instagram'), ('facebook', 'Facebook')])
    state = models.CharField(max_length=12, verbose_name=_('Status'),
                             choices=[(PUBLISHED, _('Published')), (SKIPPED, _('Not needed'))])
    permalink = models.URLField(blank=True, max_length=500, verbose_name=_('Link'))
    marked_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True,
                                  on_delete=models.SET_NULL, related_name='+',
                                  verbose_name=_('Marked by'))
    marked_at = models.DateTimeField(auto_now_add=True, verbose_name=_('Marked at'))

    class Meta:
        verbose_name = _('Reel published by hand')
        verbose_name_plural = _('Reels published by hand')
        constraints = [
            models.UniqueConstraint(fields=['post', 'platform'], name='reel_by_hand_once'),
        ]

    def __str__(self):
        return f'{self.post} · {self.get_platform_display()}'


class AudioNormalizeJob(JobMarks):
    """Audio normalization job using EBU R128 loudness normalization."""

    STATUS_CHOICES = [
        ('pending', _('Pending')),
        ('analyzing', _('Analyzing')),
        ('processing', _('Processing')),
        ('completed', _('Completed')),
        ('failed', _('Failed')),
    ]

    TARGET_CHOICES = [
        ('tv', _('TV (R128)')),
        ('web', _('Web')),
    ]

    BITRATE_CHOICES = [
        ('192k', _('192 kbps')),
        ('256k', _('256 kbps')),
    ]

    JOB_BUSY = {'status': 'processing'}
    JOB_FAILED = {'status': 'failed'}

    # Any member of staff can repeat it; empty: the one who created it.
    started_by = models.ForeignKey(
        AUTH_USER, null=True, blank=True, editable=False, on_delete=models.SET_NULL, related_name='+')
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='audio_normalize_jobs',
        verbose_name=_('Created By'),
    )
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default='pending',
        db_index=True,
        verbose_name=_('Status'),
    )

    preset_id = models.CharField(
        max_length=50,
        default='tv_natural',
        verbose_name=_('Preset'),
        help_text=_('Audio normalize preset ID'),
    )
    target = models.CharField(
        max_length=10,
        choices=TARGET_CHOICES,
        default='tv',
        verbose_name=_('Target'),
        help_text=_('Target loudness profile'),
    )

    input_file = models.FileField(
        upload_to=audio_normalize_input_upload_path,
        verbose_name=_('Input File'),
        blank=True,
        validators=[
            FileExtensionValidator(
                allowed_extensions=['mp4', 'mov', 'mkv', 'avi', 'webm', 'm4v', 'mp3', 'wav', 'm4a', 'flac', 'ogg']
            )
        ],
    )
    input_path_external = models.CharField(
        max_length=1000,
        blank=True,
        verbose_name=_('Input path (external)'),
        help_text=_('Absolute path when input is outside MEDIA_ROOT (e.g. from a storage location).'),
    )
    input_media_file_id = models.PositiveIntegerField(
        null=True,
        blank=True,
        verbose_name=_('Input media file ID'),
        help_text=_('media_files.VideoFile ID when input was chosen by media number (for stream URL).'),
    )
    output_file = models.FileField(
        upload_to=audio_normalize_output_upload_path,
        null=True,
        blank=True,
        verbose_name=_('Output File'),
    )
    output_path_external = models.CharField(
        max_length=1000,
        blank=True,
        verbose_name=_('Output Path (external)'),
        help_text=_('Absolute path when output was written outside MEDIA_ROOT (e.g. to a storage location).'),
    )

    output_filename = models.CharField(
        max_length=255,
        blank=True,
        verbose_name=_('Output Filename'),
        help_text=_('If empty, will default to <input>_R128.mp4'),
    )

    audio_bitrate = models.CharField(
        max_length=20,
        choices=BITRATE_CHOICES,
        default='192k',
        verbose_name=_('Audio Bitrate'),
    )
    sample_rate = models.IntegerField(
        default=48000,
        verbose_name=_('Sample Rate'),
    )
    force_stereo = models.BooleanField(
        default=False,
        verbose_name=_('Force Stereo'),
        help_text=_('If enabled, audio will be forced to 2 channels'),
    )

    input_metadata = models.JSONField(
        null=True,
        blank=True,
        verbose_name=_('Input Metadata'),
        help_text=_('ffprobe JSON output'),
    )
    analysis_before = models.JSONField(
        null=True,
        blank=True,
        verbose_name=_('Analysis Before'),
        help_text=_('loudnorm analysis JSON from pass 1'),
    )
    analysis_after = models.JSONField(
        null=True,
        blank=True,
        verbose_name=_('Analysis After'),
        help_text=_('loudnorm analysis JSON from after-processing verification pass'),
    )

    progress = models.IntegerField(
        default=0,
        verbose_name=_('Progress (%)'),
        help_text=_('Processing progress 0..100'),
    )

    error_message = models.TextField(
        blank=True,
        verbose_name=_('Error Message'),
    )
    ffmpeg_log = models.TextField(
        blank=True,
        verbose_name=_('FFmpeg Log'),
    )

    created_at = models.DateTimeField(
        auto_now_add=True,
        db_index=True,
        verbose_name=_('Created At'),
    )
    started_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name=_('Started At'),
    )
    completed_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name=_('Completed At'),
    )

    class Meta:
        verbose_name = _('Audio Normalize Job')
        verbose_name_plural = _('Audio Normalize Jobs')
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['created_by', 'status']),
            models.Index(fields=['status', 'created_at']),
        ]

    def __str__(self):
        return f"AudioNormalizeJob #{self.id} ({self.get_status_display()})"

    def mark_started(self):
        self.started_at = timezone.now()
        self.save(update_fields=['started_at'])

    def mark_completed(self):
        self.completed_at = timezone.now()
        self.save(update_fields=['completed_at'])


class VideoTitles(models.Model):
    """The titles on the videos of a license number, see tools.services.titles."""

    number = models.IntegerField(unique=True, verbose_name=_('Number'))
    design = models.JSONField(default=dict)
    revision = models.PositiveIntegerField(default=0)
    # The record of the operation goes when the new version is moved to the archive.
    rendered_at = models.DateTimeField(null=True, blank=True)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _('Titles on a video')
        verbose_name_plural = _('Titles on videos')

    def __str__(self):
        """The license number."""
        return str(self.number)


class TitleClip(models.Model):
    """A short clip that can be put before or after a video."""

    name = models.CharField(max_length=100, unique=True, verbose_name=_('Name'))
    file = models.FileField(upload_to='tools/title_clips/', max_length=300, verbose_name=_('File'))
    seconds = models.FloatField(null=True, blank=True, verbose_name=_('Duration'))
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = _('Clip for start or end')
        verbose_name_plural = _('Clips for start or end')
        ordering = ['name']

    def __str__(self):
        """The name."""
        return self.name


class TitleSet(models.Model):
    """A design of titles that all staff can use for any video; without texts."""

    name = models.CharField(max_length=100, unique=True, verbose_name=_('Name'))
    design = models.JSONField(default=dict)
    is_default = models.BooleanField(default=False, verbose_name=_('Default'))
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = _('Set of titles')
        verbose_name_plural = _('Sets of titles')
        ordering = ['-is_default', 'name']

    def __str__(self):
        """The name."""
        return self.name
