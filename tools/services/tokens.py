"""Access tokens must not reach error texts or logs."""
import re


_TOKEN = re.compile(r'(access_token=)[^&\s"\'<>)]+', re.IGNORECASE)


def without_tokens(text) -> str:
    """The text with the value of every access_token in an address left out.

    The errors of ``requests`` name the whole address of the call. Raise the
    new error ``from None``, otherwise the log shows the first one as well.
    """
    return _TOKEN.sub(r'\1***', str(text))
