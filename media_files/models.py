"""Models for media files management."""

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy as _
from ok_tools.jobs import INTERRUPTED
from ok_tools.jobs import JobMarks
from ok_tools.jobs import current_task_id
import logging
import re


logger = logging.getLogger('django')


class StorageLocation(models.Model):
    """Model representing a storage location for video files."""

    STORAGE_TYPE_CHOICES = [
        ('ARCHIVE', _('Archive')),
        ('PLAYOUT', _('Playout')),
        ('CUSTOM', _('Custom')),
    ]

    name = models.CharField(
        max_length=255,
        verbose_name=_('Name'),
        help_text=_('Display name for this storage location')
    )
    storage_type = models.CharField(
        max_length=20,
        choices=STORAGE_TYPE_CHOICES,
        default='CUSTOM',
        verbose_name=_('Storage Type'),
    )
    path = models.CharField(
        max_length=500,
        verbose_name=_('Path'),
        help_text=_('Absolute path to the storage directory (e.g., /mnt/archive/)'),
    )
    unc_path = models.CharField(
        max_length=500,
        blank=True,
        verbose_name=_('UNC Path'),
        help_text=_('Windows UNC path (e.g., \\\\192.168.88.2\\Share) - optional'),
    )
    is_active = models.BooleanField(
        default=True,
        verbose_name=_('Active'),
        help_text=_('Whether this storage location is currently active'),
    )
    scan_enabled = models.BooleanField(
        default=False,
        verbose_name=_('Scan Enabled'),
        help_text=_('Enable automatic scanning of this location'),
    )
    scan_schedule = models.CharField(
        max_length=255,
        blank=True,
        verbose_name=_('Scan Schedule'),
        help_text=_('Cron-style schedule for automatic scanning (optional)'),
    )
    last_health_check = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name=_('Last Health Check'),
        help_text=_('When the read speed of this location was last measured.'),
    )
    last_read_mbps = models.FloatField(
        null=True,
        blank=True,
        verbose_name=_('Last Read Speed (MB/s)'),
        help_text=_(
            'Read speed measured by the last health check. Empty means the '
            'location did not answer at all. Used to pick a reachable source '
            'when the same video exists on several locations.'
        ),
    )
    # --- Mounted by the server (deployment/storage/oktools-storage.py) ------
    # Empty mount_kind: the old way, ``path`` is a directory someone mounted
    # by hand (fstab, .env NAS_MOUNT_PATH / CUSTOM_MOUNT_*). Otherwise the
    # host agent mounts mount_remote at <STORAGE_VOLUMES_ROOT>/<mount_slug>
    # and ``path`` is set to that directory. See media_files/storage_mounts.py.
    MOUNT_MANUAL = ''
    MOUNT_SMB = 'smb'
    MOUNT_NFS = 'nfs'
    MOUNT_LOCAL = 'local'
    MOUNT_KIND_CHOICES = [
        (MOUNT_MANUAL, _('Mounted by hand (path only)')),
        (MOUNT_SMB, _('Network share (SMB / Windows)')),
        (MOUNT_NFS, _('Network share (NFS)')),
        (MOUNT_LOCAL, _('Other disk on the server')),
    ]
    SMB_VERSION_CHOICES = [
        ('auto', _('Automatic')),
        ('3.1.1', '3.1.1'),
        ('3.0', '3.0'),
        ('2.1', '2.1'),
        ('2.0', '2.0'),
        ('1.0', _('1.0 (old devices only)')),
    ]
    MOUNT_STATUS_PENDING = 'pending'
    MOUNT_STATUS_OK = 'ok'
    MOUNT_STATUS_ERROR = 'error'
    MOUNT_STATUS_OFF = 'off'
    MOUNT_STATUS_CHOICES = [
        (MOUNT_STATUS_PENDING, _('Waiting for the server')),
        (MOUNT_STATUS_OK, _('Connected')),
        (MOUNT_STATUS_ERROR, _('Error')),
        (MOUNT_STATUS_OFF, _('Switched off')),
    ]

    mount_kind = models.CharField(
        max_length=10,
        choices=MOUNT_KIND_CHOICES,
        default=MOUNT_MANUAL,
        blank=True,
        verbose_name=_('Connection'),
    )
    mount_location = models.CharField(
        max_length=1024,
        blank=True,
        verbose_name=_('Network address'),
        help_text=_(
            'As you know it: \\\\nas\\share\\folder, smb://nas/share, '
            'nas:/export or a directory on the server (/mnt/disk).'),
    )
    mount_remote = models.CharField(
        max_length=1024,
        blank=True,
        editable=False,
        verbose_name=_('Mount source'),
    )
    mount_slug = models.SlugField(
        max_length=40,
        blank=True,
        editable=False,
        verbose_name=_('Mount name'),
    )
    mount_username = models.CharField(
        max_length=255,
        blank=True,
        verbose_name=_('User name'),
        help_text=_('Empty: guest access. DOMAIN\\user is accepted.'),
    )
    mount_domain = models.CharField(
        max_length=255,
        blank=True,
        verbose_name=_('Domain'),
    )
    mount_password = models.TextField(
        blank=True,
        verbose_name=_('Password'),
        help_text=_('Stored encrypted.'),
    )
    smb_version = models.CharField(
        max_length=10,
        choices=SMB_VERSION_CHOICES,
        default='auto',
        verbose_name=_('SMB version'),
        help_text=_('Automatic tries the current versions and falls back to 2.0 for old NAS boxes.'),
    )
    mount_read_only = models.BooleanField(
        default=False,
        verbose_name=_('Read only'),
        help_text=_('OK-Tools cannot copy, render or delete files on this storage.'),
    )
    mount_config_version = models.PositiveIntegerField(
        default=0,
        editable=False,
        verbose_name=_('Configuration version'),
    )
    mount_status = models.CharField(
        max_length=10,
        choices=MOUNT_STATUS_CHOICES,
        blank=True,
        editable=False,
        verbose_name=_('Connection status'),
    )
    mount_error = models.TextField(
        blank=True,
        editable=False,
        verbose_name=_('Connection error'),
    )
    mount_free_bytes = models.BigIntegerField(
        null=True,
        blank=True,
        editable=False,
        verbose_name=_('Free space (bytes)'),
    )
    mount_total_bytes = models.BigIntegerField(
        null=True,
        blank=True,
        editable=False,
        verbose_name=_('Size (bytes)'),
    )
    mount_checked_at = models.DateTimeField(
        null=True,
        blank=True,
        editable=False,
        verbose_name=_('Last checked'),
    )
    mount_state = models.JSONField(
        default=dict,
        blank=True,
        editable=False,
        verbose_name=_('Last report of the server'),
    )
    created_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name=_('Created at')
    )
    updated_at = models.DateTimeField(
        auto_now=True,
        verbose_name=_('Updated at')
    )

    class Meta:
        """Meta options for StorageLocation."""

        verbose_name = _('Storage Location')
        verbose_name_plural = _('Storage Locations')
        ordering = ['storage_type', 'name']

    def __str__(self):
        """Return string representation."""
        return f"{self.name} ({self.get_storage_type_display()})"

    @property
    def is_mounted_by_server(self):
        """True when the host agent mounts this storage (not by hand)."""
        return bool(self.mount_kind)

    def clean(self):
        """Validate the model."""
        if self.mount_kind:
            from media_files import storage_mounts
            storage_mounts.clean_mount(self)
        else:
            # Back to "mounted by hand": the agent drops the unit (it only gets
            # storages with a kind); the old source must not block another one.
            self.mount_remote = ''
            self.mount_status = ''
            self.mount_error = ''
        if not self.path:
            raise ValidationError({'path': _('Path cannot be empty')})
        
        # Normalize path for comparison (remove trailing slashes, lowercase)
        normalized_path = self.path.rstrip('/').lower()
        
        # Check for duplicate paths (case-insensitive, ignoring trailing slashes)
        # Compare normalized paths
        existing = StorageLocation.objects.exclude(pk=self.pk if self.pk else None)
        for existing_storage in existing:
            existing_normalized = existing_storage.path.rstrip('/').lower()
            if existing_normalized == normalized_path:
                raise ValidationError({
                    'path': _(
                        'A storage location with this path already exists: "{name}" (ID {id}). '
                        'Please use the existing storage location or choose a different path.'
                    ).format(name=existing_storage.name, id=existing_storage.id)
                })

    @property
    def video_count(self):
        """Return count of videos in this storage."""
        return self.videofile_set.count()


class StorageAgentReport(models.Model):
    """What the host agent last said about the server (one row, pk=1).

    The agent (deployment/storage/oktools-storage.py) syncs every minute; an
    old ``reported_at`` means its timer is not running, so nothing entered in
    the admin gets mounted.
    """

    report = models.JSONField(default=dict, blank=True)
    reported_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        """Meta options for StorageAgentReport."""

        verbose_name = _('Storage agent report')
        verbose_name_plural = _('Storage agent reports')

    def __str__(self):
        """Return string representation."""
        return f'Storage agent {self.reported_at or "-"}'


class VideoFile(models.Model):
    """Model representing a video file with comprehensive metadata."""

    # Basic information
    number = models.IntegerField(
        verbose_name=_('Number'),
        db_index=True,
        help_text=_('Identification number matching License number (unique per storage location)'),
    )
    filename = models.CharField(
        max_length=500,
        verbose_name=_('Filename'),
    )
    storage_location = models.ForeignKey(
        StorageLocation,
        on_delete=models.PROTECT,
        verbose_name=_('Storage Location'),
    )
    file_path = models.CharField(
        max_length=1000,
        verbose_name=_('File Path'),
        help_text=_('Relative path within the storage location'),
    )
    file_size = models.BigIntegerField(
        null=True,
        blank=True,
        verbose_name=_('File Size (bytes)'),
    )
    duration = models.DurationField(
        null=True,
        blank=True,
        verbose_name=_('Duration'),
    )
    format = models.CharField(
        max_length=50,
        blank=True,
        verbose_name=_('Format'),
        help_text=_('Container format (mp4, mov, mxf, etc.)'),
    )
    is_available = models.BooleanField(
        default=True,
        verbose_name=_('Available'),
        help_text=_('Whether the file is physically accessible'),
    )
    is_manual_primary = models.BooleanField(
        default=False,
        verbose_name=_('Manual Primary'),
        help_text=_('Manually marked as primary version (overrides automatic selection)'),
    )
    is_preview = models.BooleanField(
        default=False,
        verbose_name=_('Preview version'),
        help_text=_('Short preview clip (e.g. 10s); not a full version, not linked to license'),
    )

    # Relationship with License
    license = models.OneToOneField(
        'licenses.License',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='video_file',
        verbose_name=_('License'),
    )

    # Tracking
    last_scanned = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name=_('Last Scanned'),
    )
    last_modified = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name=_('Last Modified'),
    )
    checksum = models.CharField(
        max_length=64,
        blank=True,
        verbose_name=_('Checksum (SHA256)'),
    )

    # Video metadata (from ffprobe)
    video_codec = models.CharField(
        max_length=50,
        blank=True,
        verbose_name=_('Video Codec'),
    )
    video_codec_long = models.CharField(
        max_length=255,
        blank=True,
        verbose_name=_('Video Codec (Long)'),
    )
    video_profile = models.CharField(
        max_length=100,
        blank=True,
        verbose_name=_('Video Profile'),
    )
    video_bitrate = models.BigIntegerField(
        null=True,
        blank=True,
        verbose_name=_('Video Bitrate (bps)'),
    )
    video_bitrate_mode = models.CharField(
        max_length=10,
        blank=True,
        verbose_name=_('Bitrate Mode'),
    )
    fps = models.FloatField(
        null=True,
        blank=True,
        verbose_name=_('FPS'),
    )
    width = models.IntegerField(
        null=True,
        blank=True,
        verbose_name=_('Width'),
    )
    height = models.IntegerField(
        null=True,
        blank=True,
        verbose_name=_('Height'),
    )
    aspect_ratio = models.CharField(
        max_length=20,
        blank=True,
        verbose_name=_('Aspect Ratio'),
    )
    pixel_format = models.CharField(
        max_length=50,
        blank=True,
        verbose_name=_('Pixel Format'),
    )
    color_space = models.CharField(
        max_length=50,
        blank=True,
        verbose_name=_('Color Space'),
    )
    color_range = models.CharField(
        max_length=20,
        blank=True,
        verbose_name=_('Color Range'),
    )
    chroma_subsampling = models.CharField(
        max_length=20,
        blank=True,
        verbose_name=_('Chroma Subsampling'),
    )

    # Audio metadata
    audio_codec = models.CharField(
        max_length=50,
        blank=True,
        verbose_name=_('Audio Codec'),
    )
    audio_codec_long = models.CharField(
        max_length=255,
        blank=True,
        verbose_name=_('Audio Codec (Long)'),
    )
    audio_bitrate = models.BigIntegerField(
        null=True,
        blank=True,
        verbose_name=_('Audio Bitrate (bps)'),
    )
    audio_sample_rate = models.IntegerField(
        null=True,
        blank=True,
        verbose_name=_('Audio Sample Rate (Hz)'),
    )
    audio_channels = models.IntegerField(
        null=True,
        blank=True,
        verbose_name=_('Audio Channels'),
    )
    audio_channel_layout = models.CharField(
        max_length=50,
        blank=True,
        verbose_name=_('Audio Channel Layout'),
    )

    # Additional fields
    has_video = models.BooleanField(
        default=True,
        verbose_name=_('Has Video'),
    )
    has_audio = models.BooleanField(
        default=True,
        verbose_name=_('Has Audio'),
    )
    total_bitrate = models.BigIntegerField(
        null=True,
        blank=True,
        verbose_name=_('Total Bitrate (bps)'),
    )
    metadata_json = models.JSONField(
        null=True,
        blank=True,
        verbose_name=_('Full Metadata (JSON)'),
        help_text=_('Complete ffprobe output for extensibility'),
    )
    # Set by media_files.broadcast_check: the result of reading the end of the
    # file, and the file size it is true for.
    end_state = models.CharField(max_length=12, blank=True, default='', editable=False)
    end_checked_size = models.BigIntegerField(null=True, blank=True, editable=False)
    # Set by media_files.sound_check: the fault of the sound, the file size it
    # was found for, and the size for which somebody said that it is wanted.
    sound_state = models.CharField(max_length=12, blank=True, default='', editable=False)
    sound_checked_size = models.BigIntegerField(null=True, blank=True, editable=False)
    sound_accepted_size = models.BigIntegerField(null=True, blank=True, editable=False)
    thumbnail = models.CharField(
        max_length=500,
        blank=True,
        verbose_name=_('Thumbnail Path'),
        help_text=_('Path to preview image'),
    )

    created_at = models.DateTimeField(
        _('Created at'),
        auto_now_add=True,
    )
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """Meta options for VideoFile."""

        verbose_name = _('Video File')
        verbose_name_plural = _('Video Files')
        ordering = ['-created_at']
        # Allow multiple files with same number in same storage (different paths/versions)
        # Uniqueness is ensured by (number, storage_location, file_path)
        unique_together = [('number', 'storage_location', 'file_path')]
        indexes = [
            models.Index(fields=['number']),
            models.Index(fields=['storage_location', 'is_available']),
            models.Index(fields=['number', 'storage_location']),  # For duplicate detection
        ]

    def __str__(self):
        """Return string representation."""
        return f"{self.number} - {self.filename}"

    @property
    def full_path(self):
        """Return absolute file path."""
        from pathlib import Path
        return str(Path(self.storage_location.path) / self.file_path)

    @property
    def unc_path(self):
        """Return Windows UNC path if configured."""
        if self.storage_location.unc_path:
            # Replace forward slashes with backslashes for Windows
            relative_path = self.file_path.replace('/', '\\')
            # Combine UNC base with relative path
            return f"{self.storage_location.unc_path}\\{relative_path}"
        return None

    @property
    def resolution_display(self):
        """Return formatted resolution string."""
        if self.width and self.height:
            return f"{self.width}x{self.height}"
        return "-"

    @property
    def file_size_mb(self):
        """Return file size in MB."""
        if self.file_size:
            return round(self.file_size / (1024 * 1024), 2)
        return None
    file_size_mb.fget.short_description = _('File size (MB)')

    @property
    def bitrate_mbps(self):
        """Return total bitrate in Mbps."""
        if self.total_bitrate:
            return round(self.total_bitrate / 1_000_000, 2)
        return None

    def get_license(self):
        """Get associated license if exists."""
        from licenses.models import License
        if self.license:
            return self.license
        try:
            return License.objects.get(number=self.number)
        except License.DoesNotExist:
            return None

    def _versions_queryset(self):
        """Base queryset for versioning: same number, exclude preview clips."""
        return VideoFile.objects.filter(number=self.number).exclude(is_preview=True)

    @property
    def has_duplicates(self):
        """Check if there are other (non-preview) versions with same number."""
        return self._versions_queryset().exclude(id=self.id).exists()

    @property
    def duplicate_count(self):
        """Count of other (non-preview) versions."""
        return self._versions_queryset().exclude(id=self.id).count()

    def get_all_versions(self):
        """Get all full versions of this video (including self); excludes preview clips."""
        return self._versions_queryset().order_by('-total_bitrate', '-created_at')

    def set_as_primary(self):
        """Mark this video as primary version (manual override).

        Clears manual primary flag from all other versions with the same number,
        then sets it on this video. Mirrors the admin action
        'Ausgewählte als Hauptversion markieren'.
        """
        VideoFile.objects.filter(
            number=self.number,
        ).exclude(
            id=self.id,
        ).update(is_manual_primary=False)

        self.is_manual_primary = True
        self.save(update_fields=['is_manual_primary'])

    def has_version_suffix(self):
        """Return True for rendered version filenames ending with _vN."""
        return bool(re.search(r'_v\d+$', self.filename.rsplit('.', 1)[0]))

    def is_render_output(self):
        """True for files made by the renderer: previews, _vN versions and
        anything under rendered/. They must never be used as a source."""
        return bool(
            self.is_preview
            or self.has_version_suffix()
            or (self.file_path or '').startswith('rendered/')
        )

    @classmethod
    def render_source_for(cls, number, fallback=None):
        """Return the original video to render for a license number.

        Previews and rendered versions are stored next to the original, so
        "the newest file" picked the preview or a _v1 after a first render
        (a later render then failed on the 10 s preview, or produced _v1_v1
        with the overlays twice). Order: the version marked as primary by
        hand, then the oldest original (the first upload).

        ``fallback`` (e.g. the license's linked video) is used when no
        available original matches, if it is not a render output itself.
        """
        candidates = (
            cls.objects
            .filter(number=number, is_available=True, is_preview=False)
            .exclude(file_path__startswith='rendered/')
            .order_by('-is_manual_primary', 'created_at', 'id')
        )
        for video in candidates:
            if not video.has_version_suffix():
                return video
        if fallback is not None and not fallback.is_render_output():
            return fallback
        return None

    def is_primary_version(self):
        """Check if this is the primary (best quality) version."""
        versions = self.get_all_versions()
        if not versions:
            return True
        
        # Check if any version is manually marked as primary
        manual_primary = versions.filter(is_manual_primary=True).first()
        if manual_primary:
            return manual_primary.id == self.id
        
        # Priority: availability > quality (bitrate + storage) > recency
        # For CUSTOM storage: prefer newer versions if bitrate is not significantly lower
        # (re-rendered versions should become primary)
        
        # Pre-compute values needed for all versions to avoid redundant queries
        all_versions_list = list(versions)
        all_custom = all(
            v.storage_location and v.storage_location.storage_type == 'CUSTOM'
            for v in all_versions_list
        )
        max_bitrate = max((v.total_bitrate or 0 for v in all_versions_list), default=0)
        
        def get_sort_key(v):
            # Always return a tuple of the same structure with comparable types
            # Structure: (is_available: bool, primary_metric_1: int, primary_metric_2: int, created_ts: float)
            
            is_available = bool(v.is_available)
            
            # Determine which metric to use based on storage types
            if all_custom:
                v_bitrate = v.total_bitrate or 0
                if max_bitrate > 0 and v_bitrate >= max_bitrate * 0.8:
                    # For CUSTOM: prefer newer if bitrate is >= 80% of max
                    # primary_metric_1 = recency (higher is newer)
                    # primary_metric_2 = quality as tie-breaker
                    created_ts = self._get_created_timestamp(v)
                    return (
                        is_available,
                        created_ts,  # Recency first for CUSTOM with acceptable quality
                        v_bitrate,   # Quality as tie-breaker
                    )
            
            # Default: quality first, then recency
            # primary_metric_1 = quality score (higher is better)
            # primary_metric_2 = recency (higher is newer)
            quality_score = int(v.get_quality_score() or 0)
            created_ts = self._get_created_timestamp(v)
            return (
                is_available,
                quality_score,
                created_ts,
            )
        
        best = max(all_versions_list, key=get_sort_key)
        
        return best.id == self.id
    
    def _get_created_timestamp(self, v):
        """Get creation timestamp as float for safe comparison."""
        from datetime import datetime, timezone
        created = v.created_at or v.last_scanned or v.updated_at
        if created is None:
            # Use epoch timestamp for null dates
            return 0.0
        # Convert to epoch seconds (timezone-aware datetime assumed)
        if created.tzinfo is None:
            created = created.replace(tzinfo=timezone.utc)
        return created.timestamp()

    def get_quality_score(self):
        """Calculate quality score for comparison."""
        storage_priority = {'ARCHIVE': 1000000000, 'PLAYOUT': 500000000, 'CUSTOM': 0}
        return (
            storage_priority.get(self.storage_location.storage_type, 0) +
            (self.total_bitrate or 0)
        )

    # Codecs not supported by most browsers (Chrome, Firefox, Edge without extensions)
    BROWSER_INCOMPATIBLE_VIDEO_CODECS = ['hevc', 'h265', 'hev1', 'hvc1', 'av1']
    # Codecs supported by all modern browsers
    BROWSER_COMPATIBLE_VIDEO_CODECS = ['h264', 'avc1', 'avc', 'vp8', 'vp9']

    @property
    def is_browser_compatible(self):
        """
        Check if video codec is supported by most browsers.
        
        HEVC/H.265 is NOT supported by Chrome, Firefox, and Edge (without extension).
        Only Safari has native HEVC support.
        
        Returns:
            bool: True if codec is supported by most browsers
        """
        if not self.video_codec:
            return True  # Assume compatible if unknown
        
        codec_lower = self.video_codec.lower()
        
        # Check for incompatible codecs
        for incompatible in self.BROWSER_INCOMPATIBLE_VIDEO_CODECS:
            if incompatible in codec_lower:
                return False
        
        return True

    @property
    def browser_compatibility_message(self):
        """
        Return a user-friendly message about browser compatibility.
        
        Returns:
            str or None: Warning message if incompatible, None if compatible
        """
        if self.is_browser_compatible:
            return None
        
        codec_display = self.video_codec_long or self.video_codec or 'Unknown'
        
        if 'hevc' in self.video_codec.lower() or 'h265' in self.video_codec.lower():
            return _(
                'This video uses H.265/HEVC codec which is not supported by Chrome, Firefox, '
                'and Edge. Only audio will play. Use Safari, or transcode to H.264.'
            )
        
        return _(
            f'This video uses {codec_display} codec which may not be supported by your browser. '
            'Consider transcoding to H.264 for better compatibility.'
        )


class FileOperation(JobMarks):
    """Model representing file operations history."""

    JOB_BUSY = {'status': 'IN_PROGRESS'}
    JOB_FAILED = {'status': 'FAILED'}
    JOB_SINCE = 'performed_at'
    JOB_QUEUES = ('render', 'copy')

    OPERATION_TYPE_CHOICES = [
        ('SCAN', _('Scan')),
        ('COPY', _('Copy')),
        ('MOVE', _('Move')),
        ('DELETE', _('Delete')),
        ('METADATA_UPDATE', _('Metadata Update')),
        ('VERIFY', _('Verify Integrity')),
        ('RENDER', _('Render')),
    ]

    STATUS_CHOICES = [
        ('SUCCESS', _('Success')),
        ('FAILED', _('Failed')),
        ('IN_PROGRESS', _('In Progress')),
        ('CANCELLED', _('Job cancelled')),
    ]

    video_file = models.ForeignKey(
        VideoFile,
        on_delete=models.CASCADE,
        related_name='operations',
        verbose_name=_('Video File'),
    )
    operation_type = models.CharField(
        max_length=20,
        choices=OPERATION_TYPE_CHOICES,
        verbose_name=_('Operation Type'),
    )
    source_location = models.ForeignKey(
        StorageLocation,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='source_operations',
        verbose_name=_('Source Location'),
    )
    destination_location = models.ForeignKey(
        StorageLocation,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='destination_operations',
        verbose_name=_('Destination Location'),
    )
    performed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name=_('Performed By'),
    )
    performed_at = models.DateTimeField(
        auto_now_add=True,
        verbose_name=_('Performed At'),
    )
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default='IN_PROGRESS',
        verbose_name=_('Status'),
    )
    error_message = models.TextField(
        blank=True,
        verbose_name=_('Error Message'),
    )
    details = models.JSONField(
        null=True,
        blank=True,
        verbose_name=_('Details'),
        help_text=_('Additional operation details'),
    )

    class Meta:
        """Meta options for FileOperation."""

        verbose_name = _('File Operation')
        verbose_name_plural = _('File Operations')
        ordering = ['-performed_at']

    def __str__(self):
        """Return string representation."""
        return f"{self.get_operation_type_display()} - {self.video_file} ({self.get_status_display()})"

    def save(self, *args, **kwargs):
        """Note when the work began and ended, wherever it is done."""
        ended = False
        if self.status == 'IN_PROGRESS':
            if self._state.adding and not self.job_queued_at and not self.job_started_at:
                if self.operation_type == 'RENDER':
                    self.job_queued_at = timezone.now()
                else:
                    # Copies are noted in the moment they start.
                    self.job_started_at, self.job_task_id = timezone.now(), current_task_id()
        elif not self.job_finished_at or self.job_end == INTERRUPTED:
            ended = True
            self.job_finished_at, self.job_end = timezone.now(), ''
            if kwargs.get('update_fields') is not None:
                kwargs['update_fields'] = {*kwargs['update_fields'], 'job_finished_at', 'job_end'}
        super().save(*args, **kwargs)
        if ended and self.status == 'SUCCESS' and self.operation_type in ('COPY', 'RENDER'):
            self._settle_earlier()

    @property
    def job_kind(self) -> str:
        """What the page with all jobs calls it."""
        details = self.details or {}
        if self.operation_type != 'RENDER':
            return self.operation_type.lower()
        if details.get('transcode_type'):
            return 'hevc'
        return 'titles' if details.get('titles') or details.get('source') == 'tools_video_render' else 'convert'

    def _settle_earlier(self) -> None:
        """An earlier failure of the same work needs no attention any more."""
        details = self.details or {}
        failed = FileOperation.objects.filter(
            status='FAILED', job_seen_at=None, operation_type=self.operation_type,
            destination_location_id=self.destination_location_id, performed_at__lt=self.performed_at)
        if self.operation_type == 'COPY':
            failed = failed.filter(
                video_file__number=self.video_file.number, video_file__filename=self.video_file.filename)
            same = [one.pk for one in failed if 'folder' not in (one.details or {})
                    or one.details['folder'] == details.get('folder')]
        elif details.get('source_video_id'):
            failed = failed.filter(details__source_video_id=details['source_video_id'])
            same = [one.pk for one in failed if one.job_kind == self.job_kind]
        else:
            return
        if same:
            FileOperation.objects.filter(pk__in=same).update(job_seen_at=timezone.now())


class MediaFilesConfig(models.Model):
    """Configuration for media files module (singleton)."""
    
    # Enable optional video rendering features (ffmpeg presets)
    # Includes a video editor for adding text overlays at the beginning and end of videos:
    # Title, subtitle, author, channel, year
    overlay_rendering_enabled = models.BooleanField(
        default=False,
        verbose_name=_('Overlay Rendering Enabled'),
        help_text=_('Enable video overlay rendering features (text overlays)')
    )
    
    # Auto-copy configuration for planning module
    auto_copy_on_schedule = models.BooleanField(
        default=False,
        verbose_name=_('Auto Copy on Schedule'),
        help_text=_('Automatically copy videos when saving broadcast plans')
    )
    
    auto_copy_to_archive = models.BooleanField(
        default=False,
        verbose_name=_('Auto Copy to Archive'),
        help_text=_('Automatically copy videos to archive storage when planning')
    )
    
    auto_copy_to_playout = models.BooleanField(
        default=False,
        verbose_name=_('Auto Copy to Playout'),
        help_text=_('Automatically copy videos to playout storage when planning')
    )
    
    # Use weekly folders (YYYY_KW_WW format) in playout storage
    use_weekly_folders = models.BooleanField(
        default=True,
        verbose_name=_('Use Weekly Folders'),
        help_text=_('Use weekly folders (YYYY_KW_WW format) in playout storage')
    )
    
    # Protect ARCHIVE storage from deletion
    archive_protected = models.BooleanField(
        default=True,
        verbose_name=_('Archive Protected'),
        help_text=_('Protect ARCHIVE storage from deletion (read-only access)')
    )
    
    # Number of days to consider CUSTOM storage files as "recent"
    # Recent CUSTOM files are preferred over ARCHIVE when selecting source
    source_preference_custom_days = models.IntegerField(
        default=7,
        verbose_name=_('Source Preference Custom Days'),
        help_text=_('Number of days to consider CUSTOM storage files as "recent"')
    )
    
    # Default playout storage for main broadcasts
    # If not set, auto-detects storage containing "000_Sendungen" in path or "Sendungen" in name
    default_playout_storage_name = models.CharField(
        max_length=255,
        blank=True,
        verbose_name=_('Default Playout Storage Name'),
        help_text=_('Default playout storage name (auto-detected if empty)')
    )
    
    default_playout_storage_path = models.CharField(
        max_length=500,
        blank=True,
        verbose_name=_('Default Playout Storage Path'),
        help_text=_('Default playout storage path (auto-detected if empty)')
    )
    
    # Auto-delete videos from CUSTOM storage after successful copy to archive and playout
    auto_delete_from_custom = models.BooleanField(
        default=True,
        verbose_name=_('Auto Delete from Custom'),
        help_text=_('Auto-delete videos from CUSTOM storage after successful copy')
    )
    
    # Verify checksum during video copy operations
    copy_verify_checksum = models.BooleanField(
        default=True,
        verbose_name=_('Copy Verify Checksum'),
        help_text=_('Verify checksum during video copy operations (SHA256)')
    )
    
    # Use faster MD5 checksum for ARCHIVE sources instead of SHA256
    copy_use_md5_for_archive = models.BooleanField(
        default=True,
        verbose_name=_('Copy Use MD5 for Archive'),
        help_text=_('Use faster MD5 checksum for ARCHIVE sources instead of SHA256')
    )
    
    # Supported video formats for file scanning
    supported_formats = models.CharField(
        max_length=200,
        default='mp4,mov,mpeg,mpg',
        verbose_name=_('Supported Video Formats'),
        help_text=_('Comma-separated list of supported video file extensions (e.g., mp4,mov,mpeg,mpg)')
    )
    
    # Auto-transcode HEVC/H.265 videos to H.264 for browser compatibility
    auto_transcode_hevc = models.BooleanField(
        default=False,
        verbose_name=_('Auto Transcode HEVC'),
        help_text=_('Automatically transcode HEVC/H.265 videos to H.264 for browser playback compatibility')
    )
    
    # Default encoding preset for transcoding (e.g., "1080p25_9000k")
    transcode_encode_preset = models.CharField(
        max_length=100,
        default='1080p25_9000k',
        blank=True,
        verbose_name=_('Transcode Encoding Preset'),
        help_text=_('Default encoding preset for transcoding (e.g., "1080p25_9000k")')
    )

    # Default encoding preset for the render actions (standard/preview/
    # intro-outro). Drives the output bitrate via the selected preset.
    render_encode_preset = models.CharField(
        max_length=100,
        default='1080p25_9000k',
        blank=True,
        verbose_name=_('Render Encoding Preset'),
        help_text=_('Encoding preset used by the "Render video" admin actions '
                    '(e.g., "1080p25_9000k"). The bitrate comes from the '
                    'selected preset (tools.VideoEncodePreset or JSON).')
    )

    # --- Cover / thumbnail auto-generation ---
    cover_enabled = models.BooleanField(
        default=False,
        verbose_name=_('Generate covers'),
        help_text=_('Generates cover images (thumbnails) automatically from a frame of the '
                    'video, the data of the license and the branding.')
    )
    cover_logo = models.ImageField(
        upload_to='cover_branding/',
        blank=True,
        null=True,
        verbose_name=_('Logo on covers'),
        help_text=_('Logo (PNG with transparency) drawn on the covers; upload it here. Empty: '
                    'the logo of the organization, else the logo of the server; without both no '
                    'logo.')
    )
    cover_logo_path = models.CharField(
        max_length=500,
        blank=True,
        verbose_name=_('Path of the cover logo (manual)'),
        help_text=_('Optional absolute path on the server instead of an upload. Only used when '
                    'no logo is uploaded above.')
    )
    cover_title_font_path = models.CharField(
        max_length=500,
        blank=True,
        verbose_name=_('Cover font for titles'),
        help_text=_('Absolute path of a .ttf font for headings. Leave empty to use the font that '
                    'comes with OK-Tools (Roboto-Bold).')
    )
    cover_body_font_path = models.CharField(
        max_length=500,
        blank=True,
        verbose_name=_('Cover font for body text'),
        help_text=_('Absolute path of a .ttf font for body text (author, subtitle). Leave empty '
                    'to use the font that comes with OK-Tools (Roboto-Regular).')
    )
    cover_category_colors = models.JSONField(
        null=True,
        blank=True,
        verbose_name=_('Cover colors of the categories'),
        help_text=_('Optional accent color (hex) for a category name, e.g. {"Magazin": '
                    '"#E6007E"}. Categories not listed use a standard palette.')
    )
    cover_template_rules = models.JSONField(
        null=True,
        blank=True,
        verbose_name=_('Cover template rules'),
        help_text=_('Optional cover template for a category name, e.g. {"Trailer": "trailer"}. '
                    'Available: base, journal, trailer. Categories not listed use the template '
                    '"base".')
    )
    cover_output_storage = models.ForeignKey(
        StorageLocation,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='cover_output_configs',
        verbose_name=_('Storage location of covers'),
        help_text=_('Connected storage location the covers are written to. Preferred to a manual path.')
    )
    cover_output_subdir = models.CharField(
        max_length=255,
        blank=True,
        verbose_name=_('Subfolder for covers'),
        help_text=_('Optional subfolder in the chosen storage location (e.g. "covers").')
    )
    cover_output_dir = models.CharField(
        max_length=500,
        blank=True,
        verbose_name=_('Output folder of covers (manual)'),
        help_text=_('Manual path instead of a storage location. Only used when no storage '
                    'location for covers is chosen. Leave empty to use the thumbnail path of the '
                    'exchange export.')
    )

    class Meta:
        verbose_name = _('Media Files Configuration')
        verbose_name_plural = _('Media Files Configuration')
    
    def __str__(self):
        """Return string representation."""
        return str(_("Media Files Configuration"))
    
    def save(self, *args, **kwargs):
        """Ensure only one config instance exists."""
        self.pk = 1
        super().save(*args, **kwargs)
    
    @classmethod
    def get_config(cls):
        """Get the singleton config instance, create if doesn't exist."""
        obj, created = cls.objects.get_or_create(pk=1)
        return obj


class CoverTemplate(models.Model):
    """Editor-configurable rule selecting a cover template (no code needed).

    Rules are evaluated by priority (ascending); the first active rule whose
    pattern matches wins. ``scope`` decides what the pattern is matched
    against. A blank pattern with scope ``channel`` acts as a default rule.
    """

    SCOPE_CHOICES = [
        ('series', _('Series (regex on the title)')),
        ('category', _('Category (regex on the category name)')),
        ('channel', _('Standard of the channel (always matches)')),
    ]
    TEMPLATE_CHOICES = [
        ('base', _('Basic')),
        ('journal', _('Journal (large episode number)')),
        ('trailer', _('Trailer (cinematic)')),
    ]

    name = models.CharField(
        max_length=255,
        verbose_name=_('Name'),
        help_text=_('A name that tells what this rule is for.'),
    )
    scope = models.CharField(
        max_length=20,
        choices=SCOPE_CHOICES,
        default='category',
        verbose_name=_('Applies to'),
    )
    match_pattern = models.CharField(
        max_length=500,
        blank=True,
        verbose_name=_('Search pattern'),
        help_text=_('Regular expression. "Series" is compared with the title of the license, '
                    '"Category" with the name of the category. Leave empty for a standard rule '
                    'of the channel.'),
    )
    template = models.CharField(
        max_length=20,
        choices=TEMPLATE_CHOICES,
        default='base',
        verbose_name=_('Cover template'),
    )
    theme = models.JSONField(
        null=True,
        blank=True,
        verbose_name=_('Theme overrides'),
        help_text=_('Optional overrides, e.g. {"accent": "#FF6B00", "background_style": '
                    '"cinematic"}. background_style: bottom, bottom_left or cinematic.'),
    )
    priority = models.IntegerField(
        default=100,
        verbose_name=_('Order of precedence'),
        help_text=_('Smaller numbers are evaluated first (higher priority).'),
    )
    is_active = models.BooleanField(
        default=True,
        verbose_name=_('In use'),
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        """Meta options for CoverTemplate."""

        verbose_name = _('Cover template rule')
        verbose_name_plural = _('Cover template rules')
        ordering = ['priority', 'id']

    def __str__(self):
        """Return string representation."""
        return f'{self.priority}: {self.name} ({self.get_template_display()})'


class CoverOverlay(models.Model):
    """An uploadable graphic overlay (PNG/SVG) composited onto a cover.

    Overlays are grouped into pools (e.g. "podcast"); a CoverOverlayRule maps a
    title/category pattern to a pool. The overlay's ``text_area`` defines where
    the title/author are drawn so text never lands on the artwork.
    """

    name = models.CharField(
        max_length=255,
        verbose_name=_('Name'),
    )
    pool = models.CharField(
        max_length=100,
        db_index=True,
        verbose_name=_('Pool'),
        help_text=_('Name of the group, e.g. "podcast". A rule links a search pattern to this pool.'),
    )
    image = models.FileField(
        upload_to='cover_overlays/',
        verbose_name=_('Graphic (PNG/SVG)'),
        help_text=_('Transparent PNG or SVG, 16:9 (e.g. 1280×720).'),
    )
    text_area = models.JSONField(
        null=True,
        blank=True,
        verbose_name=_('Text area'),
        help_text=_('Optional: where title and author are drawn, e.g. {"x": 56, "y": 470, "w": '
                    '1168, "h": 180, "align": "left", "color": "#FFFFFF"}. Empty = centered at '
                    'the bottom.'),
    )
    logo_area = models.JSONField(
        null=True,
        blank=True,
        verbose_name=_('Logo area'),
        help_text=_('Optional: position and size of the logo, e.g. {"x": 950, "y": 40, "w": '
                    '260}. Empty = top right.'),
    )
    accent = models.CharField(
        max_length=20,
        blank=True,
        verbose_name=_('Accent color'),
        help_text=_('Optional hex value, e.g. "#E6007E".'),
    )
    use_video_frame = models.BooleanField(
        default=True,
        verbose_name=_('Use a frame of the video'),
        help_text=_('Off: the graphic on a plain background instead of a frame of the video (for '
                    'designs that fill the picture).'),
    )
    darken_frame = models.BooleanField(
        default=True,
        verbose_name=_('Darken the frame'),
        help_text=_('Darken the lower part of the picture so that text stays readable.'),
    )
    draw_logo = models.BooleanField(
        default=True,
        verbose_name=_('Draw the logo'),
        help_text=_('Off if the graphic already contains a logo.'),
    )
    draw_title = models.BooleanField(
        default=True,
        verbose_name=_('Draw the title'),
        help_text=_('Off if the graphic already contains text or this kind of cover should have '
                    'no license title.'),
    )
    # --- Typography of this overlay (empty = the installation's cover fonts) ---
    title_font = models.FileField(
        upload_to='cover_fonts/',
        blank=True,
        verbose_name=_('Font of the title'),
        help_text=_('Optional TTF/OTF for this graphic only. Empty = font from the media files settings.'),
    )
    body_font = models.FileField(
        upload_to='cover_fonts/',
        blank=True,
        verbose_name=_('Font of the author'),
        help_text=_('Optional TTF/OTF for the line below the title.'),
    )
    subtitle_color = models.CharField(
        max_length=20,
        blank=True,
        verbose_name=_('Color of the author'),
        help_text=_('Optional hex value for the line below the title. Empty = color of the title.'),
    )
    uppercase = models.BooleanField(
        default=False,
        verbose_name=_('Title in capital letters'),
    )
    text_outline = models.BooleanField(
        default=True,
        verbose_name=_('Outline around light text'),
        help_text=_('Off if the text stands on an area of its own in the graphic and needs no outline.'),
    )
    title_max_size = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        verbose_name=_('Largest title font size (px)'),
        help_text=_('Optional. Empty = as large as the text area allows.'),
    )

    is_active = models.BooleanField(
        default=True,
        verbose_name=_('In use'),
    )

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        """Meta options for CoverOverlay."""

        verbose_name = _('Cover graphic')
        verbose_name_plural = _('Cover graphics')
        ordering = ['pool', 'name']

    def __str__(self):
        """Return string representation."""
        return f'{self.pool} / {self.name}'


class CoverOverlayRule(models.Model):
    """Maps a title/category pattern to an overlay pool and selection mode."""

    SCOPE_CHOICES = CoverTemplate.SCOPE_CHOICES
    MODE_CHOICES = [
        ('random', _('Random (always the same one for a number)')),
        ('all', _('All (variants and a contact sheet to choose from)')),
    ]

    name = models.CharField(
        max_length=255,
        verbose_name=_('Name'),
    )
    scope = models.CharField(
        max_length=20,
        choices=SCOPE_CHOICES,
        default='series',
        verbose_name=_('Applies to'),
    )
    match_pattern = models.CharField(
        max_length=500,
        blank=True,
        verbose_name=_('Search pattern'),
        help_text=_('Regular expression, e.g. "Podcast". "Series" is compared with the title, '
                    '"Category" with the name of the category.'),
    )
    pool = models.CharField(
        max_length=100,
        blank=True,
        verbose_name=_('Pool'),
        help_text=_('Pool of cover graphics (name of the group). Used when no graphics are chosen below.'),
    )
    overlays = models.ManyToManyField(
        CoverOverlay,
        blank=True,
        related_name='rules',
        verbose_name=_('Particular graphics'),
        help_text=_('Particular graphics for this rule. They take precedence over the pool, so '
                    'one graphic can be used in several rules (e.g. 1, 3, 5 for podcasts; 2, 3 '
                    'for family).'),
    )
    selection_mode = models.CharField(
        max_length=10,
        choices=MODE_CHOICES,
        default='random',
        verbose_name=_('Way of choosing'),
    )
    priority = models.IntegerField(
        default=50,
        verbose_name=_('Order of precedence'),
        help_text=_('Smaller numbers first. Graphic rules come before template rules.'),
    )
    is_active = models.BooleanField(
        default=True,
        verbose_name=_('In use'),
    )

    class Meta:
        """Meta options for CoverOverlayRule."""

        verbose_name = _('Cover graphic rule')
        verbose_name_plural = _('Cover graphic rules')
        ordering = ['priority', 'id']

    def __str__(self):
        """Return string representation."""
        return f'{self.priority}: {self.name} -> {self.pool} ({self.selection_mode})'
