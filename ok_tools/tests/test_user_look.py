"""Look of the user pages: DASHBOARD_THEME, own files instead of CDNs."""

from pathlib import Path
import re

import pytest
from django.conf import settings as django_settings
from django.contrib.auth.models import AnonymousUser
from django.contrib.staticfiles import finders
from django.template.loader import render_to_string
from django.test import RequestFactory
from django.urls import reverse

from ok_tools.brand import USER_LOOKS
from ok_tools.brand import dashboard_theme_file
from ok_tools.brand import user_look
from ok_tools.testing import create_user
from ok_tools.views import get_notifications


CDN = re.compile(r'(?:src|href)="https?://[^"]*(?:jsdelivr|cdnjs|googleapis|gstatic|unpkg|jquery)')


def test__brand__user_look__only_known_looks():
    """Plain themes and unknown names are no look."""
    assert user_look('okmq') == user_look(' OKMQ ') == 'okmq'
    for name in ('default', 'dark', 'vibrant', 'other', '', None):
        assert user_look(name) == ''


def test__brand__dashboard_theme_file__exists():
    """Every theme and every look has its style sheets."""
    for name in ('default', 'dark', 'vibrant', *USER_LOOKS):
        assert finders.find(dashboard_theme_file(name)), name
    for name in USER_LOOKS:
        assert finders.find(f'css/looks/{name}.css'), name


@pytest.mark.django_db
def test__base__default_installation_has_no_look(client, settings):
    """Without the setting nothing of the look is loaded."""
    settings.DASHBOARD_THEME = 'default'
    page = client.get(reverse('login')).content.decode()
    assert 'css/themes/theme-default.css' in page
    assert 'css/user.css' in page
    assert 'data-look' not in page
    assert 'css/looks/' not in page


@pytest.mark.django_db
def test__base__okmq_look(client, settings):
    """The look comes last, on top of the default theme."""
    settings.DASHBOARD_THEME = 'okmq'
    page = client.get(reverse('login')).content.decode()
    assert 'data-look="okmq"' in page
    assert (page.index('css/themes/theme-default.css')
            < page.index('css/themes/theme-dark.css')
            < page.index('css/user.css')
            < page.index('css/looks/okmq.css'))


@pytest.mark.django_db
@pytest.mark.parametrize('name', [
    'home', 'login', 'registration:register', 'password_reset',
    'privacy_policy', 'rental:access_denied',
])
def test__base__nothing_from_a_cdn(client, name):
    """Pages for guests load styles, scripts and fonts from this server only."""
    page = client.get(reverse(name)).content.decode()
    assert not CDN.search(page)


def test__templates__nothing_from_another_server():
    """No template, staff pages included, loads a style sheet or script from elsewhere."""
    foreign = re.compile(r'<(?:script|link)\b[^>]*(?:src|href)="(?:https?:)?//', re.I)
    root = Path(django_settings.BASE_DIR)
    found = [str(path.relative_to(root)) for path in root.glob('*/templates/**/*.html')
             if foreign.search(path.read_text(encoding='utf-8'))]
    assert not found


def test__templates__vendor_files_exist():
    """Every file below static/vendor that a template names is there."""
    root = Path(django_settings.BASE_DIR)
    names = {name for path in root.glob('*/templates/**/*.html')
             for name in re.findall(r"'(vendor/[^']+)'", path.read_text(encoding='utf-8'))}
    assert names
    assert not [name for name in names if not finders.find(name)]


@pytest.mark.django_db
def test__dashboard__greeting_uses_the_name_of_the_profile(user_dict):
    """The account itself has no name; the greeting said "None"."""
    user = create_user(user_dict, verified=True)
    request = RequestFactory().get('/')
    request.user = user
    message = get_notifications(request)[-1]['message']
    assert user.profile.first_name in message
    user.profile.delete()
    request.user = type(user).objects.get(pk=user.pk)
    message = get_notifications(request)[-1]['message']
    assert user.email in message and 'None' not in message


def test__static__css_references_exist():
    """The production storage refuses a style sheet that names a missing file."""
    for path in ('css/user.css', 'css/fonts.css', 'css/looks/okmq.css',
                 'vendor/bootstrap/bootstrap.min.css',
                 'vendor/fontawesome/css/all.min.css',
                 'vendor/bootstrap-icons/bootstrap-icons.min.css'):
        text = open(finders.find(path), encoding='utf-8').read()
        assert 'sourceMappingURL' not in text
        for url in re.findall(r'url\(["\']?([^"\')?#]+)', text):
            if url.startswith('data:'):
                continue
            parts = path.split('/')[:-1]
            for piece in url.split('/'):
                if piece == '..':
                    parts.pop()
                elif piece != '.':
                    parts.append(piece)
            assert finders.find('/'.join(parts)), (path, url)


def test__beitraege__okmq_look(settings):
    """The posts app has its own base page and follows the same setting."""
    request = RequestFactory().get('/')
    request.user = AnonymousUser()
    request.resolver_match = None
    settings.DASHBOARD_THEME = 'default'
    assert 'Archivo' not in render_to_string('beitraege/_base.html', {}, request)
    settings.DASHBOARD_THEME = 'okmq'
    page = render_to_string('beitraege/_base.html', {}, request)
    assert '--brand: #004155' in page
    assert 'css/fonts.css' in page
