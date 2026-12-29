"""Address of the client behind nginx."""

from django.test import RequestFactory
from ok_tools.client_ip import client_ip
import pytest


@pytest.mark.parametrize('headers, expected', [
    ({}, '127.0.0.1'),
    ({'HTTP_X_REAL_IP': '203.0.113.9', 'HTTP_X_FORWARDED_FOR': '1.2.3.4, 198.51.100.1'}, '203.0.113.9'),
    # The first values come from the client.
    ({'HTTP_X_FORWARDED_FOR': '1.2.3.4, 203.0.113.9'}, '203.0.113.9'),
    ({'HTTP_X_REAL_IP': 'x', 'HTTP_X_FORWARDED_FOR': '1.2.3.4, <b>'}, '127.0.0.1'),
    ({'HTTP_X_REAL_IP': ' 2001:DB8::1 '}, '2001:db8::1'),
    ({'REMOTE_ADDR': ''}, ''),
])
def test_client_ip(headers, expected):
    assert client_ip(RequestFactory().get('/', **headers)) == expected
