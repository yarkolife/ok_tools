#!/usr/bin/env python3
"""OK-Tools update agent: install signed release tags, check, roll back.

Runs on the host as the user who owns the checkout and may use docker (no
root). Installed by `oktools-update.py install`, which puts a copy of this
file into $PRODUCTION_DIR/update/bin/ (outside git: a checkout changes the
repository, never the running agent) and its timers: systemd units running
as that user (oktools-update-sync.timer every minute, -check.timer hourly)
when root or passwordless sudo is there, the user's crontab otherwise
(`install-systemd --user USER` as root switches to systemd later).

Every minute `sync` posts status.json to OK-Tools (/internal/update/host-sync/,
UPDATE_AGENT_TOKEN from .env) and carries out the request the operator made
on the page System -> Update.

    oktools-update.py status                 installed version, what is available
    oktools-update.py check                  fetch tags, find newer signed releases (hourly)
    oktools-update.py apply TAG              install TAG now (checks, backup, verify, roll back)
    oktools-update.py schedule TAG WHEN      install TAG at WHEN ("2026-12-10 03:30", local time)
    oktools-update.py cancel                 drop a scheduled installation
    oktools-update.py rollback TAG [--restore-db]
                                             go back to an older release
    oktools-update.py sync                   every minute: report, run the admin's request,
                                             run a due scheduled installation
    oktools-update.py install --project-dir P --production-dir D
    oktools-update.py install-systemd --user USER   (root) systemd timers instead of cron

Channel "stable" (all servers): tags stable-vX.Y.Z, installed only when the
operator asks (now or at a planned time). Every tag must be signed by a key
in $PRODUCTION_DIR/update/allowed_signers, a copy taken from the repository
at install time and refreshed only after a verified release was installed.

apply TAG:
  1. refuse unless: the tag is signed, newer than what runs, not failed
     before; the checkout is clean; enough disk space; no Celery task running
  2. backup: pg_dump of the database, the running image tagged pre-<tag>
  3. git checkout TAG, then deployment/scripts/update.sh (no git pull):
     build, migrate, collectstatic, restart, wait for web
  4. checks: /admin/login/ answers 200, no unapplied migration, every Celery
     worker answers ping, all containers running and healthy
  5. a failed check rolls back: previous commit and image, and the database
     from the dump when the release added migrations; the tag is remembered
     as failed and not offered again

Standard library only.
"""

from pathlib import Path
import argparse
import datetime as dt
import fcntl
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request


CHANNEL_PATTERNS = {'stable': r'stable-v(\d+\.\d+\.\d+)', 'test': r'v(\d+\.\d+\.\d+)'}
MIGRATION_FILE = re.compile(r'^(?:[^/]+/)+migrations/\d{4}_[^/]+\.py$')
VERSION_PY = re.compile(r"^VERSION\s*=\s*['\"](\d+\.\d+\.\d+)['\"]", re.M)
HEADING = re.compile(r'^(\d{4}-\d{2}-\d{2}) \(Version (\d+\.\d+\.\d+)\)\s*$')
CRON_MARK = '# oktools-update'
KEEP_BACKUPS = 3
HEALTH_WAIT = 600          # seconds for containers to become healthy after a restart
BUSY_WAIT = 1800           # seconds to wait for running Celery tasks before giving up
UPDATE_TIMEOUT = 3 * 3600  # update.sh may wait up to an hour for Celery
APP_CONTAINERS = ('oktools_web', 'oktools_celery_beat', 'oktools_celery_worker',
                  'oktools_celery_download_worker', 'oktools_celery_copy_worker',
                  'oktools_celery_render_worker', 'oktools_celery_anchor_render_worker')
WORKER_CONTAINERS = tuple(c for c in APP_CONTAINERS if c.startswith('oktools_celery_')
                          and c != 'oktools_celery_beat')


class Refused(Exception):
    """Nothing was changed: the installation did not start (message says why)."""


class Failed(Exception):
    """The installation started and a step failed (rolled back if possible)."""


# ----------------------------------------------------------------- basics

def now() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec='seconds')


def version_tuple(v: str) -> tuple:
    return tuple(int(p) for p in v.split('.'))


def run(cmd, cwd=None, env=None, timeout=600, stdin=None, log=None):
    """Run a command; returns (returncode, output). Output also goes to `log`."""
    try:
        proc = subprocess.run(cmd, cwd=cwd, env=env, timeout=timeout, stdin=stdin,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                              errors='replace')
        rc, out = proc.returncode, proc.stdout
    except subprocess.TimeoutExpired as exc:
        rc, out = 124, (exc.stdout or '') if isinstance(exc.stdout, str) else ''
        out += f'\n(timed out after {timeout}s)'
    except OSError as exc:
        rc, out = 127, str(exc)
    if log is not None:
        log.write(f'$ {" ".join(str(c) for c in cmd)}\n{out}\n[exit {rc}]\n')
        log.flush()
    return rc, out


class Agent:
    """Paths and state of one installation."""

    def __init__(self, home: Path):
        self.home = home
        cfg = json.loads((home / 'config.json').read_text(encoding='utf-8'))
        self.project = Path(cfg['project_dir'])
        self.production = Path(cfg['production_dir'])
        self.channel = cfg.get('channel', 'stable')
        self.image = cfg.get('image', 'oktools-app')
        self.db = cfg.get('db_container', 'oktools_db')
        self.min_free_gb = float(cfg.get('min_free_gb', 5))
        self.signers = Path(os.environ.get('OKTOOLS_ALLOWED_SIGNERS') or home / 'allowed_signers')
        self.status_file = home / 'status.json'
        self.logs = home / 'logs'
        self.logs.mkdir(parents=True, exist_ok=True)
        self.backups = self.production / 'backups' / 'update'

    # -- state
    def status(self) -> dict:
        try:
            return json.loads(self.status_file.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return {}

    def save(self, **changes) -> dict:
        data = self.status()
        data.update(changes)
        data['updated_at'] = now()
        tmp = self.status_file.with_suffix('.tmp')
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding='utf-8')
        os.replace(tmp, self.status_file)
        return data

    # -- git
    def git(self, *args, log=None, timeout=600):
        return run(['git', '-C', str(self.project), *args], log=log, timeout=timeout)

    def installed(self) -> dict:
        _, commit = self.git('rev-parse', 'HEAD')
        rc, tags = self.git('tag', '--points-at', 'HEAD')
        version = None
        try:
            m = VERSION_PY.search((self.project / 'ok_tools' / 'version.py').read_text(encoding='utf-8'))
            version = m.group(1) if m else None
        except OSError:
            pass
        names = [t for t in tags.split() if re.fullmatch(CHANNEL_PATTERNS['test'], t)
                 or re.fullmatch(CHANNEL_PATTERNS['stable'], t)] if rc == 0 else []
        return {'commit': commit.strip()[:12], 'version': version,
                'tag': sorted(names)[-1] if names else None}

    def channel_tags(self) -> list:
        """(version, tag) of this channel, newest first."""
        _, out = self.git('tag', '--list')
        pattern = re.compile(CHANNEL_PATTERNS[self.channel])
        found = []
        for tag in out.split():
            m = pattern.fullmatch(tag)
            if m:
                found.append((m.group(1), tag))
        return sorted(found, key=lambda vt: version_tuple(vt[0]), reverse=True)

    def verify(self, tag: str) -> None:
        if not self.signers.is_file() or not self.signers.read_text(encoding='utf-8').strip():
            raise Refused('Keine Schlüssel für Versionen hinterlegt (allowed_signers ist leer)')
        rc, out = run(['git', '-C', str(self.project), '-c', 'gpg.format=ssh',
                       '-c', f'gpg.ssh.allowedSignersFile={self.signers}', 'verify-tag', tag])
        if rc != 0:
            raise Refused(f'{tag}: Signatur ungültig oder fehlt ({out.strip()[-200:]})')
        # The signature covers the content of the tag, not the name of the ref:
        # an old signed tag pushed as a newer version would pass verify-tag.
        ref = f'refs/tags/{tag}'
        _, body = self.git('cat-file', 'tag', ref)
        if f'tag {tag}' not in body.split('\n\n', 1)[0].splitlines():
            raise Refused(f'{tag}: die Signatur gehört zu einer anderen Version')
        _, text = self.git('show', f'{ref}:ok_tools/version.py')
        m = VERSION_PY.search(text)
        if not m or m.group(1) != tag.removeprefix('stable-').removeprefix('v'):
            raise Refused(f'{tag} enthält Version {m.group(1) if m else "unbekannt"}')

    def notes(self, tag: str, since_version: str) -> list:
        """CHANGES.md sections of `tag` newer than `since_version`."""
        rc, text = self.git('show', f'{tag}:CHANGES.md')
        if rc != 0:
            return []
        sections, cur = [], None
        lines = text.replace('\r\n', '\n').split('\n')
        for i, line in enumerate(lines):
            m = HEADING.match(line)
            if m and i + 1 < len(lines) and set(lines[i + 1].strip()) == {'='}:
                cur = {'date': m.group(1), 'version': m.group(2), 'text': []}
                sections.append(cur)
            elif cur is not None and not set(line.strip()) == {'='}:
                cur['text'].append(line)
        out = []
        for s in sections:
            if since_version and version_tuple(s['version']) <= version_tuple(since_version):
                break
            body = '\n'.join(s['text']).strip()
            # The two operator lines are shown on their own; the text is the rest.
            text = '\n'.join(l for l in body.splitlines()
                             if not l.startswith(('Unterbrechung:', 'Datenbank:'))).strip()
            out.append({'version': s['version'], 'date': s['date'], 'text': text,
                        'interruption': _line(body, 'Unterbrechung'),
                        'database': _line(body, 'Datenbank')})
        return out

    def adds_migrations(self, old: str, new: str) -> bool:
        rc, out = self.git('diff', '--name-only', '--diff-filter=A', f'{old}..{new}')
        return rc != 0 or any(MIGRATION_FILE.match(n) for n in out.splitlines())

    # -- docker
    def docker(self, *args, log=None, timeout=600, stdin=None):
        return run(['docker', *args], log=log, timeout=timeout, stdin=stdin)

    def compose(self, *args, log=None, timeout=1800):
        return run(['docker', 'compose', *args], cwd=str(self.production), log=log, timeout=timeout)


def _line(body: str, key: str):
    for line in body.splitlines():
        if line.startswith(f'{key}:'):
            return line.split(':', 1)[1].strip()
    return None


# ----------------------------------------------------------------- checks

def celery_busy(agent: Agent, log=None) -> str:
    """Name of a running task, or '' when every worker is idle."""
    rc, out = agent.docker('exec', 'oktools_celery_worker', 'celery', '-A', 'ok_tools',
                           'inspect', 'active', '--timeout', '10', '--json', log=log, timeout=60)
    if rc != 0:
        return ''  # no worker answering: update.sh deals with it, nothing to interrupt
    try:
        data = json.loads(out[out.index('{'):])
    except ValueError:
        return ''
    for tasks in data.values():
        for task in tasks or []:
            return task.get('name') or 'task'
    return ''


def wait_healthy(agent: Agent, log, timeout=HEALTH_WAIT) -> list:
    """Problems of the app containers after waiting up to `timeout` seconds."""
    deadline = time.monotonic() + timeout
    while True:
        problems = []
        for name in APP_CONTAINERS:
            rc, out = agent.docker('inspect', '-f',
                                   '{{.State.Status}} {{if .State.Health}}{{.State.Health.Status}}{{end}}',
                                   name, timeout=30)
            if rc != 0:
                continue  # service not part of this installation
            state = out.split()
            if not state or state[0] != 'running':
                problems.append(f'{name}: {out.strip() or "missing"}')
            elif len(state) > 1 and state[1] != 'healthy':
                problems.append(f'{name}: {state[1]}')
        if not problems or time.monotonic() > deadline:
            if log:
                log.write(f'containers: {problems or "all running and healthy"}\n')
            return problems
        time.sleep(10)


WEB_PROBE = r'''
import urllib.request, sys
from django.conf import settings
host = next((h.lstrip(".") for h in settings.ALLOWED_HOSTS if h != "*"), "localhost")
req = urllib.request.Request("http://127.0.0.1:8000/admin/login/", headers={"Host": host})
if getattr(settings, "SECURE_PROXY_SSL_HEADER", None):
    req.add_header(settings.SECURE_PROXY_SSL_HEADER[0][5:].replace("_", "-"), settings.SECURE_PROXY_SSL_HEADER[1])
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None
try:
    code = urllib.request.build_opener(NoRedirect).open(req, timeout=20).status
except urllib.error.HTTPError as exc:
    code = exc.code
print("HTTP", code)
'''


def post_checks(agent: Agent, log) -> list:
    problems = wait_healthy(agent, log)
    rc, out = agent.docker('exec', 'oktools_web', 'python', 'manage.py', 'shell', '-c', WEB_PROBE,
                           log=log, timeout=120)
    if 'HTTP 200' not in out:
        code = re.search(r'HTTP (\d+)', out)
        problems.append(f'/admin/login/ antwortet {code.group(1) if code else "nicht"}')
    rc, out = agent.docker('exec', 'oktools_web', 'python', 'manage.py', 'migrate', '--check',
                           log=log, timeout=300)
    if rc != 0:
        problems.append('Datenbank-Migrationen nicht vollständig angewendet')
    running = [c for c in WORKER_CONTAINERS
               if agent.docker('inspect', '-f', '{{.State.Status}}', c, timeout=30)[1].strip() == 'running']
    if running:
        rc, out = agent.docker('exec', 'oktools_celery_worker', 'celery', '-A', 'ok_tools', 'inspect',
                               'ping', '--timeout', '10', log=log, timeout=90)
        answered = out.count('pong')
        if answered < len(running):
            problems.append(f'Celery: {answered} von {len(running)} Workern antworten')
    return problems


# ----------------------------------------------------------------- backup

def backup(agent: Agent, tag: str, log) -> Path:
    agent.backups.mkdir(parents=True, exist_ok=True)
    # The dumps hold all member data: only for the user the agent runs as.
    for path in (agent.backups, *agent.backups.glob('pre-*.dump')):
        if path.stat().st_uid == os.geteuid():
            path.chmod(0o700 if path.is_dir() else 0o600)
    stamp = dt.datetime.now().strftime('%Y%m%d-%H%M%S')
    dump = agent.backups / f'pre-{tag}-{stamp}.dump'
    with open(dump, 'wb', opener=lambda p, flags: os.open(p, flags, 0o600)) as fh:
        proc = subprocess.run(
            ['docker', 'exec', agent.db, 'sh', '-c',
             'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc --no-owner --no-acl'],
            stdout=fh, stderr=subprocess.PIPE, timeout=3600)
    if proc.returncode != 0 or dump.stat().st_size == 0:
        dump.unlink(missing_ok=True)
        raise Refused(f'Datenbank-Sicherung fehlgeschlagen: {proc.stderr.decode(errors="replace")[-300:]}')
    log.write(f'database backup: {dump} ({dump.stat().st_size // (1024 * 1024)} MB)\n')
    rc, out = agent.docker('tag', f'{agent.image}:latest', f'{agent.image}:pre-{tag}', log=log)
    if rc != 0:
        raise Refused(f'Abbild konnte nicht gesichert werden: {out.strip()[-200:]}')
    dumps = sorted(agent.backups.glob('pre-*.dump'), key=lambda p: p.stat().st_mtime, reverse=True)
    for old in dumps[KEEP_BACKUPS:]:
        old.unlink(missing_ok=True)
    return dump


def restore_database(agent: Agent, dump: Path, log) -> None:
    with open(dump, 'rb') as fh:
        # An empty schema first: tables a newer migration created are not in
        # the dump, and left behind they would break that migration next time.
        rc, out = agent.docker('exec', '-i', agent.db, 'sh', '-c',
                               'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v ON_ERROR_STOP=1 -q '
                               '-c "DROP SCHEMA public CASCADE; CREATE SCHEMA public;" && '
                               'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" '
                               '--no-owner --no-acl --exit-on-error',
                               log=log, timeout=3600, stdin=fh)
    if rc != 0:
        raise Failed(f'Datenbank konnte nicht zurückgespielt werden: {out.strip()[-300:]}')


# ----------------------------------------------------------------- install

def update_env() -> dict:
    env = dict(os.environ)
    env.update(OKTOOLS_UPDATE_NO_GIT='1', OKTOOLS_UPDATE_NO_PAUSE='0', TERM='dumb')
    return env


def run_update_sh(agent: Agent, log) -> int:
    rc, _ = run(['bash', str(agent.project / 'deployment' / 'scripts' / 'update.sh')],
                cwd=str(agent.project), env=update_env(), timeout=UPDATE_TIMEOUT, log=log,
                stdin=subprocess.DEVNULL)
    return rc


def roll_back(agent: Agent, commit: str, tag: str, dump, log) -> list:
    """Back to `commit` with image pre-<tag>; the database from `dump` if given."""
    log.write(f'--- rollback to {commit} ---\n')
    if dump:
        agent.docker('stop', '-t', '60', *APP_CONTAINERS, log=log, timeout=900)
        restore_database(agent, dump, log)
    rc, out = agent.git('checkout', '--quiet', '--detach', commit, log=log)
    if rc != 0:
        raise Failed(f'Code konnte nicht zurückgesetzt werden: {out.strip()[-200:]}')
    rc, _ = agent.docker('image', 'inspect', f'{agent.image}:pre-{tag}', timeout=30)
    if rc == 0:
        agent.docker('tag', f'{agent.image}:pre-{tag}', f'{agent.image}:latest', log=log)
        run(['bash', str(agent.project / 'deployment' / 'scripts' / 'generate-override.sh')],
            cwd=str(agent.production), log=log)
        agent.compose('up', '-d', '--no-build', '--force-recreate', *_services(), log=log)
    else:
        run_update_sh(agent, log)  # no saved image: build the old version
    return post_checks(agent, log)


def _services():
    return ['web', 'celery_beat', 'celery_worker', 'celery_download_worker', 'celery_copy_worker',
            'celery_render_worker', 'celery_anchor_render_worker']


def preflight(agent: Agent, tag: str, current: dict, force=False, log=None) -> str:
    """Raise Refused unless `tag` may be installed; returns its version."""
    tags = dict((t, v) for v, t in agent.channel_tags())
    if tag not in tags:
        raise Refused(f'{tag} ist keine Version im Kanal {agent.channel}')
    version = tags[tag]
    agent.verify(tag)
    if current.get('version') and version_tuple(version) <= version_tuple(current['version']):
        raise Refused(f'{tag} ist nicht neuer als die installierte Version {current["version"]}')
    if tag in agent.status().get('failed', []) and not force:
        raise Refused(f'{tag} ist schon einmal fehlgeschlagen und wurde zurückgesetzt')
    rc, out = agent.git('status', '--porcelain', '--untracked-files=no')
    if out.strip():
        raise Refused(f'Geänderte Dateien im Programmverzeichnis: {out.strip()[:300]}')
    free = shutil.disk_usage(agent.production).free / 1024 ** 3
    if free < agent.min_free_gb:
        raise Refused(f'Zu wenig Speicherplatz: {free:.1f} GB frei, nötig {agent.min_free_gb:.0f} GB')
    deadline = time.monotonic() + BUSY_WAIT
    while True:
        busy = celery_busy(agent, log)
        if not busy:
            break
        if time.monotonic() > deadline:
            raise Refused(f'Es läuft noch eine Aufgabe ({busy}); später noch einmal versuchen')
        agent.save(last_run={**agent.status().get('last_run', {}),
                             'message': f'Wartet auf laufende Aufgabe: {busy}'})
        time.sleep(30)
    return version


def apply(agent: Agent, tag: str, force=False, request_id=None) -> dict:
    current = agent.installed()
    log_path = agent.logs / f'apply-{tag}-{dt.datetime.now():%Y%m%d-%H%M%S}.log'
    run_info = {'action': 'apply', 'tag': tag, 'from': current, 'started_at': now(),
                'log': str(log_path), 'result': 'running', 'request_id': request_id}
    agent.save(last_run=run_info, scheduled=None)
    with open(log_path, 'w', encoding='utf-8') as log:
        try:
            version = preflight(agent, tag, current, force, log)
            dump = backup(agent, tag, log)
        except Refused as exc:
            log.write(f'refused: {exc}\n')
            return _finish(agent, run_info, 'refused', str(exc))

        migrations = agent.adds_migrations(current['commit'], tag)
        rc, out = agent.git('checkout', '--quiet', '--detach', tag, log=log)
        problems = [f'git checkout: {out.strip()[-200:]}'] if rc != 0 else []
        if not problems:
            if run_update_sh(agent, log) != 0:
                problems.append('update.sh meldet einen Fehler (siehe Protokoll)')
            problems += post_checks(agent, log)
        if not problems:
            refresh_signers(agent, log)
            agent.save(installed={**agent.installed(), 'at': now()}, previous=current,
                       available=[], notes=[])
            return _finish(agent, run_info, 'ok', f'Version {version} installiert')

        log.write(f'checks failed: {problems}\n')
        failed = sorted(set(agent.status().get('failed', []) + [tag]))
        agent.save(failed=failed)
        try:
            after = roll_back(agent, current['commit'], tag, dump if migrations else None, log)
        except Failed as exc:
            return _finish(agent, run_info, 'failed',
                           f'{"; ".join(problems)}. Zurücksetzen fehlgeschlagen: {exc}')
        state = 'zurückgesetzt' if not after else f'zurückgesetzt, aber: {"; ".join(after)}'
        return _finish(agent, run_info, 'rolled_back', f'{"; ".join(problems)} - {state}'
                       + (' (Datenbank aus der Sicherung)' if migrations else ''))


def rollback(agent: Agent, tag: str, restore_db=False, request_id=None) -> dict:
    """Manual: back to the older release `tag`."""
    current = agent.installed()
    log_path = agent.logs / f'rollback-{tag}-{dt.datetime.now():%Y%m%d-%H%M%S}.log'
    run_info = {'action': 'rollback', 'tag': tag, 'from': current, 'started_at': now(),
                'log': str(log_path), 'result': 'running', 'request_id': request_id}
    agent.save(last_run=run_info)
    with open(log_path, 'w', encoding='utf-8') as log:
        try:
            agent.verify(tag)
            migrations = agent.adds_migrations(tag, current['commit'])
            dumps = sorted(agent.backups.glob(f'pre-{current.get("tag") or "none"}-*.dump'))
            if migrations and not restore_db:
                raise Refused('Die installierte Version hat die Datenbank geändert; zurück nur mit '
                              'der Sicherung von vor der Installation (Daten seitdem gehen verloren)')
            if migrations and not dumps:
                raise Refused('Keine Datenbank-Sicherung von vor der Installation gefunden')
        except Refused as exc:
            return _finish(agent, run_info, 'refused', str(exc))
        _, commit = agent.git('rev-parse', f'{tag}^{{commit}}')
        try:
            problems = roll_back(agent, commit.strip(), current.get('tag') or 'none',
                                 dumps[-1] if migrations else None, log)
        except Failed as exc:
            return _finish(agent, run_info, 'failed', str(exc))
        if problems:
            return _finish(agent, run_info, 'failed', '; '.join(problems))
        agent.save(installed={**agent.installed(), 'at': now()}, previous=current)
        return _finish(agent, run_info, 'ok', f'Zurück auf {tag}')


def refresh_signers(agent: Agent, log) -> None:
    """Take the release keys of the verified release just installed (a new or
    revoked key arrives this way). Never an empty file: that would lock the
    server out of every later release."""
    new = agent.project / 'deployment' / 'release-keys' / 'allowed_signers'
    try:
        keys = [l for l in new.read_text(encoding='utf-8').splitlines()
                if l.strip() and not l.lstrip().startswith('#')]
    except OSError:
        keys = []
    if keys:
        shutil.copyfile(new, agent.signers)
    else:
        log.write('release has no release keys: keeping the trusted ones\n')


def _finish(agent: Agent, run_info: dict, result: str, message: str) -> dict:
    run_info = {**run_info, 'result': result, 'message': message, 'finished_at': now()}
    agent.save(last_run=run_info)
    report_result(agent, run_info.get('request_id'), result, message)
    print(f'{result}: {message}')
    return run_info


def report_result(agent: Agent, request_id, result: str, message: str = '') -> None:
    """Queue the outcome of a request from the admin for the next sync."""
    if request_id is None:
        return
    outbox = [r for r in agent.status().get('outbox', []) if r.get('request_id') != request_id]
    outbox.append({'request_id': request_id, 'result': result, 'message': message})
    agent.save(outbox=outbox)


# ----------------------------------------------------------------- check / schedule

def check(agent: Agent) -> dict:
    agent.git('fetch', '--quiet', 'origin', '+refs/tags/*:refs/tags/*', timeout=300)
    current = agent.installed()
    available = []
    for version, tag in agent.channel_tags():
        if current.get('version') and version_tuple(version) <= version_tuple(current['version']):
            break
        try:
            agent.verify(tag)
            signed = True
        except Refused:
            signed = False
        available.append({'tag': tag, 'version': version, 'signed': signed})
    newest = next((a for a in available if a['signed']), None)
    return agent.save(
        installed={**current, **{k: v for k, v in agent.status().get('installed', {}).items()
                                 if k == 'at'}},
        channel=agent.channel, available=available, checked_at=now(),
        notes=agent.notes(newest['tag'], current.get('version')) if newest else [])


def schedule(agent: Agent, tag: str, when: str, request_id=None) -> dict:
    at = dt.datetime.fromisoformat(when)
    if at.tzinfo is None:
        at = at.astimezone()
    planned = agent.status().get('scheduled') or {}
    if planned.get('request_id') not in (None, request_id):
        report_result(agent, planned['request_id'], 'cancelled', 'durch neue Planung ersetzt')
    state = agent.save(scheduled={'tag': tag, 'at': at.isoformat(timespec='minutes'),
                                  'requested_at': now(), 'request_id': request_id})
    report_result(agent, request_id, 'scheduled', f'geplant für {at:%d.%m.%Y %H:%M}')
    return state


def cancel(agent: Agent, request_id=None) -> None:
    planned = agent.status().get('scheduled') or {}
    if planned.get('request_id') is not None:
        report_result(agent, planned['request_id'], 'cancelled', 'Planung aufgehoben')
    agent.save(scheduled=None)
    report_result(agent, request_id, 'ok', 'Planung aufgehoben' if planned else 'nichts geplant')


# ----------------------------------------------------------------- talking to OK-Tools

def read_env(path: Path) -> dict:
    values = {}
    try:
        lines = path.read_text(encoding='utf-8').splitlines()
    except OSError:
        return values
    for line in lines:
        m = re.match(r'^\s*([A-Za-z_][A-Za-z0-9_]*)=(.*)$', line)
        if m:
            values[m.group(1)] = m.group(2).strip().strip('"').strip("'")
    return values


def host_header(env: dict) -> str:
    """A name Django accepts (ALLOWED_HOSTS) for the direct call to web."""
    for host in (env.get('ALLOWED_HOSTS') or '').replace(' ', ',').split(','):
        host = host.strip()
        if host and host != '*' and not host.startswith('.'):
            return host
    return 'localhost'


def exchange(agent: Agent):
    """Post status and queued results; returns the next request, or None.

    Results stay queued until OK-Tools took them (web may be restarting)."""
    env = read_env(agent.production / '.env')
    token = os.environ.get('UPDATE_AGENT_TOKEN') or env.get('UPDATE_AGENT_TOKEN', '')
    if not token:
        return None
    url = (os.environ.get('OKTOOLS_UPDATE_SYNC_URL') or env.get('UPDATE_AGENT_URL')
           or 'http://127.0.0.1:8010/internal/update/host-sync/')
    status = agent.status()
    outbox = status.get('outbox', [])
    # What runs right now, with the time of the last installation if known.
    installed = {**agent.installed(),
                 **{k: v for k, v in (status.get('installed') or {}).items() if k == 'at'}}
    body = {'status': {**{k: v for k, v in status.items() if k != 'outbox'},
                       'installed': installed},
            'results': outbox}
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method='POST',
                                 headers={'Content-Type': 'application/json',
                                          'X-Internal-Token': token, 'Host': host_header(env)})
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            answer = json.load(resp)
    except (urllib.error.URLError, OSError, ValueError):
        if not status.get('offline'):
            agent.save(offline=now())
        return None
    sent = {r.get('request_id') for r in outbox}
    left = [r for r in agent.status().get('outbox', []) if r.get('request_id') not in sent]
    agent.save(outbox=left, offline=None, reported_at=now())
    request = answer.get('request') if isinstance(answer, dict) else None
    return request if isinstance(request, dict) else None


def handle(agent: Agent, request: dict) -> None:
    """Carry out one request the operator made on the update page."""
    rid, action, tag = request.get('id'), request.get('action'), request.get('tag') or ''
    if action in ('apply', 'rollback'):
        report_result(agent, rid, 'running', '')
        exchange(agent)  # the page shows "running" before web restarts
    if action == 'apply':
        apply(agent, tag, request_id=rid)
    elif action == 'rollback':
        rollback(agent, tag, bool(request.get('restore_db')), request_id=rid)
    elif action == 'schedule':
        try:
            schedule(agent, tag, request.get('run_at') or '', request_id=rid)
        except ValueError:
            report_result(agent, rid, 'refused', 'ungültige Zeit')
    elif action == 'cancel':
        cancel(agent, request_id=rid)
    elif action == 'check':
        check(agent)
        newest = next((a for a in agent.status().get('available', []) if a.get('signed')), None)
        report_result(agent, rid, 'ok', f'neu: {newest["version"]}' if newest else 'nichts Neues')
    else:
        report_result(agent, rid, 'refused', f'unbekannte Aktion {action}')


def sync(agent: Agent) -> None:
    """Every minute: report, carry out the operator's request, run what is due."""
    request = exchange(agent)
    if request:
        handle(agent, request)
        exchange(agent)
    planned = agent.status().get('scheduled')
    if planned and dt.datetime.fromisoformat(planned['at']) <= dt.datetime.now().astimezone():
        apply(agent, planned['tag'], request_id=planned.get('request_id'))
        exchange(agent)


# ----------------------------------------------------------------- setup

SYSTEMD_DIR = Path('/etc/systemd/system')
UNITS = {
    'oktools-update-sync.service': """[Unit]
Description=OK-Tools update agent: report to the admin, carry out its requests
After=network-online.target docker.service
Wants=network-online.target

[Service]
Type=oneshot
User={user}
Group={group}
Environment=OKTOOLS_UPDATE_HOME={home}
ExecStart={python} {target} sync
# An installation runs inside this service and may take an hour (update.sh
# waits for Celery); the timer starts the next run only after it ended.
TimeoutStartSec=infinity
""",
    'oktools-update-sync.timer': """[Unit]
Description=OK-Tools update agent every minute

[Timer]
OnBootSec=90s
OnUnitInactiveSec=50s
AccuracySec=5s

[Install]
WantedBy=timers.target
""",
    'oktools-update-check.service': """[Unit]
Description=OK-Tools update agent: look for new signed releases
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
User={user}
Group={group}
Environment=OKTOOLS_UPDATE_HOME={home}
ExecStart={python} {target} check
TimeoutStartSec=15min
""",
    'oktools-update-check.timer': """[Unit]
Description=OK-Tools update agent: hourly look for new releases

[Timer]
OnCalendar=hourly
RandomizedDelaySec=10min
Persistent=true

[Install]
WantedBy=timers.target
""",
}


def install(project: Path, production: Path, channel: str) -> Path:
    """Copy the agent next to the production files and set up its timer."""
    home = production / 'update'
    (home / 'bin').mkdir(parents=True, exist_ok=True)
    (home / 'logs').mkdir(exist_ok=True)
    cfg = home / 'config.json'
    data = json.loads(cfg.read_text(encoding='utf-8')) if cfg.is_file() else {}
    data.update(project_dir=str(project), production_dir=str(production),
                channel=data.get('channel', channel))
    target = home / 'bin' / 'oktools-update.py'
    shutil.copyfile(__file__, target)
    target.chmod(0o755)
    signers = home / 'allowed_signers'
    repo_signers = project / 'deployment' / 'release-keys' / 'allowed_signers'
    if repo_signers.is_file() and not (signers.is_file() and signers.read_text().strip()):
        shutil.copyfile(repo_signers, signers)  # first install: trust the checkout once
    _ensure_token(production / '.env')

    user = _owner(production)
    # Timers set up once with sudo stay: the units call the copy in update/bin,
    # so an update run without root only replaces that copy.
    if (os.geteuid() != 0 and _systemd_active()) or _install_systemd_as_root(target, home, user):
        _remove_cron()
        data['timer'] = 'systemd'
        print('Timer: systemd (oktools-update-sync.timer, oktools-update-check.timer)')
    elif _install_cron(target):
        data['timer'] = 'cron'
        print('Timer: crontab of this user (no root). For systemd timers run once:')
        print(f'  sudo {sys.executable} {target} install-systemd --user {user}')
    else:
        data['timer'] = 'none'
        print('No timer: the agent does not run. Set up systemd timers once with:')
        print(f'  sudo {sys.executable} {target} install-systemd --user {user}')
    cfg.write_text(json.dumps(data, indent=2), encoding='utf-8')
    Agent(home).save(timer=data['timer'], channel=data['channel'])
    if os.geteuid() == 0:  # install.sh as root: the agent runs as the owner of the files
        stat = production.stat()
        for path in [home, *home.rglob('*')]:
            os.chown(path, stat.st_uid, stat.st_gid)
    print(f'Update agent installed: {target} (channel {data["channel"]})')
    return home


def _owner(path: Path) -> str:
    import pwd
    return pwd.getpwuid(path.stat().st_uid).pw_name


def _ensure_token(env_file: Path) -> None:
    if not env_file.is_file() or read_env(env_file).get('UPDATE_AGENT_TOKEN'):
        return
    import secrets
    try:
        with open(env_file, 'a', encoding='utf-8') as fh:  # appending keeps owner and mode
            fh.write('\n# Update agent (deployment/update/oktools-update.py, System -> Update)\n'
                     f'UPDATE_AGENT_TOKEN={secrets.token_hex(32)}\n')
        print(f'UPDATE_AGENT_TOKEN added to {env_file} (web sees it after the next restart)')
    except OSError as exc:
        print(f'UPDATE_AGENT_TOKEN not written to {env_file}: {exc}')


def _install_systemd_as_root(target: Path, home: Path, user: str) -> bool:
    if not shutil.which('systemctl') or not SYSTEMD_DIR.is_dir():
        return False
    cmd = [sys.executable, str(target), 'install-systemd', '--user', user, '--home', str(home)]
    if os.geteuid() == 0:
        return install_systemd(user, home, target) == 0
    if not shutil.which('sudo'):
        return False
    rc, out = run(['sudo', '-n', *cmd], timeout=120)
    if rc != 0:
        print(f'systemd timers not installed ({out.strip()[-160:] or "sudo needs a password"})')
    return rc == 0


def install_systemd(user: str, home: Path, target: Path) -> int:
    """As root: write and start the timers; the services run as `user`."""
    import grp
    import pwd
    if os.geteuid() != 0:
        print('install-systemd needs root')
        return 1
    entry = pwd.getpwnam(user)
    values = {'user': user, 'group': grp.getgrgid(entry.pw_gid).gr_name, 'home': home,
              'python': shutil.which('python3') or sys.executable, 'target': target}
    for name, text in UNITS.items():
        (SYSTEMD_DIR / name).write_text(text.format(**values), encoding='utf-8')
    run(['systemctl', 'daemon-reload'])
    rc, out = run(['systemctl', 'enable', '--now', 'oktools-update-sync.timer',
                   'oktools-update-check.timer'])
    if rc != 0:
        print(out)
        return rc
    _remove_cron(user)  # the fallback lines, if the agent ran from cron so far
    cfg = Path(home) / 'config.json'
    if cfg.is_file():  # the page shows how the agent runs
        data = json.loads(cfg.read_text(encoding='utf-8'))
        data['timer'] = 'systemd'
        cfg.write_text(json.dumps(data, indent=2), encoding='utf-8')
        Agent(Path(home)).save(timer='systemd')
        for path in [Path(home), *Path(home).rglob('*')]:  # written as root, used by `user`
            os.chown(path, entry.pw_uid, entry.pw_gid)
    print(f'systemd timers enabled, services run as {user}')
    return 0


def _systemd_active() -> bool:
    if not shutil.which('systemctl'):
        return False
    rc, _ = run(['systemctl', 'is-enabled', '--quiet', 'oktools-update-sync.timer'])
    return rc == 0


def _remove_cron(user: str = None) -> None:
    if not shutil.which('crontab'):
        return
    who = ['-u', user] if user and os.geteuid() == 0 else []
    rc, current = run(['crontab', *who, '-l'])
    if rc != 0 or CRON_MARK not in current:
        return
    lines = [l for l in current.splitlines() if CRON_MARK not in l]
    subprocess.run(['crontab', *who, '-'], input='\n'.join(lines) + '\n' if lines else '',
                   text=True)


def _install_cron(target: Path) -> bool:
    if not shutil.which('crontab'):
        print('crontab not found')
        return False
    rc, current = run(['crontab', '-l'])
    lines = [l for l in (current.splitlines() if rc == 0 else []) if CRON_MARK not in l]
    py = shutil.which('python3') or sys.executable
    lines += [f'* * * * * {py} {target} sync >/dev/null 2>&1 {CRON_MARK}',
              f'17 * * * * {py} {target} check >/dev/null 2>&1 {CRON_MARK}']
    subprocess.run(['crontab', '-'], input='\n'.join(lines) + '\n', text=True, check=True)
    return True


def locate_home(args) -> Path:
    if getattr(args, 'home', None):
        return Path(args.home)
    if os.environ.get('OKTOOLS_UPDATE_HOME'):
        return Path(os.environ['OKTOOLS_UPDATE_HOME'])
    here = Path(__file__).resolve()
    if here.parent.name == 'bin' and (here.parent.parent / 'config.json').is_file():
        return here.parent.parent
    raise SystemExit('Not installed: run `oktools-update.py install --project-dir ... --production-dir ...`')


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    sub = parser.add_subparsers(dest='command', required=True)
    sub.add_parser('status')
    sub.add_parser('check')
    sub.add_parser('sync')
    sub.add_parser('cancel')
    p = sub.add_parser('apply')
    p.add_argument('tag')
    p.add_argument('--force', action='store_true', help='also a tag that failed before')
    p = sub.add_parser('schedule')
    p.add_argument('tag')
    p.add_argument('when')
    p = sub.add_parser('rollback')
    p.add_argument('tag')
    p.add_argument('--restore-db', action='store_true')
    p = sub.add_parser('install')
    p.add_argument('--project-dir', type=Path, required=True)
    p.add_argument('--production-dir', type=Path, required=True)
    p.add_argument('--channel', default='stable', choices=sorted(CHANNEL_PATTERNS))
    p = sub.add_parser('install-systemd', help='as root: timers that run the agent as USER')
    p.add_argument('--user', required=True)
    p.add_argument('--home', type=Path)
    args = parser.parse_args(argv)

    if args.command == 'install':
        install(args.project_dir.resolve(), args.production_dir.resolve(), args.channel)
        return 0
    if args.command == 'install-systemd':
        home = locate_home(args)
        return install_systemd(args.user, home, home / 'bin' / 'oktools-update.py')
    agent = Agent(locate_home(args))
    if args.command == 'status':
        print(json.dumps({**agent.status(), 'running': agent.installed()}, indent=2, ensure_ascii=False))
        return 0

    lock = open(agent.home / 'lock', 'w')
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | (fcntl.LOCK_NB if args.command in ('sync', 'check') else 0))
    except BlockingIOError:
        return 0  # an installation is running; the minute/hour timer comes back
    try:
        if args.command == 'check':
            check(agent)
        elif args.command == 'sync':
            sync(agent)
        elif args.command == 'cancel':
            cancel(agent)
        elif args.command == 'schedule':
            schedule(agent, args.tag, args.when)
        elif args.command == 'apply':
            return 0 if apply(agent, args.tag, args.force)['result'] == 'ok' else 1
        elif args.command == 'rollback':
            return 0 if rollback(agent, args.tag, args.restore_db)['result'] == 'ok' else 1
    finally:
        lock.close()
    return 0


if __name__ == '__main__':
    sys.exit(main())
