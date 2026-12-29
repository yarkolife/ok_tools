"""deployment/scripts/release.py: release checks and signed tags."""

from pathlib import Path
import importlib.util
import os
import pytest
import shutil
import subprocess


SCRIPT = Path(__file__).resolve().parents[2] / 'deployment' / 'scripts' / 'release.py'

pytestmark = pytest.mark.skipif(not shutil.which('git'), reason='needs git')

ENV = {**os.environ, 'GIT_AUTHOR_NAME': 'Max Mustermann', 'GIT_AUTHOR_EMAIL': 'max@example.com',
       'GIT_COMMITTER_NAME': 'Max Mustermann', 'GIT_COMMITTER_EMAIL': 'max@example.com'}


def _release(root):
    spec = importlib.util.spec_from_file_location('release_under_test', SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.ROOT = root
    module.ALLOWED_SIGNERS = root / 'deployment' / 'release-keys' / 'allowed_signers'
    return module


def _git(root, *args):
    return subprocess.run(['git', *args], cwd=root, check=True, capture_output=True,
                          text=True, env=ENV).stdout.strip()


def _write_version(root, version, database, interruption='Web-Oberfläche ~1 Min', older=''):
    (root / 'ok_tools').mkdir(exist_ok=True)
    (root / 'ok_tools' / 'version.py').write_text(f"VERSION = '{version}'\n", encoding='utf-8')
    (root / 'README.rst').write_text(f'**Current Version**: {version}\n', encoding='utf-8')
    lines = [f'2026-12-10 (Version {version})', '=' * 26, '']
    if interruption is not None:
        lines.append(f'Unterbrechung: {interruption}')
    if database is not None:
        lines.append(f'Datenbank: {database}')
    lines += ['', '* **rental: something new**', '']
    (root / 'CHANGES.md').write_text('\n'.join(lines) + older, encoding='utf-8')


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / 'repo'
    (root / 'rental' / 'migrations').mkdir(parents=True)
    (root / 'rental' / 'migrations' / '0001_initial.py').write_text('# initial\n')
    _write_version(root, '1.0.0', 'Migration')
    _git(root, 'init', '-q', '-b', 'version_4')
    _git(root, 'add', '.')
    _git(root, 'commit', '-q', '-m', 'first')
    _git(root, 'tag', 'v1.0.0')
    return root


def _older(root):
    return '\n' + (root / 'CHANGES.md').read_text(encoding='utf-8')


def test__release__parse_changes_reads_operator_lines():
    release = _release(Path('.'))
    sections = release.parse_changes(
        '2026-12-10 (Version 4.90.0)\r\n==========================\r\n\r\n'
        'Unterbrechung: keine\r\nDatenbank: keine Änderung\r\n\r\n* Fixed: x.\r\n\r\n'
        '2026-12-02 (Version 4.89.0)\n==========================\n\n* old\n')
    assert [s.version for s in sections] == ['4.90.0', '4.89.0']
    assert sections[0].interruption == 'keine'
    assert sections[0].database == 'keine Änderung'
    assert sections[1].database is None


def test__release__no_migration_no_change_is_ready(repo):
    _write_version(repo, '1.0.1', 'keine Änderung', older=_older(repo))
    _git(repo, 'commit', '-q', '-am', 'fix')
    section = _release(repo).check()
    assert section.version == '1.0.1'


def test__release__migration_must_be_announced(repo):
    release = _release(repo)
    (repo / 'rental' / 'migrations' / '0002_room.py').write_text('# new\n')
    _write_version(repo, '1.1.0', 'keine Änderung', older=_older(repo))
    _git(repo, 'add', '.')
    _git(repo, 'commit', '-q', '-m', 'feat')
    with pytest.raises(release.ReleaseError, match='rental/migrations/0002_room.py'):
        release.check()

    _write_version(repo, '1.1.0', 'Migration', older=_older(repo))
    assert release.check().database == 'Migration'


def test__release__migration_line_without_migration_is_refused(repo):
    release = _release(repo)
    _write_version(repo, '1.0.1', 'Migration', older=_older(repo))
    _git(repo, 'commit', '-q', '-am', 'fix')
    with pytest.raises(release.ReleaseError, match='no migration was added'):
        release.check()


def test__release__missing_lines_and_versions_that_disagree(repo):
    release = _release(repo)
    _write_version(repo, '1.0.1', None, interruption=None, older=_older(repo))
    (repo / 'README.rst').write_text('**Current Version**: 1.0.0\n')
    with pytest.raises(release.ReleaseError) as exc:
        release.check()
    message = str(exc.value)
    assert 'Unterbrechung' in message and 'Datenbank' in message
    assert 'README.rst says 1.0.0' in message


def test__release__existing_tag_needs_new_version(repo):
    release = _release(repo)
    _write_version(repo, '1.0.0', 'keine Änderung')
    with pytest.raises(release.ReleaseError, match='tag v1.0.0 exists'):
        release.check(since='v1.0.0')


def test__release__first_release_needs_since(tmp_path):
    root = tmp_path / 'repo'
    root.mkdir()
    _write_version(root, '4.88.0', 'Migration')
    (root / 'app' / 'migrations').mkdir(parents=True)
    _git(root, 'init', '-q', '-b', 'version_4')
    _git(root, 'add', '.')
    _git(root, 'commit', '-q', '-m', 'base')
    base = _git(root, 'rev-parse', 'HEAD')
    (root / 'app' / 'migrations' / '0001_initial.py').write_text('# x\n')
    _git(root, 'add', '.')
    _git(root, 'commit', '-q', '-m', 'feat')
    release = _release(root)
    with pytest.raises(release.ReleaseError, match='--since'):
        release.check()
    assert release.check(since=base).version == '4.88.0'


def test__release__notes_list_skipped_versions(repo):
    _write_version(repo, '1.0.1', 'keine Änderung', interruption='keine', older=_older(repo))
    release = _release(repo)
    text = release.notes('v1.0.0')
    assert '(Version 1.0.1)' in text and '(Version 1.0.0)' not in text
    assert 'Unterbrechung: keine' in text
    assert '(Version 1.0.0)' in release.notes('0.9.0')


@pytest.mark.skipif(not shutil.which('ssh-keygen'), reason='needs ssh-keygen')
def test__release__only_tags_signed_by_a_release_key_pass(repo, tmp_path):
    release = _release(repo)
    keys = tmp_path / 'keys'
    keys.mkdir()
    for name in ('release', 'stranger'):
        subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-C', name,
                        '-f', str(keys / name)], check=True)
    signers = repo / 'deployment' / 'release-keys'
    signers.mkdir(parents=True)
    public = (keys / 'release.pub').read_text().strip()
    (signers / 'allowed_signers').write_text(f'max@example.com {public}\n')

    def sign(tag, key):
        _git(repo, '-c', 'gpg.format=ssh', '-c', f'user.signingkey={keys / key}',
             'tag', '-s', tag, '-m', tag)

    sign('stable-v1.0.0', 'release')
    release.verify('stable-v1.0.0')

    sign('v1.0.2', 'stranger')
    with pytest.raises(release.ReleaseError, match='not valid'):
        release.verify('v1.0.2')
    with pytest.raises(release.ReleaseError, match='not valid'):
        release.verify('v1.0.0')  # not signed at all


@pytest.mark.skipif(not shutil.which('ssh-keygen'), reason='needs ssh-keygen')
def test__release__signature_of_another_tag_or_version_is_refused(repo, tmp_path):
    """A signed tag under another name would sell an old release as a new one."""
    release = _release(repo)
    key = tmp_path / 'release'
    subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', str(key)], check=True)
    signers = repo / 'deployment' / 'release-keys'
    signers.mkdir(parents=True)
    (signers / 'allowed_signers').write_text(f'max@example.com {key.with_suffix(".pub").read_text()}')

    def sign(tag):
        _git(repo, '-c', 'gpg.format=ssh', '-c', f'user.signingkey={key}', 'tag', '-s', tag, '-m', tag)

    version = _git(repo, 'show', 'HEAD:ok_tools/version.py').split("'")[1]
    _git(repo, 'tag', '-d', f'v{version}') if f'v{version}' in _git(repo, 'tag').split() else None
    sign(f'v{version}')
    sign(f'stable-v{version}')
    release.verify(f'v{version}')
    release.verify(f'stable-v{version}')

    _git(repo, 'update-ref', 'refs/tags/stable-v9.9.9', f'refs/tags/stable-v{version}')
    with pytest.raises(release.ReleaseError, match='another tag'):
        release.verify('stable-v9.9.9')
    sign('v9.9.8')
    with pytest.raises(release.ReleaseError, match='contains version'):
        release.verify('v9.9.8')
