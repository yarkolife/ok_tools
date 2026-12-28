"""Send a single encrypted Web Push message."""

from base64 import urlsafe_b64decode
from base64 import urlsafe_b64encode
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from urllib.parse import unquote
from urllib.parse import urlsplit
import hashlib
import http_ece
import json
import math
import re
import requests
import time


SENT, GONE, RETRY, FAILED = 'sent', 'gone', 'retry', 'failed'
_SUFFIXES = ('.push.apple.com', '.push.services.mozilla.com', '.notify.windows.com')
_LABEL = re.compile(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?')


class PushError(Exception):
    """The subscription contains an invalid endpoint or key."""


@dataclass(frozen=True)
class Result:
    """Delivery outcome with an optional retry delay in seconds."""

    outcome: str
    status: int | None
    detail: str
    retry_after: int | None


def _encode(data: bytes) -> str:
    return urlsafe_b64encode(data).decode('ascii').rstrip('=')


def _decode(value: str, size: int) -> bytes:
    length = (size * 8 + 5) // 6
    padding = '=' * (-length % 4)
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_-]+={0,2}', value):
        raise PushError('Invalid key encoding')
    raw = value.rstrip('=')
    if len(raw) != length or value not in (raw, raw + padding):
        raise PushError('Invalid key length or padding')
    return urlsafe_b64decode(raw + padding)


def _public(key: ec.EllipticCurvePrivateKey) -> str:
    return _encode(key.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint,
    ))


def generate_keys() -> tuple[str, str]:
    """Return the base64url VAPID private scalar and application server key."""
    key = ec.generate_private_key(ec.SECP256R1())
    return _encode(key.private_numbers().private_value.to_bytes(32, 'big')), _public(key)


def check_subscription(endpoint: str, p256dh: str, auth: str) -> None:
    """Validate the destination and browser keys before contacting a push service."""
    if (not isinstance(endpoint, str) or len(endpoint) > 2000
            or not endpoint.isprintable() or re.search(r'[\s\\#]', endpoint)):
        raise PushError('Invalid push endpoint')
    try:
        url = urlsplit(endpoint)
        host = url.hostname or ''
    except ValueError:
        raise PushError('Invalid push endpoint') from None
    if (url.scheme != 'https' or not url.netloc.isascii()
            or url.netloc.lower() not in (host, host + ':443')
            or len(host) > 253 or not all(_LABEL.fullmatch(s) for s in host.split('.'))
            or not (host == 'fcm.googleapis.com' or host.endswith(_SUFFIXES))):
        raise PushError('Invalid push destination')
    try:
        ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), _decode(p256dh, 65))
    except ValueError:
        raise PushError('Invalid subscription public key') from None
    _decode(auth, 16)


def _encrypt(data: bytes, p256dh: str, auth: str, *,
             sender_key: ec.EllipticCurvePrivateKey | None = None,
             salt: bytes | None = None) -> bytes:
    """Use a fresh ECDH key per message, independent of the VAPID key."""
    return http_ece.encrypt(
        data, version='aes128gcm', salt=salt, rs=4096,
        private_key=sender_key or ec.generate_private_key(ec.SECP256R1()),
        dh=_decode(p256dh, 65), auth_secret=_decode(auth, 16),
    )


def _json(value: dict) -> bytes:
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode()


def _authorization(host: str, private_key: str, subject: str) -> str:
    key = ec.derive_private_key(int.from_bytes(_decode(private_key, 32), 'big'), ec.SECP256R1())
    header = _encode(_json({'typ': 'JWT', 'alg': 'ES256'}))
    claims = _encode(_json({'aud': 'https://' + host, 'exp': int(time.time()) + 43200, 'sub': subject}))
    token = f'{header}.{claims}'
    signature = key.sign(token.encode(), ec.ECDSA(hashes.SHA256()))
    # JOSE uses fixed-width integers instead of the DER returned by cryptography.
    r, s = decode_dss_signature(signature)
    raw = r.to_bytes(32, 'big') + s.to_bytes(32, 'big')
    return f'vapid t={token}.{_encode(raw)}, k={_public(key)}'


def _retry_after(value: str) -> int | None:
    value = value.strip()
    if re.fullmatch('[0-9]+', value):
        return min(3600, int(value.lstrip('0')[:5] or '0'))
    try:
        date = parsedate_to_datetime(value)
        if date.tzinfo is not None:
            return max(0, min(3600, math.ceil(date.timestamp() - time.time())))
    except (ValueError, TypeError, OverflowError, OSError):
        pass
    return None


def _outcome(status: int) -> str:
    if status in (200, 201, 202, 204):
        return SENT
    if status in (404, 410):
        return GONE
    if status == 429 or 500 <= status < 600:
        return RETRY
    return FAILED


def _detail(text: str, endpoint: str, *keys: str) -> str:
    """Discard reflected credentials before truncating a provider response."""
    url = urlsplit(endpoint)
    parts = [endpoint, url.path, url.query]
    parts.extend(segment for segment in url.path.split('/') if len(segment) >= 8)
    parts.extend(item.partition('=')[-1] for item in url.query.split('&'))
    parts.extend(key.rstrip('=') for key in keys)
    decoded = unquote(text.replace(r'\/', '/'))
    if any(part and unquote(part) in decoded for part in parts):
        return '[redacted]'
    return text[:200]


def send(*, endpoint: str, p256dh: str, auth: str, payload: dict, private_key: str,
         subject: str, ttl: int, urgency: str = 'normal', topic: str = '') -> Result:
    """Make one delivery attempt and leave retry scheduling to the caller."""
    check_subscription(endpoint, p256dh, auth)
    data = _json(payload)
    if len(data) > 3000:
        raise ValueError('Web Push JSON exceeds 3000 bytes')
    authorization = _authorization(urlsplit(endpoint).hostname, private_key, subject)
    headers = {
        'Authorization': authorization,
        'Content-Encoding': 'aes128gcm',
        'Content-Type': 'application/octet-stream',
        'TTL': str(ttl),
        'Urgency': urgency,
    }
    if topic:
        headers['Topic'] = _encode(hashlib.sha256(topic.encode()).digest())[:32]
    body = _encrypt(data, p256dh, auth)
    try:
        response = requests.post(endpoint, data=body, headers=headers,
                                 timeout=(5, 10), allow_redirects=False)
    except requests.RequestException as exc:
        # Exception messages can contain the complete endpoint.
        return Result(RETRY, None, type(exc).__name__, None)

    outcome = _outcome(response.status_code)
    delay = _retry_after(response.headers.get('Retry-After', '')) if outcome == RETRY else None
    token, public = authorization.removeprefix('vapid t=').split(', k=')
    detail = _detail(response.text, endpoint, p256dh, auth, private_key, public, token)
    return Result(outcome, response.status_code, detail, delay)
