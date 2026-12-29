"""Address of the client behind the reverse proxy."""

import ipaddress


def client_ip(request) -> str:
    """Return the address of the client, '' if it is unknown.

    nginx overwrites ``X-Real-IP`` with the address it sees and appends the
    same address to ``X-Forwarded-For``; everything before the last entry
    comes from the client and can be forged.
    """
    meta = request.META
    for value in (
        meta.get('HTTP_X_REAL_IP', ''),
        meta.get('HTTP_X_FORWARDED_FOR', '').rsplit(',', 1)[-1],
        meta.get('REMOTE_ADDR', ''),
    ):
        try:
            return str(ipaddress.ip_address(value.strip()))
        except ValueError:
            continue
    return ''
