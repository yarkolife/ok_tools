from .accounts import find_all
from .accounts import masked
from django.contrib.auth import get_user_model
from django.contrib.auth.backends import ModelBackend
import logging


logger = logging.getLogger('django')


class EmailBackend(ModelBackend):
    """Class to authenticate a user by his/her email address as username."""

    def authenticate(self, request, username=None, password=None, **kwargs):
        """Authenticate a user by his/her email address."""
        if username is None or password is None:
            return
        users = find_all(username)
        if not users:
            # As slow as for a known address, so the time tells nothing.
            get_user_model()().set_password(password)
            logger.warning('Login with unknown address %s.', masked(username))
            return

        # Two old accounts may differ only in upper and lower case.
        for user in users:
            if user.check_password(password) and self.user_can_authenticate(user):
                return user
