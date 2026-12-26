"""Look of the user pages: DASHBOARD_THEME, own files instead of CDNs."""

import re

import pytest
from django.contrib.auth.models import AnonymousUser
from django.contrib.staticfiles import finders
from django.template.loader import render_to_string
from django.test import RequestFactory
from django.urls import reverse

from ok_tools.brand import USER_LOOKS
from ok_tools.brand import dashboard_theme_file
from ok_tools.brand import user_look


CDN = re.compile(r'(?:src|href)="https?://[^"]*(?:jsdelivr|cdnjs|googleapis|gstatic|unpkg)')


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


def test__static__css_references_exist():
    """The production storage refuses a style sheet that names a missing file."""
    for path in ('css/user.css', 'css/fonts.css', 'css/looks/okmq.css',
                 'vendor/bootstrap/bootstrap.min.css',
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
