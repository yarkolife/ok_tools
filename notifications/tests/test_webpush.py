"""Offline Web Push interoperability and delivery tests."""

from base64 import urlsafe_b64decode
from base64 import urlsafe_b64encode
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
from email.utils import formatdate
from notifications import webpush
from unittest.mock import Mock
import http_ece
import json
import pytest
import re
import requests
import time


ENDPOINT = 'https://FCM.googleapis.com:443/send/secret-device'
SUBJECT = 'https://example.org'
AUTH = 'BTBZMqHH6r4Tts7J_aSIgg'
RECEIVER = ('BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcx'
            'aOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4')


def decode(value: str) -> bytes:
    return urlsafe_b64decode(value + '=' * (-len(value) % 4))


def key(value: str) -> ec.EllipticCurvePrivateKey:
    return ec.derive_private_key(int.from_bytes(decode(value), 'big'), ec.SECP256R1())


def test_rfc8291_section_5() -> None:
    body = webpush._encrypt(
        b'When I grow up, I want to be a watermelon', RECEIVER, AUTH,
        sender_key=key('yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw'),
        salt=decode('DGv6ra1nlYgDCS1FRnbzlw'),
    )
    assert body == decode(
        'DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27ml'
        'mlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A_yl95bQpu6cVPT'
        'pK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN'
    )


@pytest.fixture
def post(monkeypatch: pytest.MonkeyPatch) -> Mock:
    mock = Mock(return_value=Mock(status_code=201, text='', headers={}))
    monkeypatch.setattr(requests, 'post', mock)
    return mock


@pytest.fixture
def params() -> dict:
    return dict(endpoint=ENDPOINT, auth=AUTH, p256dh=RECEIVER, subject=SUBJECT,
                private_key=webpush.generate_keys()[0], ttl=90, payload={'title': 'Grüße für Köln'})


def test_round_trip(post: Mock, params: dict) -> None:
    private, public = webpush.generate_keys()
    params.update(private_key=private, topic='Beiträge / ' * 10, urgency='high')
    start = int(time.time())
    webpush.send(**params)
    assert post.call_args.args == (ENDPOINT,)
    args = post.call_args.kwargs
    assert args['timeout'] == (5, 10)
    assert args['allow_redirects'] is False
    assert 'proxies' not in args
    headers = args['headers']
    assert headers['Content-Encoding'] == 'aes128gcm'
    assert headers['Content-Type'] == 'application/octet-stream'
    assert headers['TTL'] == '90'
    assert headers['Urgency'] == 'high'
    assert re.fullmatch('[A-Za-z0-9_-]{32}', headers['Topic'])
    plaintext = http_ece.decrypt(
        args['data'], version='aes128gcm', auth_secret=decode(AUTH),
        private_key=key('q1dXpw3UpT5VOmu_cf_v6ih07Aems3njxI-JWgLcM94'),
    )
    assert json.loads(plaintext) == params['payload']
    assert 'Grüße'.encode() in plaintext
    token, server = headers['Authorization'].split(', k=')
    assert server == public and '=' not in server
    assert token.startswith('vapid t=')
    header, claims, signature = token[8:].split('.')
    assert json.loads(decode(header))['alg'] == 'ES256'
    payload = json.loads(decode(claims))
    assert payload['aud'] == 'https://fcm.googleapis.com'
    assert payload['sub'] == SUBJECT
    assert start + 43200 <= payload['exp'] <= int(time.time()) + 43200
    raw = decode(signature)
    assert len(raw) == 64
    der = encode_dss_signature(int.from_bytes(raw[:32], 'big'), int.from_bytes(raw[32:], 'big'))
    verifier = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), decode(public))
    verifier.verify(der, f'{header}.{claims}'.encode(), ec.ECDSA(hashes.SHA256()))
    webpush.send(**params)
    assert post.call_args.kwargs['headers']['Topic'] == headers['Topic']
    assert post.call_args.kwargs['data'] != args['data']


@pytest.mark.parametrize('host', [
    'fcm.googleapis.com', 'web.push.apple.com', 'updates.push.services.mozilla.com',
    'a.b.NOTIFY.windows.com:443',
])
def test_destinations(host: str) -> None:
    webpush.check_subscription(f'https://{host}/push', RECEIVER + '=', AUTH + '==')


@pytest.mark.parametrize('endpoint', [
    'https://push.apple.com.evil.example', 'https://evilpush.apple.com', 'https://push.apple.com',
    'https://sub.fcm.googleapis.com', 'http://fcm.googleapis.com', 'https://u:p@fcm.googleapis.com',
    'https://@fcm.googleapis.com', 'https://fcm.googleapis.com:8443', 'https://127.0.0.1',
    'https://[::1]', 'https://evil.example\\@fcm.googleapis.com', 'https://fcm.googleapis.com.',
    'https://.push.apple.com', 'https://evil%2f.push.apple.com', 'https://fcm.googleapis.com:',
    ENDPOINT + '\n', ENDPOINT + '\x00', ENDPOINT + '\\evil', ENDPOINT + 'a' * 2000,
])
def test_invalid_destination(post: Mock, params: dict, endpoint: str) -> None:
    params['endpoint'] = endpoint
    with pytest.raises(webpush.PushError):
        webpush.send(**params)
    post.assert_not_called()


@pytest.mark.parametrize('point,auth', [
    (urlsafe_b64encode(b'\x04' + bytes(64)).decode(), AUTH), ('bad', AUTH),
    (RECEIVER, 'short'), (RECEIVER, AUTH + '!'), (RECEIVER, AUTH + '='),
])
def test_invalid_keys(point: str, auth: str) -> None:
    with pytest.raises(webpush.PushError):
        webpush.check_subscription(ENDPOINT, point, auth)


def test_byte_limit(post: Mock, params: dict) -> None:
    params['payload'] = {'x': 'ü' * 1496}
    webpush.send(**params)
    assert len(post.call_args.kwargs['data']) < 4096
    params['payload']['x'] += 'a'
    with pytest.raises(ValueError):
        webpush.send(**params)
    post.assert_called_once()


@pytest.mark.parametrize('status,outcome', [
    (200, 'sent'), (201, 'sent'), (202, 'sent'), (204, 'sent'), (404, 'gone'), (410, 'gone'),
    (429, 'retry'), (500, 'retry'), (503, 'retry'), (307, 'failed'), (403, 'failed'),
])
def test_delivery(post: Mock, params: dict, status: int, outcome: str) -> None:
    post.return_value.status_code = status
    post.return_value.headers = {'Retry-After': '10000'}
    post.return_value.text = 'x' * 220
    delay = 3600 if outcome == 'retry' else None
    assert webpush.send(**params) == webpush.Result(outcome, status, 'x' * 200, delay)
    assert 'Topic' not in post.call_args.kwargs['headers']
    assert post.call_args.kwargs['allow_redirects'] is False
    post.assert_called_once()


def test_retry_dates() -> None:
    assert webpush._retry_after('12') == 12
    assert webpush._retry_after('bad date') is None
    assert webpush._retry_after(formatdate(0, usegmt=True)) == 0
    assert 58 <= webpush._retry_after(formatdate(time.time() + 60, usegmt=True)) <= 60


@pytest.mark.parametrize('error', [requests.Timeout, requests.ConnectionError])
def test_network_failure(post: Mock, params: dict, caplog: pytest.LogCaptureFixture,
                         error: type[Exception]) -> None:
    post.side_effect = error(ENDPOINT)
    result = webpush.send(**params)
    assert result.outcome == 'retry' and result.status is None
    assert 'secret-device' not in result.detail + caplog.text


def test_reflected_secrets(post: Mock, params: dict, caplog: pytest.LogCaptureFixture) -> None:
    for secret in (ENDPOINT, '/send/secret-device', RECEIVER, AUTH, params['private_key']):
        post.return_value.text = 'Rejected ' + secret
        result = webpush.send(**params)
        assert secret not in result.detail + caplog.text
        assert 'secret-device' not in result.detail + caplog.text
