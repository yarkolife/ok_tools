#!/usr/bin/env python3
"""Release OK-Tools: check a version and set its signed tag.

A tag is the decision "this is released". Servers install tags only, and only
tags signed with a key in deployment/release-keys/allowed_signers.

    python deployment/scripts/release.py check            what `tag` would check
    python deployment/scripts/release.py tag              tag vX.Y.Z (signed)
    python deployment/scripts/release.py promote X.Y.Z    tag stable-vX.Y.Z on vX.Y.Z
    python deployment/scripts/release.py notes [FROM]     changes since FROM, with
                                                          the operator lines
    python deployment/scripts/release.py verify TAG       check a tag's signature

Every CHANGES.md section starts with two lines the operator sees before an
update:

    2026-12-10 (Version 4.90.0)
    ==========================

    Unterbrechung: Web-Oberfläche ~1 Min
    Datenbank: Migration

"Datenbank: Migration" must be written exactly when the release adds Django
migrations since the previous release tag, "Datenbank: keine Änderung"
otherwise; `check` compares it with git.

Channels: every server installs `stable-v*` tags on the operator's request.
`tag` sets `vX.Y.Z`; after it ran on the test server, `promote` sets
`stable-vX.Y.Z` on the same commit.

Standard library only: it runs on the maintainer's PC and on the servers.
"""

from dataclasses import dataclass
from dataclasses import field
from pathlib import Path
import argparse
import os
import re
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[2]
ALLOWED_SIGNERS = ROOT / 'deployment' / 'release-keys' / 'allowed_signers'
RELEASE_BRANCH = 'version_4'
NO_DB_CHANGE = 'keine Änderung'
DB_MIGRATION = 'Migration'

_HEADING = re.compile(r'^(\d{4}-\d{2}-\d{2}) \(Version (\d+\.\d+\.\d+)\)\s*$')
_VERSION_PY = re.compile(r"^VERSION\s*=\s*['\"](\d+\.\d+\.\d+)['\"]", re.M)
_README = re.compile(r'^\*\*Current Version\*\*:\s*(\d+\.\d+\.\d+)', re.M)
_MIGRATION = re.compile(r'^[^/]+(?:/[^/]+)*/migrations/\d{4}_[^/]+\.py$')


class ReleaseError(Exception):
    """The release is not ready; the message says what to fix."""


@dataclass
class Section:
    """One version section of CHANGES.md."""

    date: str
    version: str
    lines: list = field(default_factory=list)  # body, without heading

    @property
    def interruption(self):
        return self._value('Unterbrechung')

    @property
    def database(self):
        return self._value('Datenbank')

    def _value(self, key):
        for line in self.lines:
            if line.startswith(f'{key}:'):
                return line.split(':', 1)[1].strip()
        return None

    @property
    def text(self):
        return '\n'.join(self.lines).strip()


# ------------------------------------------------------------------ parsing

def parse_changes(text: str) -> list:
    """Sections of CHANGES.md, newest first."""
    sections = []
    lines = text.replace('\r\n', '\n').split('\n')
    i = 0
    while i < len(lines):
        m = _HEADING.match(lines[i])
        if m and i + 1 < len(lines) and set(lines[i + 1].strip()) == {'='}:
            sections.append(Section(m.group(1), m.group(2)))
            i += 2
            continue
        if sections:
            sections[-1].lines.append(lines[i])
        i += 1
    return sections


def version_tuple(version: str) -> tuple:
    return tuple(int(p) for p in version.split('.'))


# ---------------------------------------------------------------------- git

def git(*args, check=True) -> str:
    out = subprocess.run(['git', *args], cwd=ROOT, capture_output=True, text=True)
    if check and out.returncode != 0:
        raise ReleaseError(f'git {" ".join(args)}: {out.stderr.strip() or out.stdout.strip()}')
    return out.stdout.strip()


def release_tags() -> list:
    """vX.Y.Z tags, newest version first."""
    tags = [t for t in git('tag', '--list', 'v*').splitlines() if re.fullmatch(r'v\d+\.\d+\.\d+', t)]
    return sorted(tags, key=lambda t: version_tuple(t[1:]), reverse=True)


def previous_tag(version: str):
    """The newest release tag older than `version`, or None."""
    older = [t for t in release_tags() if version_tuple(t[1:]) < version_tuple(version)]
    return older[0] if older else None


def added_migrations(since: str, until: str = 'HEAD') -> list:
    names = git('diff', '--name-only', '--diff-filter=A', f'{since}..{until}')
    return sorted(n for n in names.splitlines() if _MIGRATION.match(n))


# -------------------------------------------------------------------- check

def current_version() -> str:
    m = _VERSION_PY.search((ROOT / 'ok_tools' / 'version.py').read_text(encoding='utf-8'))
    if not m:
        raise ReleaseError('VERSION not found in ok_tools/version.py')
    return m.group(1)


def check(since=None) -> Section:
    """Everything `tag` needs; returns the section of the current version."""
    version = current_version()
    problems = []

    readme = _README.search((ROOT / 'README.rst').read_text(encoding='utf-8'))
    if not readme:
        problems.append('README.rst: "**Current Version**" not found')
    elif readme.group(1) != version:
        problems.append(f'README.rst says {readme.group(1)}, ok_tools/version.py {version}')

    sections = parse_changes((ROOT / 'CHANGES.md').read_text(encoding='utf-8'))
    if not sections or sections[0].version != version:
        top = sections[0].version if sections else 'nothing'
        raise ReleaseError(f'CHANGES.md starts with {top}, expected a section for {version}')
    section = sections[0]

    if not section.interruption:
        problems.append(
            f'CHANGES.md {version}: line "Unterbrechung: ..." missing '
            '(e.g. "Unterbrechung: keine" or "Unterbrechung: Web-Oberfläche ~1 Min")')
    if section.database not in (NO_DB_CHANGE, DB_MIGRATION):
        problems.append(
            f'CHANGES.md {version}: line "Datenbank: {NO_DB_CHANGE}" or '
            f'"Datenbank: {DB_MIGRATION}" missing')
    else:
        base = since or previous_tag(version)
        if base is None:
            problems.append(
                'no earlier release tag to compare migrations with: '
                'give --since <commit of the version running on the servers>')
        else:
            migrations = added_migrations(base)
            if migrations and section.database != DB_MIGRATION:
                problems.append(
                    f'CHANGES.md {version} says "Datenbank: {section.database}", but '
                    f'{len(migrations)} migration(s) were added since {base}: '
                    + ', '.join(migrations))
            if not migrations and section.database == DB_MIGRATION:
                problems.append(
                    f'CHANGES.md {version} says "Datenbank: {DB_MIGRATION}", but no '
                    f'migration was added since {base}')

    if f'v{version}' in release_tags():
        problems.append(f'tag v{version} exists already: raise the version')

    if problems:
        raise ReleaseError('\n'.join(f'- {p}' for p in problems))
    return section


def notes(since: str = None, until_version: str = None) -> str:
    """Sections newer than `since` (a version or tag), newest first."""
    sections = parse_changes((ROOT / 'CHANGES.md').read_text(encoding='utf-8'))
    floor = version_tuple(since.removeprefix('stable-').removeprefix('v')) if since else None
    ceiling = version_tuple(until_version) if until_version else None
    picked = [s for s in sections
              if (floor is None or version_tuple(s.version) > floor)
              and (ceiling is None or version_tuple(s.version) <= ceiling)]
    out = []
    for s in picked:
        out.append(f'{s.date} (Version {s.version})')
        out.append(s.text)
        out.append('')
    return '\n'.join(out).strip()


# ---------------------------------------------------------------- commands

def _require_clean_release_branch():
    if git('status', '--porcelain', '--untracked-files=no'):
        raise ReleaseError('the working tree has uncommitted changes')
    branch = git('rev-parse', '--abbrev-ref', 'HEAD')
    if branch != RELEASE_BRANCH:
        raise ReleaseError(f'releases are tagged on {RELEASE_BRANCH}, not on {branch}')
    git('fetch', '--quiet', 'origin', RELEASE_BRANCH)
    if git('rev-parse', 'HEAD') != git('rev-parse', f'origin/{RELEASE_BRANCH}'):
        raise ReleaseError(f'HEAD is not origin/{RELEASE_BRANCH}: push (or pull) first')


def _require_signing_key():
    if not git('config', '--get', 'user.signingkey', check=False):
        raise ReleaseError(
            'no signing key configured. Once:\n'
            '  git config --global gpg.format ssh\n'
            '  git config --global user.signingkey ~/.ssh/oktools-release.pub\n'
            'and add the public key to deployment/release-keys/allowed_signers')


def cmd_check(args):
    section = check(args.since)
    print(f'OK-Tools {section.version}: ready to tag')
    print(f'  Unterbrechung: {section.interruption}')
    print(f'  Datenbank: {section.database}')
    return 0


def cmd_tag(args):
    _require_signing_key()
    _require_clean_release_branch()
    section = check(args.since)
    tag = f'v{section.version}'
    message = f'OK-Tools {section.version}\n\n{section.text}\n'
    git('tag', '-s', tag, '-m', message)
    verify(tag)
    print(f'Tagged {tag} (signed). Publish: git push origin {tag}')
    print(f'After it ran on the test server: release.py promote {section.version}')
    return 0


def cmd_promote(args):
    _require_signing_key()
    tag = f'v{args.version}'
    verify(tag)
    stable = f'stable-v{args.version}'
    git('tag', '-s', stable, '-m', f'OK-Tools {args.version} (stable)', f'{tag}^{{commit}}')
    verify(stable)
    print(f'Tagged {stable}. Publish: git push origin {stable}')
    return 0


def verify(tag: str, allowed_signers: Path = None) -> None:
    """Raise unless `tag` is signed by a key in the allowed signers file."""
    signers = Path(allowed_signers or os.environ.get('OKTOOLS_ALLOWED_SIGNERS') or ALLOWED_SIGNERS)
    if not signers.is_file() or not signers.read_text(encoding='utf-8').strip():
        raise ReleaseError(f'no release keys in {signers}')
    out = subprocess.run(
        ['git', '-c', 'gpg.format=ssh', '-c', f'gpg.ssh.allowedSignersFile={signers}',
         'verify-tag', tag],
        cwd=ROOT, capture_output=True, text=True)
    if out.returncode != 0:
        raise ReleaseError(f'{tag}: signature not valid - {out.stderr.strip()}')
    # Same checks as in the update agent: the signed content must be this tag.
    header = git('cat-file', 'tag', f'refs/tags/{tag}').split('\n\n', 1)[0]
    if f'tag {tag}' not in header.splitlines():
        raise ReleaseError(f'{tag}: the signature belongs to another tag')
    m = _VERSION_PY.search(git('show', f'refs/tags/{tag}:ok_tools/version.py'))
    if not m or m.group(1) != tag.removeprefix('stable-').removeprefix('v'):
        raise ReleaseError(f'{tag} contains version {m.group(1) if m else "unknown"}')


def cmd_verify(args):
    verify(args.tag, args.allowed_signers)
    print(f'{args.tag}: signed by a release key')
    return 0


def cmd_notes(args):
    print(notes(args.since, args.until))
    return 0


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding='utf-8')  # the Windows console
        except (AttributeError, ValueError):
            pass
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    sub = parser.add_subparsers(dest='command', required=True)
    p = sub.add_parser('check', help='check version, CHANGES.md lines and migrations')
    p.add_argument('--since', help='compare migrations with this commit/tag '
                                   '(default: the previous release tag)')
    p.set_defaults(func=cmd_check)
    p = sub.add_parser('tag', help='check, then set the signed tag vX.Y.Z')
    p.add_argument('--since', help='as for check')
    p.set_defaults(func=cmd_tag)
    p = sub.add_parser('promote', help='set stable-vX.Y.Z on vX.Y.Z')
    p.add_argument('version')
    p.set_defaults(func=cmd_promote)
    p = sub.add_parser('verify', help="check a tag's signature")
    p.add_argument('tag')
    p.add_argument('--allowed-signers', type=Path)
    p.set_defaults(func=cmd_verify)
    p = sub.add_parser('notes', help='CHANGES.md sections newer than a version')
    p.add_argument('since', nargs='?')
    p.add_argument('--until')
    p.set_defaults(func=cmd_notes)
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except ReleaseError as exc:
        print(f'Not released:\n{exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
