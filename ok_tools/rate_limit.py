"""Limits for public forms, counted in the cache."""

from django.core.cache import cache
import hashlib
import logging


logger = logging.getLogger('django')

PREFIX = 'rate-limit'
HOUR = 3600


def exceeded(scope: str, who: str, limit: int, seconds: int = HOUR) -> bool:
    """Count one attempt of ``who``; True when there were more than ``limit``.

    Without a cache nothing is limited: the forms are more important.
    """
    key = f'{PREFIX}:{scope}:{hashlib.sha256(who.encode()).hexdigest()[:32]}'
    try:
        if cache.add(key, 1, seconds):
            return False
        return cache.incr(key) > limit
    except ValueError:
        # Ran out between the two calls.
        return False
    except Exception:
        logger.exception('Rate limit %s could not be counted.', scope)
        return False
