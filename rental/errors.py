"""Error texts for people, without the inner workings of the server."""
from django.core.exceptions import ValidationError
from django.http import Http404
from django.utils.translation import gettext as _
import logging


logger = logging.getLogger('django')


def error_text(exc):
    """Return what a user may read about ``exc``; the details go to the log.

    Only validation errors are written for users. The text of any other
    exception can name tables, columns, paths or foreign records.
    """
    if isinstance(exc, ValidationError):
        return '; '.join(exc.messages)
    if isinstance(exc, Http404):
        return _('Not found.')
    logger.error('Unexpected error in the rental app', exc_info=exc)
    return _('Something went wrong. Please try again; if it happens again, tell the administrators.')
