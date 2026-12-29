"""Storages the server mounts itself: network shares and other disks.

A superuser enters a share in the admin the way they know it
(\\\\nas\\share\\dir, smb://nas/share, nas:/export or /mnt/disk) with user and
password. Django and Celery run in containers without root and cannot mount,
so OK-Tools only stores it - the password encrypted. The host agent
``deployment/storage/oktools-storage.py`` runs as root every minute
(systemd timer), fetches the list from ``/internal/storage/host-sync/``,
mounts every share at ``<STORAGE_VOLUMES_ROOT>/<slug>`` with a systemd mount
unit, checks that it answers and reports back; ``apply_report`` stores what
it found.

``STORAGE_VOLUMES_ROOT`` (/srv/oktools/volumes) is bind-mounted into web and
every Celery worker under the same path with rslave propagation, so a share
mounted later appears in the running containers and ``StorageLocation.path``
is the same inside and outside. Adding a share restarts nothing.

Storages without ``mount_kind`` keep the old way: ``path`` points to a
directory mounted by hand (fstab, NAS_MOUNT_PATH / CUSTOM_MOUNT_* in .env).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext as _
import base64
import hashlib
import logging
import os
import re
import threading
import time
import unicodedata


logger = logging.getLogger(__name__)

SMB_VERSIONS = ('auto', '3.1.1', '3.0', '2.1', '2.0', '1.0')
# The agent syncs every minute; an older report means its timer (or the
# server) is not running and nothing entered in the admin gets mounted.
AGENT_STALE_AFTER = timedelta(minutes=3)
CHECK_TIMEOUT = 10.0

_HOST = re.compile(r'^[A-Za-z0-9][A-Za-z0-9._-]{0,252}$')
_DRIVE = re.compile(r'^[A-Za-z]:(?:[\\/]|$)')
_NFS = re.compile(r'^([A-Za-z0-9][A-Za-z0-9._-]*):(/.*)$')
# Any other URL (ftp://, http://) would otherwise read as NFS "ftp:" + "//...".
_SCHEME = re.compile(r'^[A-Za-z][A-Za-z0-9+.-]*://')
_CTRL = re.compile(r'[\x00-\x1f\x7f]')
# Never offered as a storage: a bind mount of these would expose the system.
_SYSTEM_DIRS = ('/proc', '/sys', '/dev', '/run', '/etc', '/boot', '/bin', '/sbin', '/lib',
                '/lib64', '/usr', '/root', '/var/lib/docker')
# Directories of the server the agent mounts from; root adds more in
# /etc/oktools/storage-roots. The agent decides, this is the early hint.
_LOCAL_ROOTS = ('/mnt', '/media')
_FERNET_PREFIX = 'gAAAAA'


def volumes_root() -> str:
    """Directory under which the agent mounts every storage."""
    return str(getattr(settings, 'STORAGE_VOLUMES_ROOT', '/srv/oktools/volumes')).rstrip('/')


# ---------------------------------------------------------------- address

class LocationError(ValueError):
    """The address cannot be used as a storage; the message says why."""


@dataclass(frozen=True)
class Location:
    """A parsed storage address."""

    kind: str    # smb | nfs | local
    remote: str  # //host/share/dir | host:/export/dir | /abs/dir


def has_control_chars(value) -> bool:
    """True for a value that must not go into a unit or credentials file."""
    return bool(value) and bool(_CTRL.search(str(value)))


def parse_location(raw: str) -> Location:
    """Turn what the user typed into what mount needs."""
    s = (raw or '').strip()
    if not s:
        raise LocationError(_('The address is empty.'))
    if _CTRL.search(s):
        raise LocationError(_('The address contains control characters.'))
    if _DRIVE.match(s):
        raise LocationError(_(
            'A drive letter (Z:) exists only on the Windows PC - enter the network '
            'address instead, e.g. \\\\192.168.1.10\\Share'))
    low = s.lower()
    if low.startswith(('smb://', 'cifs://')):
        return _smb(s.split('://', 1)[1])
    if s.startswith(('\\\\', '//')):
        return _smb(s)
    if low.startswith('nfs://'):
        host, _sep, path = s[6:].partition('/')
        return _nfs(host, '/' + path)
    if _SCHEME.match(s):
        raise LocationError(_('Only Windows shares (SMB), NFS and directories on the server.'))
    m = _NFS.match(s)
    if m:
        return _nfs(m.group(1), m.group(2))
    if s.startswith('/'):
        return _local(s)
    raise LocationError(_(
        'Unknown address - use \\\\server\\share, smb://server/share, server:/export '
        'or a directory on the server (/mnt/...).'))


def _segments(path: str) -> list:
    parts = [p for p in re.split(r'[\\/]+', path) if p]
    if any(p in ('.', '..') for p in parts):
        raise LocationError(_("'.' and '..' are not allowed in the address."))
    return parts


def _smb(body: str) -> Location:
    parts = _segments(body)
    if len(parts) < 2:
        raise LocationError(_('A Windows share needs a server and a share name: \\\\server\\share'))
    host = parts[0]
    if not _HOST.match(host):
        raise LocationError(_('Invalid server name: %(host)s') % {'host': host})
    return Location('smb', '//' + '/'.join(parts))


def _nfs(host: str, path: str) -> Location:
    if not _HOST.match(host):
        raise LocationError(_('Invalid server name: %(host)s') % {'host': host})
    parts = _segments(path)
    if not parts:
        raise LocationError(_('An NFS export needs a path: server:/export'))
    return Location('nfs', f'{host}:/' + '/'.join(parts))


def _local(path: str) -> Location:
    norm = '/' + '/'.join(_segments(path))
    if norm == '/' or any(norm == d or norm.startswith(d + '/') for d in _SYSTEM_DIRS):
        raise LocationError(_('%(path)s is a system directory.') % {'path': norm})
    root = volumes_root()
    if norm == root or norm.startswith(root + '/'):
        raise LocationError(_(
            'Storages are mounted under %(root)s - choose the original directory.') % {'root': root})
    return Location('local', norm)


# ---------------------------------------------------------------- names

def slugify(name: str) -> str:
    """Directory name of a storage under the volumes root."""
    s = (name or '').strip().lower()
    for a, b in (('ä', 'ae'), ('ö', 'oe'), ('ü', 'ue'), ('ß', 'ss')):
        s = s.replace(a, b)
    s = unicodedata.normalize('NFKD', s).encode('ascii', 'ignore').decode()
    s = re.sub(r'[^a-z0-9]+', '-', s).strip('-')
    return s[:32].strip('-') or 'speicher'


def unique_slug(name: str, exclude_pk=None) -> str:
    """A slug no other storage uses."""
    from media_files.models import StorageLocation

    base = slugify(name)
    taken = set(StorageLocation.objects.exclude(pk=exclude_pk).exclude(mount_slug='')
                .values_list('mount_slug', flat=True))
    slug, n = base, 2
    while slug in taken:
        slug = f'{base[:29]}-{n}'
        n += 1
    return slug


def mount_path(slug: str) -> str:
    """Where the agent mounts the storage ``slug`` (same path in the containers)."""
    return f'{volumes_root()}/{slug}'


# ---------------------------------------------------------------- password

def _fernet():
    from cryptography.fernet import Fernet

    key = getattr(settings, 'STORAGE_SECRET_KEY', '') or ''
    if not key:
        # Derived from SECRET_KEY: changing that key means entering the share
        # passwords again (decrypt() then returns '' and the mount fails with
        # "access denied").
        digest = hashlib.sha256(b'oktools-storage-mounts:' + settings.SECRET_KEY.encode()).digest()
        key = base64.urlsafe_b64encode(digest).decode()
    return Fernet(key.encode() if isinstance(key, str) else key)


def encrypt(plaintext: str) -> str:
    """Encrypted form of a share password ('' stays '')."""
    if not plaintext:
        return ''
    if plaintext.startswith(_FERNET_PREFIX):
        try:
            _fernet().decrypt(plaintext.encode())
            return plaintext  # already encrypted
        except Exception:  # noqa: BLE001 - a password may look like a token
            pass
    return _fernet().encrypt(plaintext.encode()).decode()


def decrypt(token: str) -> str:
    """Clear text of a stored password; '' when it cannot be decrypted."""
    if not token:
        return ''
    try:
        return _fernet().decrypt(token.encode()).decode()
    except Exception:  # noqa: BLE001
        logger.warning('A storage password cannot be decrypted (SECRET_KEY changed?)')
        return ''


# ---------------------------------------------------------------- admin

def _check_local_root(path: str) -> None:
    roots = agent_report().report.get('local_roots')
    if not isinstance(roots, list) or not roots:
        roots = _LOCAL_ROOTS
    if not any(path == root or path.startswith(f'{root}/') for root in roots):
        raise ValidationError({'mount_location': _(
            '%(path)s is not in a directory the server allows (%(roots)s). An administrator '
            'of the server adds more in /etc/oktools/storage-roots.'
        ) % {'path': path, 'roots': ', '.join(map(str, roots))}})


def clean_mount(storage) -> None:
    """Validate the connection fields and derive kind, source and path.

    Raises ValidationError with field names, for the admin form.
    """
    try:
        loc = parse_location(storage.mount_location)
    except LocationError as exc:
        raise ValidationError({'mount_location': str(exc)}) from exc
    if loc.kind == 'local':
        _check_local_root(loc.remote)
    if storage.smb_version not in SMB_VERSIONS:
        raise ValidationError({'smb_version': _('Unknown SMB version.')})
    for field in ('name', 'mount_username', 'mount_domain'):
        if has_control_chars(getattr(storage, field)):
            raise ValidationError({field: _('Contains control characters.')})

    from media_files.models import StorageLocation

    other = (StorageLocation.objects.exclude(pk=storage.pk)
             .filter(mount_remote=loc.remote).exclude(mount_remote='').first())
    if other is not None:
        raise ValidationError({'mount_location': _(
            'This share is already set up as "%(name)s".') % {'name': other.name}})

    # The kind follows the address; the choice only says "mounted by the server".
    storage.mount_kind = loc.kind
    storage.mount_remote = loc.remote
    storage.mount_location = storage.mount_location.strip()
    if loc.kind == StorageLocation.MOUNT_SMB:
        user = (storage.mount_username or '').strip()
        domain = (storage.mount_domain or '').strip()
        if '\\' in user and not domain:
            domain, user = user.split('\\', 1)  # Windows habit: DOMAIN\user
        storage.mount_username, storage.mount_domain = user, domain
    else:
        # NFS exports and local directories have no login.
        storage.mount_username = storage.mount_domain = storage.mount_password = ''
        storage.smb_version = 'auto'
    if not storage.mount_slug:
        storage.mount_slug = unique_slug(storage.name, exclude_pk=storage.pk)
    storage.path = mount_path(storage.mount_slug)


def config_snapshot(storage) -> tuple:
    """What the agent applies; a change raises ``mount_config_version``."""
    return (storage.mount_kind, storage.mount_remote, storage.mount_username,
            storage.mount_domain, storage.mount_password, storage.smb_version,
            storage.mount_read_only, storage.is_active, storage.name)


def note_config_change(storage, before) -> None:
    """Before save: mark the storage for the agent when its mount changed."""
    if not storage.mount_kind:
        return
    if before is None or config_snapshot(storage) != before:
        storage.mount_config_version = (storage.mount_config_version or 0) + 1
        storage.mount_status = (storage.MOUNT_STATUS_PENDING if storage.is_active
                                else storage.MOUNT_STATUS_OFF)


def agent_report():
    """The singleton with the last host report (created on first use)."""
    from media_files.models import StorageAgentReport

    obj, _created = StorageAgentReport.objects.get_or_create(pk=1)
    return obj


def agent_online(report=None) -> bool:
    """True when the agent reported within the last few minutes."""
    report = report or agent_report()
    return bool(report.reported_at and timezone.now() - report.reported_at <= AGENT_STALE_AFTER)


# ---------------------------------------------------------------- agent sync

def agent_storages() -> list:
    """What the agent mounts: every storage mounted by the server.

    Carries the passwords in clear text - only for the credentials files the
    agent writes (root-readable only) over the loopback interface.
    """
    from media_files.models import StorageLocation

    rows = StorageLocation.objects.exclude(mount_kind='').exclude(mount_slug='').order_by('pk')
    return [{
        'id': row.pk,
        'slug': row.mount_slug,
        'name': row.name,
        'kind': row.mount_kind,
        'remote': row.mount_remote,
        'username': row.mount_username,
        'password': decrypt(row.mount_password),
        'domain': row.mount_domain,
        'smb_version': row.smb_version,
        'read_only': row.mount_read_only,
        'enabled': row.is_active,
        'config_version': row.mount_config_version,
    } for row in rows]


def _int_or_none(value):
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def status_from(state: dict, storage) -> str:
    """Connection status from one storage's entry of the agent report."""
    if not storage.is_active:
        return storage.MOUNT_STATUS_OFF
    if state.get('mounted') and state.get('responding'):
        if state.get('pending') or state.get('applied_version') != storage.mount_config_version:
            return storage.MOUNT_STATUS_PENDING
        return storage.MOUNT_STATUS_OK
    if state.get('pending') and not state.get('error'):
        return storage.MOUNT_STATUS_PENDING
    return storage.MOUNT_STATUS_ERROR


def apply_report(report: dict, states: dict) -> None:
    """Store what the agent found; notify when a storage goes down or comes back."""
    from media_files.models import StorageLocation

    now = timezone.now()
    host = agent_report()
    host.report, host.reported_at = report if isinstance(report, dict) else {}, now
    host.save()
    if not isinstance(states, dict):
        return
    for storage in StorageLocation.objects.exclude(mount_kind='').filter(
            pk__in=[int(k) for k in states if str(k).isdigit()]):
        state = states.get(str(storage.pk))
        if not isinstance(state, dict):
            continue
        _store_state(storage, state, now)


def _store_state(storage, state: dict, now) -> None:
    was_up = storage.mount_state.get('up')
    down_notified = storage.mount_state.get('down_notified', False)
    status = status_from(state, storage)
    up = bool(state.get('mounted') and state.get('responding'))
    error = str(state.get('error') or '')[:2000]
    keep = {k: v for k, v in state.items() if k != 'password'}
    keep['up'] = up
    if storage.is_active and was_up and not up and not down_notified:
        keep['down_notified'] = True
        _notify(storage, down=True, error=error)
    elif up and down_notified:
        _notify(storage, down=False, error='')
    elif down_notified and not up:
        keep['down_notified'] = True
    storage.mount_state = keep
    storage.mount_status = status
    storage.mount_error = '' if status == storage.MOUNT_STATUS_OK else error
    storage.mount_free_bytes = _int_or_none(state.get('free_bytes'))
    storage.mount_total_bytes = _int_or_none(state.get('total_bytes'))
    storage.mount_checked_at = now
    StorageLocation = type(storage)
    StorageLocation.objects.filter(pk=storage.pk).update(
        mount_state=storage.mount_state, mount_status=status, mount_error=storage.mount_error,
        mount_free_bytes=storage.mount_free_bytes, mount_total_bytes=storage.mount_total_bytes,
        mount_checked_at=now)


def _notify(storage, down: bool, error: str) -> None:
    from media_files import storage_mount_notify

    transaction.on_commit(lambda: storage_mount_notify.storage_changed(storage.pk, down, error))


# ---------------------------------------------------------------- check now

def probe(path: str, timeout: float = CHECK_TIMEOUT) -> dict:
    """Does the directory answer? statvfs and one directory entry, in a thread:
    on a share whose server is gone the call can block for a long time."""
    box: dict = {}

    def work() -> None:
        t0 = time.monotonic()
        try:
            vfs = os.statvfs(path)
            with os.scandir(path) as it:
                next(it, None)
            box.update(total_bytes=vfs.f_blocks * vfs.f_frsize,
                       free_bytes=vfs.f_bavail * vfs.f_frsize,
                       latency_ms=round((time.monotonic() - t0) * 1000))
        except OSError as exc:
            box['error'] = _('Read error: %(error)s') % {'error': exc.strerror or exc}

    th = threading.Thread(target=work, daemon=True)
    th.start()
    th.join(timeout)
    if th.is_alive():
        return {'responding': False, 'error': _(
            'The storage does not answer (no answer within %(s)d s)') % {'s': timeout}}
    return {'responding': 'error' not in box, **box}


def check_now(storage) -> dict:
    """Check from the web container whether the storage answers, and store it.

    The share is visible here through the rslave bind mount; whether it is
    mounted at all is decided by the mount table of this container.
    """
    result = probe(storage.path)
    mounted = _is_mount_point(storage.path) if storage.mount_kind else True
    if storage.mount_kind and not mounted:
        result = {'responding': False, 'error': _(
            'Not mounted - the server has not connected it (yet). See the error of '
            'the last attempt, or whether the storage agent runs on the server.')}
    state = dict(storage.mount_state or {})
    state.update(result, mounted=mounted, checked_by='admin',
                 applied_version=state.get('applied_version'))
    if storage.mount_kind:
        _store_state(storage, state, timezone.now())
    return result


def _is_mount_point(path: str) -> bool:
    try:
        return os.path.ismount(path)
    except OSError:
        return False


def human_bytes(value) -> str:
    """'1.2 TB' for the admin."""
    if value is None:
        return ''
    size = float(value)
    for unit in ('B', 'KB', 'MB', 'GB', 'TB', 'PB'):
        if size < 1000 or unit == 'PB':
            return f'{size:.0f} {unit}' if unit in ('B', 'KB') else f'{size:.1f} {unit}'
        size /= 1000
    return ''
