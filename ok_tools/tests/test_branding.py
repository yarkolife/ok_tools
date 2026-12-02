"""The server's logo lives outside git (ok_tools_production/custom/img/).

prepare-branding.sh moves a logo an older version copied into the checkout,
generate-override.sh mounts the folder into web, and the settings put it
before the app's static files.
"""

from django.contrib.staticfiles import finders
from django.test import override_settings
from pathlib import Path
import os
import pytest
import shutil
import subprocess


REPO = Path(__file__).resolve().parents[2]
SCRIPTS = REPO / 'deployment' / 'scripts'

pytestmark = pytest.mark.skipif(
    not shutil.which('bash') or not shutil.which('git'), reason='needs bash and git')


def _git(cwd, *args):
    subprocess.run(['git', *args], cwd=cwd, check=True, capture_output=True,
                   env={**os.environ, 'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@example.com',
                        'GIT_COMMITTER_NAME': 't', 'GIT_COMMITTER_EMAIL': 't@example.com'})


def _checkout(tmp_path):
    """A git checkout with the default logo, and an empty production dir."""
    project = tmp_path / 'ok_tools'
    img = project / 'ok_tools' / 'static' / 'img'
    img.mkdir(parents=True)
    (img / 'logo.png').write_bytes(b'default-logo')
    (img / 'favicon.ico').write_bytes(b'default-icon')
    _git(project, 'init', '-q')
    _git(project, 'add', '.')
    _git(project, 'commit', '-q', '-m', 'init')
    production = tmp_path / 'ok_tools_production'
    production.mkdir()
    return project, img, production


def _prepare(project, production):
    out = subprocess.run(['bash', str(SCRIPTS / 'prepare-branding.sh'), str(project), str(production)],
                         capture_output=True, text=True, check=True)
    return out.stdout


def _clean(project):
    out = subprocess.run(['git', 'status', '--porcelain', '--untracked-files=no'],
                         cwd=project, capture_output=True, text=True, check=True)
    return out.stdout.strip() == ''


def test__branding__logo_in_checkout_moves_out_of_git(tmp_path):
    """oktools-md: its logo was copied over the files in git."""
    project, img, production = _checkout(tmp_path)
    (img / 'logo.png').write_bytes(b'magdeburg-logo')
    (img / 'favicon.ico').write_bytes(b'magdeburg-icon')

    _prepare(project, production)

    custom = production / 'custom' / 'img'
    assert (custom / 'logo.png').read_bytes() == b'magdeburg-logo'
    assert (custom / 'favicon.ico').read_bytes() == b'magdeburg-icon'
    assert (img / 'logo.png').read_bytes() == b'default-logo'
    assert _clean(project)

    # Running again (every update) changes nothing.
    _prepare(project, production)
    assert (custom / 'logo.png').read_bytes() == b'magdeburg-logo'
    assert _clean(project)


def test__branding__custom_logo_wins_over_copy_in_checkout(tmp_path):
    project, img, production = _checkout(tmp_path)
    custom = production / 'custom' / 'img'
    custom.mkdir(parents=True)
    (custom / 'logo.png').write_bytes(b'chosen-logo')
    (img / 'logo.png').write_bytes(b'old-copy')

    _prepare(project, production)

    assert (custom / 'logo.png').read_bytes() == b'chosen-logo'
    assert _clean(project)


def test__branding__logo_only_in_collected_static_is_kept(tmp_path):
    project, img, production = _checkout(tmp_path)
    collected = production / 'data' / 'static' / 'img'
    collected.mkdir(parents=True)
    (collected / 'logo.png').write_bytes(b'hand-placed-logo')
    (collected / 'favicon.ico').write_bytes(b'default-icon')  # same as default

    _prepare(project, production)

    custom = production / 'custom' / 'img'
    assert (custom / 'logo.png').read_bytes() == b'hand-placed-logo'
    assert not (custom / 'favicon.ico').exists()  # the default needs no copy

    # Removed later to go back to the default: it must not come back from
    # the collected files (which still hold it until web collects again).
    (custom / 'logo.png').unlink()
    _prepare(project, production)
    assert not (custom / 'logo.png').exists()


def test__branding__default_server_stays_default(tmp_path):
    project, img, production = _checkout(tmp_path)
    out = _prepare(project, production)
    assert not any((production / 'custom' / 'img').iterdir())
    assert 'default from the repository' in out
    assert _clean(project)


def test__branding__override_mounts_logo_into_web(tmp_path):
    production = tmp_path / 'ok_tools_production'
    (production / 'custom' / 'img').mkdir(parents=True)
    shutil.copy(REPO / 'deployment' / 'docker-compose.production.yml', production / 'docker-compose.yml')
    (production / '.env').write_text('DJANGO_SECRET_KEY=x\n')

    def override():
        subprocess.run(['bash', str(SCRIPTS / 'generate-override.sh')], cwd=production,
                       capture_output=True, text=True, check=True)
        return (production / 'docker-compose.override.yml').read_text()

    assert '/app/branding/img' not in override()  # nothing to mount
    (production / 'custom' / 'img' / 'logo.png').write_bytes(b'logo')
    text = override()
    assert f"{production / 'custom' / 'img'}:/app/branding/img:ro" in text
    assert 'OKTOOLS_BRANDING_FILES' in text
    # A replaced logo changes the override, so compose recreates web.
    (production / 'custom' / 'img' / 'logo.png').write_bytes(b'new logo')
    assert override() != text


def test__branding__server_logo_comes_before_default(tmp_path):
    branding = tmp_path / 'branding'
    (branding / 'img').mkdir(parents=True)
    (branding / 'img' / 'logo.png').write_bytes(b'server-logo')
    finders.get_finder.cache_clear()
    try:
        with override_settings(STATICFILES_DIRS=[str(branding)]):
            finders.get_finder.cache_clear()
            assert Path(finders.find('img/logo.png')) == branding / 'img' / 'logo.png'
            # Everything else still comes from the app.
            assert finders.find('img/favicon.ico').endswith(
                os.path.join('ok_tools', 'static', 'img', 'favicon.ico'))
    finally:
        finders.get_finder.cache_clear()
