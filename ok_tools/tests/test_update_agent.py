"""deployment/update/oktools-update.py: signed releases, checks, rollback.

A real git repository with release tags signed by a throw-away key, and a
fake `docker` on PATH that records calls and answers like a healthy (or a
broken) installation.
"""

from pathlib import Path
import importlib.util
import json
import os
import pytest
import shutil
import subprocess


AGENT = Path(__file__).resolve().parents[2] / 'deployment' / 'update' / 'oktools-update.py'

pytestmark = pytest.mark.skipif(
    not (shutil.which('git') and shutil.which('ssh-keygen') and shutil.which('bash')),
    reason='needs git, ssh-keygen and bash')

GIT_ENV = {'GIT_AUTHOR_NAME': 'Max Mustermann', 'GIT_AUTHOR_EMAIL': 'max@example.com',
           'GIT_COMMITTER_NAME': 'Max Mustermann', 'GIT_COMMITTER_EMAIL': 'max@example.com'}

FAKE_DOCKER = r'''#!/bin/bash
echo "$*" >> "$FAKE_DOCKER_LOG"
case "$*" in
  *"inspect -f {{.State.Status}} {{if"*) echo "running healthy" ;;
  *"inspect -f {{.State.Status}}"*) echo "running" ;;
  *"inspect active"*) echo "{\"celery@a\": ${FAKE_ACTIVE:-[]}}" ;;
  *"inspect ping"*) for i in 1 2 3 4 5; do echo "-> celery@w$i: OK"; echo "    pong"; done ;;
  *"manage.py shell"*) echo "HTTP ${FAKE_WEB_CODE:-200}" ;;
  *"migrate --check"*) exit 0 ;;
  *"pg_dump"*) printf 'PGDMP-fake' ;;
  *"pg_restore"*) cat > /dev/null; echo restored ;;
esac
exit 0
'''


def _git(cwd, *args):
    return subprocess.run(['git', *args], cwd=cwd, check=True, capture_output=True, text=True,
                          env={**os.environ, **GIT_ENV}).stdout.strip()


def _commit_version(project, version, database, migration=None):
    (project / 'ok_tools' / 'version.py').write_text(f"VERSION = '{version}'\n")
    changes = project / 'CHANGES.md'
    old = changes.read_text() if changes.exists() else ''
    changes.write_text(f'2026-12-10 (Version {version})\n{"=" * 26}\n\nUnterbrechung: '
                       f'Web-Oberfläche ~1 Min\nDatenbank: {database}\n\n* **x: {version}**\n\n' + old)
    if migration:
        (project / 'rental' / 'migrations' / migration).write_text('# migration\n')
    _git(project, 'add', '.')
    _git(project, 'commit', '-q', '-m', version)


@pytest.fixture
def setup(tmp_path, monkeypatch):
    keys = tmp_path / 'keys'
    keys.mkdir()
    for name in ('release', 'stranger'):
        subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-C', name,
                        '-f', str(keys / name)], check=True)

    project = tmp_path / 'ok_tools'
    for d in ('ok_tools', 'rental/migrations', 'deployment/scripts', 'deployment/release-keys'):
        (project / d).mkdir(parents=True)
    (project / 'rental' / 'migrations' / '0001_initial.py').write_text('# initial\n')
    (project / 'deployment' / 'scripts' / 'update.sh').write_text(
        '#!/bin/bash\necho "update.sh NO_GIT=$OKTOOLS_UPDATE_NO_GIT at $(git describe --tags)"\n'
        'exit ${FAKE_UPDATE_RC:-0}\n')
    (project / 'deployment' / 'scripts' / 'generate-override.sh').write_text('#!/bin/bash\nexit 0\n')
    (project / 'deployment' / 'release-keys' / 'allowed_signers').write_text(
        'oktools-release ' + (keys / 'release.pub').read_text())
    _git(project, 'init', '-q', '-b', 'version_4')
    _commit_version(project, '1.0.0', 'Migration')

    def sign(tag, key='release', ref='HEAD'):
        _git(project, '-c', 'gpg.format=ssh', '-c', f'user.signingkey={keys / key}',
             'tag', '-s', tag, '-m', tag, ref)

    sign('stable-v1.0.0')
    _git(project, 'checkout', '-q', '--detach', 'stable-v1.0.0')

    production = tmp_path / 'ok_tools_production'
    production.mkdir()
    bindir = tmp_path / 'bin'
    bindir.mkdir()
    (bindir / 'docker').write_text(FAKE_DOCKER)
    (bindir / 'docker').chmod(0o755)
    (bindir / 'crontab').write_text('#!/bin/bash\n[ "$1" = "-l" ] && exit 1; cat > /dev/null\n')
    (bindir / 'crontab').chmod(0o755)
    docker_log = tmp_path / 'docker.log'
    docker_log.write_text('')
    monkeypatch.setenv('PATH', f'{bindir}{os.pathsep}{os.environ["PATH"]}')
    monkeypatch.setenv('FAKE_DOCKER_LOG', str(docker_log))
    for key, value in GIT_ENV.items():
        monkeypatch.setenv(key, value)

    spec = importlib.util.spec_from_file_location('update_agent_under_test', AGENT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, 'HEALTH_WAIT', 0)
    monkeypatch.setattr(module, 'BUSY_WAIT', 0)
    monkeypatch.setattr(module.time, 'sleep', lambda s: None)
    home = module.install(project, production, 'stable')
    agent = module.Agent(home)

    class S:
        pass
    s = S()
    s.module, s.agent, s.project, s.production, s.sign = module, agent, project, production, sign
    s.calls = lambda: docker_log.read_text()
    s.commit_version = lambda *a, **k: _commit_version(project, *a, **k)
    return s


def _new_release(s, version='1.1.0', database='Migration', migration='0002_room.py', key='release'):
    _git(s.project, 'checkout', '-q', 'version_4')
    s.commit_version(version, database, migration)
    s.sign(f'stable-v{version}', key)
    _git(s.project, 'checkout', '-q', '--detach', 'stable-v1.0.0')


def test__update_agent__install_writes_config_and_trusted_keys(setup):
    home = setup.production / 'update'
    assert json.loads((home / 'config.json').read_text())['channel'] == 'stable'
    assert (home / 'bin' / 'oktools-update.py').is_file()
    assert 'oktools-release' in (home / 'allowed_signers').read_text()
    assert setup.agent.installed()['version'] == '1.0.0'


def test__update_agent__check_lists_signed_newer_releases_with_notes(setup):
    _new_release(setup)
    _new_release(setup, '1.2.0', 'keine Änderung', None, key='stranger')
    state = setup.module.check(setup.agent)
    assert [(a['tag'], a['signed']) for a in state['available']] == [
        ('stable-v1.2.0', False), ('stable-v1.1.0', True)]
    assert [n['version'] for n in state['notes']] == ['1.1.0']
    assert state['notes'][0]['database'] == 'Migration'
    assert state['notes'][0]['interruption'] == 'Web-Oberfläche ~1 Min'


def test__update_agent__apply_installs_a_signed_release(setup):
    _new_release(setup)
    result = setup.module.apply(setup.agent, 'stable-v1.1.0')
    assert result['result'] == 'ok', result['message']
    assert setup.agent.installed()['version'] == '1.1.0'
    calls = setup.calls()
    assert 'pg_dump' in calls  # backup before the change
    assert 'tag oktools-app:latest oktools-app:pre-stable-v1.1.0' in calls
    assert 'pg_restore' not in calls
    assert 'update.sh NO_GIT=1 at stable-v1.1.0' in Path(result['log']).read_text()
    status = setup.agent.status()
    assert status['installed']['version'] == '1.1.0'
    assert status['previous']['version'] == '1.0.0'


def test__update_agent__empty_key_file_in_release_keeps_trusted_keys(setup):
    _git(setup.project, 'checkout', '-q', 'version_4')
    (setup.project / 'deployment' / 'release-keys' / 'allowed_signers').write_text('')
    setup.commit_version('1.1.0', 'keine Änderung')
    setup.sign('stable-v1.1.0')
    _git(setup.project, 'checkout', '-q', '--detach', 'stable-v1.0.0')
    trusted = (setup.agent.signers).read_text()
    assert setup.module.apply(setup.agent, 'stable-v1.1.0')['result'] == 'ok'
    assert setup.agent.signers.read_text() == trusted


@pytest.mark.parametrize('case', ['stranger', 'unsigned', 'older', 'dirty', 'renamed', 'wrong version'])
def test__update_agent__refuses_without_touching_anything(setup, case):
    if case == 'stranger':
        _new_release(setup, key='stranger')
        tag = 'stable-v1.1.0'
    elif case == 'unsigned':
        _git(setup.project, 'checkout', '-q', 'version_4')
        setup.commit_version('1.1.0', 'Migration', '0002_room.py')
        _git(setup.project, 'tag', 'stable-v1.1.0')
        _git(setup.project, 'checkout', '-q', '--detach', 'stable-v1.0.0')
        tag = 'stable-v1.1.0'
    elif case == 'older':
        tag = 'stable-v1.0.0'
    elif case == 'renamed':  # an old signed release under a higher number
        _git(setup.project, 'update-ref', 'refs/tags/stable-v1.1.0', 'refs/tags/stable-v1.0.0')
        tag = 'stable-v1.1.0'
    elif case == 'wrong version':
        setup.sign('stable-v1.1.0')
        tag = 'stable-v1.1.0'
    else:
        _new_release(setup)
        (setup.project / 'CHANGES.md').write_text('changed on the server\n')
        tag = 'stable-v1.1.0'
    result = setup.module.apply(setup.agent, tag)
    assert result['result'] == 'refused'
    assert setup.agent.installed()['version'] == '1.0.0'
    assert 'pg_dump' not in setup.calls()


def test__update_agent__waits_out_running_task_then_refuses(setup, monkeypatch):
    _new_release(setup)
    monkeypatch.setenv('FAKE_ACTIVE', '[{"name": "media_files.tasks.render_video_task"}]')
    result = setup.module.apply(setup.agent, 'stable-v1.1.0')
    assert result['result'] == 'refused'
    assert 'render_video_task' in result['message']
    assert setup.agent.installed()['version'] == '1.0.0'


def test__update_agent__failed_check_rolls_back_with_database(setup, monkeypatch):
    _new_release(setup)  # adds a migration
    monkeypatch.setenv('FAKE_WEB_CODE', '500')
    result = setup.module.apply(setup.agent, 'stable-v1.1.0')
    assert result['result'] == 'rolled_back'
    assert '/admin/login/ antwortet 500' in result['message']
    assert 'Datenbank aus der Sicherung' in result['message']
    assert setup.agent.installed()['version'] == '1.0.0'
    calls = setup.calls()
    assert 'pg_restore' in calls and 'DROP SCHEMA public CASCADE' in calls
    assert 'tag oktools-app:pre-stable-v1.1.0 oktools-app:latest' in calls
    assert setup.agent.status()['failed'] == ['stable-v1.1.0']

    # Not offered again unless forced.
    monkeypatch.setenv('FAKE_WEB_CODE', '200')
    assert setup.module.apply(setup.agent, 'stable-v1.1.0')['result'] == 'refused'
    assert setup.module.apply(setup.agent, 'stable-v1.1.0', force=True)['result'] == 'ok'


def test__update_agent__rollback_without_migration_keeps_database(setup, monkeypatch):
    _new_release(setup, database='keine Änderung', migration=None)
    monkeypatch.setenv('FAKE_UPDATE_RC', '1')
    result = setup.module.apply(setup.agent, 'stable-v1.1.0')
    assert result['result'] == 'rolled_back'
    assert 'update.sh meldet einen Fehler' in result['message']
    assert 'pg_restore' not in setup.calls()
    assert setup.agent.installed()['version'] == '1.0.0'


def test__update_agent__manual_rollback_needs_restore_for_migrations(setup):
    _new_release(setup)
    assert setup.module.apply(setup.agent, 'stable-v1.1.0')['result'] == 'ok'
    result = setup.module.rollback(setup.agent, 'stable-v1.0.0')
    assert result['result'] == 'refused'
    assert 'Daten seitdem gehen verloren' in result['message']
    result = setup.module.rollback(setup.agent, 'stable-v1.0.0', restore_db=True)
    assert result['result'] == 'ok', result['message']
    assert setup.agent.installed()['version'] == '1.0.0'
    assert 'pg_restore' in setup.calls()


def test__update_agent__scheduled_installation_starts_when_due(setup, monkeypatch):
    started = []
    monkeypatch.setattr(setup.module, 'apply',
                        lambda agent, tag, request_id=None: started.append((tag, request_id)))
    setup.module.schedule(setup.agent, 'stable-v1.1.0', '2999-01-01T03:30', request_id=7)
    setup.module.sync(setup.agent)
    assert started == []
    setup.module.schedule(setup.agent, 'stable-v1.1.0', '2020-01-01T03:30', request_id=7)
    setup.module.sync(setup.agent)
    assert started == [('stable-v1.1.0', 7)]


class _FakeOkTools:
    """OK-Tools' /internal/update/host-sync/: hands out requests, keeps what it got."""

    def __init__(self, requests):
        import http.server
        import threading

        self.requests, self.received = list(requests), []
        fake = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                fake.received.append({'token': self.headers.get('X-Internal-Token'),
                                      'host': self.headers.get('Host'), **body})
                answer = json.dumps({'request': fake.requests.pop(0) if fake.requests else None})
                self.send_response(200)
                self.send_header('Content-Type', 'application/json')
                self.end_headers()
                self.wfile.write(answer.encode())

            def log_message(self, *args):
                pass

        self.server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f'http://127.0.0.1:{self.server.server_port}/internal/update/host-sync/'

    def results(self):
        return [r for post in self.received for r in post.get('results', [])]


def test__update_agent__sync_carries_out_the_admins_requests(setup, monkeypatch):
    (setup.production / '.env').write_text(
        'ALLOWED_HOSTS=tools.example.com,localhost\nUPDATE_AGENT_TOKEN=secret-token\n')
    _new_release(setup, database='keine Änderung', migration=None)
    fake = _FakeOkTools([{'id': 11, 'action': 'check'}])
    monkeypatch.setenv('OKTOOLS_UPDATE_SYNC_URL', fake.url)
    try:
        setup.module.sync(setup.agent)
        assert fake.received[0]['token'] == 'secret-token'
        assert fake.received[0]['host'] == 'tools.example.com'
        assert {'request_id': 11, 'result': 'ok', 'message': 'neu: 1.1.0'} in fake.results()
        assert fake.received[0]['status']['installed']['version'] == '1.0.0'  # from the start
        status = fake.received[-1]['status']
        assert status['available'][0]['tag'] == 'stable-v1.1.0'

        fake.requests.append({'id': 12, 'action': 'apply', 'tag': 'stable-v1.1.0'})
        setup.module.sync(setup.agent)
        results = [r for r in fake.results() if r['request_id'] == 12]
        assert [r['result'] for r in results] == ['running', 'ok']
        assert setup.agent.installed()['version'] == '1.1.0'
        assert setup.agent.status().get('outbox') == []
    finally:
        fake.server.shutdown()


def test__update_agent__results_wait_while_ok_tools_is_down(setup, monkeypatch):
    (setup.production / '.env').write_text('UPDATE_AGENT_TOKEN=secret-token\n')
    monkeypatch.setenv('OKTOOLS_UPDATE_SYNC_URL', 'http://127.0.0.1:9/internal/update/host-sync/')
    setup.module.report_result(setup.agent, 5, 'ok', 'Version 1.1.0 installiert')
    setup.module.sync(setup.agent)
    assert setup.agent.status()['outbox'][0]['request_id'] == 5  # kept for the next minute

    fake = _FakeOkTools([])
    monkeypatch.setenv('OKTOOLS_UPDATE_SYNC_URL', fake.url)
    try:
        setup.module.sync(setup.agent)
        assert fake.results() == [{'request_id': 5, 'result': 'ok',
                                   'message': 'Version 1.1.0 installiert'}]
        assert setup.agent.status()['outbox'] == []
    finally:
        fake.server.shutdown()


def test__update_agent__falls_back_to_cron_without_root(setup):
    assert json.loads((setup.production / 'update' / 'config.json').read_text())['timer'] == 'cron'
    units = setup.module.UNITS
    assert 'User={user}' in units['oktools-update-sync.service']
    assert 'TimeoutStartSec=infinity' in units['oktools-update-sync.service']
    assert 'Persistent=true' in units['oktools-update-check.timer']


def test__update_agent__an_update_without_root_keeps_systemd_timers(setup, monkeypatch):
    monkeypatch.setattr(setup.module.os, 'geteuid', lambda: 1000)  # update.sh as the deploy user
    monkeypatch.setattr(setup.module, '_systemd_active', lambda: True)
    monkeypatch.setattr(setup.module, '_install_cron', lambda target: pytest.fail('cron'))
    home = setup.module.install(setup.project, setup.production, 'stable')
    assert json.loads((home / 'config.json').read_text())['timer'] == 'systemd'
    assert setup.module.Agent(home).status()['timer'] == 'systemd'


def test__update_agent__no_timer_at_all_is_said(setup, monkeypatch):
    monkeypatch.setattr(setup.module, '_install_cron', lambda target: False)
    home = setup.module.install(setup.project, setup.production, 'stable')
    assert json.loads((home / 'config.json').read_text())['timer'] == 'none'
