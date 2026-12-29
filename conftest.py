from contributions.models import DisaImport
from datetime import date
from datetime import datetime
from datetime import timedelta
from django.contrib.messages.storage.fallback import FallbackStorage
from django.core import mail
from django.http import HttpRequest
from django.urls import reverse_lazy
from licenses.models import default_category
from ok_tools.datetime import TZ
from ok_tools.testing import DOMAIN
from ok_tools.testing import EMAIL
from ok_tools.testing import PWD
from ok_tools.testing import create_contribution
from ok_tools.testing import create_disaimport
from ok_tools.testing import create_license
from ok_tools.testing import create_project
from ok_tools.testing import create_user
from projects.models import Project
from projects.models import ProjectLeader
from projects.models import default_category as default_project_category
from projects.models import default_target_group
import pytest
import uuid
import zope.testbrowser.browser


# Django management commands named test_* (e.g. rental's
# `test_nextcloud_calendar`) match the test_*.py python_files pattern but
# are not pytest tests.
collect_ignore_glob = ['*/management/commands/test_*.py']


@pytest.fixture(scope="session", autouse=True)
def _patch_postgresql_flush():
    """Patch PostgreSQL flush to always use CASCADE to avoid FK constraint errors."""
    from django.db.backends.postgresql import operations
    original_sql_flush = operations.DatabaseOperations.sql_flush

    def patched_sql_flush(self, style, tables, *, reset_sequences=False, allow_cascade=False):
        return original_sql_flush(
            self, style, tables, reset_sequences=reset_sequences, allow_cascade=True
        )

    operations.DatabaseOperations.sql_flush = patched_sql_flush


@pytest.fixture(autouse=True)
def _own_rate_limits(monkeypatch):
    """The cache outlives a test, so every test counts for itself."""
    monkeypatch.setattr('ok_tools.rate_limit.PREFIX', f'rate-limit-{uuid.uuid4()}')


@pytest.fixture(scope="function")
def browser(transactional_db, admin_user):
    """Get a ``zope.testbrowser`` Browser instance.

    Usage:
    >>> browser.open(URL)
    >>> browser.login(USERNAME, PASSWORD)
    """
    from ok_tools.wsgi import application

    return Browser(wsgi_app=application)


class Browser(zope.testbrowser.browser.Browser):
    """Browser customized for cookie log-in to admin UI."""

    def _setResponse(self, response):
        """Move controls that belong to a form via ``form="id"`` into it.

        The Unfold admin renders e.g. the save buttons and the changelist
        checkboxes outside their <form> and links them with the HTML5
        ``form`` attribute. Browsers submit them with the form; WebTest
        (and so zope.testbrowser) only sees controls inside the element.
        The classic admin has no such controls, then nothing changes.
        """
        if (b' form="' in (response.body or b'')
                and 'html' in (response.content_type or '')):
            from bs4 import BeautifulSoup
            soup = BeautifulSoup(response.body, 'html.parser')
            moved = False
            for element in soup.select('[form]'):
                if element.name not in ('input', 'select', 'textarea', 'button'):
                    continue
                target = soup.find('form', id=element['form'])
                if target is not None and target not in element.parents:
                    del element['form']
                    target.append(element.extract())
                    moved = True
            if moved:
                response.body = str(soup).encode(response.charset or 'utf-8')
        super()._setResponse(response)

    def login_admin(self):
        """Log-in the admin user."""
        self.open(f'{DOMAIN}{reverse_lazy("admin:login")}')
        self._login('admin@example.com', password='password')

    def login(self, email=EMAIL, password=PWD):
        """Log-in a user."""
        self.open(f'{DOMAIN}{reverse_lazy("login")}')
        self._login(email, password)

    def _login(self, email, password):
        """Log-in a user at the login-page."""
        assert '/login' in self.url, \
            f'Not on login page, URL is {self.url}'
        self.getControl('Email address').value = email
        self.getControl('Password').value = password
        try:
            self.getControl('Log in').click()
        except LookupError:
            # Other login markup (e.g. the Unfold admin: the button text
            # includes an icon name): submit the form holding the password.
            self.login_form().submit()

    def login_form(self):
        """Return the form on the page that contains the password field."""
        index = 0
        while True:
            try:
                form = self.getForm(index=index)
            except (LookupError, IndexError):
                raise LookupError('No form with a password field on this page')
            try:
                form.getControl(name='password')
                return form
            except LookupError:
                index += 1


@pytest.fixture(scope='function')
def mail_outbox():
    """Return the mail outbox."""
    return mail.outbox


@pytest.fixture(scope='function')
def user_dict() -> dict:
    """Return a user as dict."""
    return {
        "email": EMAIL,
        "first_name": "john",
        "last_name": "doe",
        "gender": "m",
        "phone_number": None,
        "mobile_number": None,
        "birthday": "05.09.1989",
        "street": "secondary street",
        "house_number": "1",
        "zipcode": "12345",
        "city": "example-city"
    }


@pytest.fixture(scope='function')
def user(user_dict):
    """Return a registered user with profile and password."""
    return create_user(user_dict)


@pytest.fixture(scope='function')
def license_dict() -> dict:
    """Return a dictionary containing all the data of an LicenseTemplate."""
    return {
        "title": "Test Title",
        "subtitle": None,
        "description": "This is a Test.",
        "duration": timedelta(hours=1, minutes=1, seconds=1),
        "further_persons": None,
        "category": default_category(),
        "suggested_date": None,
        "repetitions_allowed": True,
        "media_authority_exchange_allowed": True,
        "youth_protection_necessary": False,
        "store_in_ok_media_library": True,
    }


@pytest.fixture(scope='function')
def license(user, license_dict):
    """Return a license."""
    profile = user.profile
    profile.verified = True
    profile.save()

    return create_license(
        profile,
        license_dict,
    )


@pytest.fixture(scope='function')
def contribution_dict() -> dict:
    """Return a dictionary with  all additional data for a contribution."""
    return {
        'broadcast_date': datetime(year=2022,
                                   month=8,
                                   day=25,
                                   hour=12,
                                   tzinfo=TZ,
                                   ),
        'live': False,
    }


@pytest.fixture(scope='function')
def contribution(license, contribution_dict):
    """Return a stored contribution."""
    return create_contribution(
        license,
        contribution_dict,
    )


@pytest.fixture(scope='function')
def disaimport() -> DisaImport:
    """Create a DISA import."""
    return create_disaimport()


@pytest.fixture(scope='function')
def project_dict() -> dict:
    """Create a dict with all necessary properties to create a project."""
    return {
        'title': 'title',
        'topic': 'topic',
        'date': date(year=2022, month=9, day=20),
        'duration': timedelta(hours=1, minutes=30),
        'external_venue': False,
        'jugendmedienschutz': False,
        'target_group': default_target_group(),
        'project_category': default_project_category(),
        'project_leader': ProjectLeader.objects.create(name='leader'),
    }


@pytest.fixture(scope='function')
def project(project_dict) -> Project:
    """Create a project."""
    return create_project(project_dict)


@pytest.fixture(scope='function')
def mocked_request() -> HttpRequest:
    """Return a mocked HttpRequest object."""
    request = HttpRequest()
    # The request object needs an additional middleware.
    # https://code.djangoproject.com/ticket/17971
    setattr(request, 'session', 'session')
    setattr(request, '_messages', FallbackStorage(request))
    return request
