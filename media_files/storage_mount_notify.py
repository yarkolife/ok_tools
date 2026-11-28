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
    logger.info('Storage %s %s', storage.name, 'down' if down else 'back')
