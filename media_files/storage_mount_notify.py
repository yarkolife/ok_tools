"""Notify when a storage the server mounts goes down or comes back.

Only notifications inside OK-Tools (notifications module), no e-mail.
"""

from django.urls import reverse
import logging


logger = logging.getLogger(__name__)

DOWN = 'media_files.storage_down'
BACK = 'media_files.storage_back'


def storage_changed(pk: int, down: bool, error: str) -> None:
    """Emit the event (after the agent report was committed)."""
    from media_files.models import StorageLocation

    storage = StorageLocation.objects.filter(pk=pk).first()
    if storage is None:
        return
    code = DOWN if down else BACK
    try:
        from notifications.services import emit
    except ImportError:  # notifications module not installed
        return
    emit(code, obj=storage,
         payload={'name': storage.name, 'error': error, 'remote': storage.mount_remote,
                  'url': reverse('admin:media_files_storagelocation_change', args=[pk])},
         dedup_key=f'{code}|{pk}|{storage.mount_state.get("checked_at") or ""}')
    if not down:
        _close_down_items(storage)
    logger.info('Storage %s %s', storage.name, 'down' if down else 'back')


def _close_down_items(storage) -> int:
    """The share is back: the open "share lost" items need nobody any more."""
    from django.contrib.contenttypes.models import ContentType
    from django.utils import timezone
    from notifications.models import UserNotification

    now = timezone.now()
    return (
        UserNotification.objects
        .filter(event__event_type=DOWN,
                event__content_type=ContentType.objects.get_for_model(storage),
                event__object_id=storage.pk,
                dismissed_at__isnull=True)
        .update(dismissed_at=now, read_at=now)
    )
