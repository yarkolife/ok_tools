"""English texts in the code, German ones in the .po files, none missing."""

from django.conf import settings
from django.utils import translation
from pathlib import Path
import ast
import pytest
import re


ROOT = Path(settings.BASE_DIR)
CATALOGUES = sorted(ROOT.glob('*/locale/de/LC_MESSAGES/*.po'))
MARKERS = {'_', '_p', 'gettext', 'gettext_lazy', 'ngettext', 'ngettext_lazy'}
# Names of federal states and texts quoted from official German forms.
GERMAN_NAMES = {'Baden-Württemberg', 'Thüringen'}
SKIPPED = {'migrations', 'tests', 'node_modules', 'staticfiles', 'build', 'management'}


def _entries(path):
    """``(msgid, translated)`` of every entry in use."""
    for block in re.split(r'\n{2,}', path.read_text(encoding='utf-8').replace('\r\n', '\n')):
        fields = {}
        for name, value in re.findall(r'^(msg\w+(?:\[\d\])?) ((?:".*"\n?)+)', block, re.M):
            fields[name] = re.sub(r'\\(.)', lambda m: {'n': '\n', 't': '\t'}.get(m[1], m[1]),
                                  ''.join(re.findall(r'^"(.*)"$', value, re.M)))
        if fields.get('msgid'):
            fuzzy = re.search(r'^#,.*\bfuzzy\b', block, re.M)
            yield fields['msgid'], not fuzzy and all(v for k, v in fields.items() if k.startswith('msgstr'))


def _marked():
    """``(file, msgid)`` of every text the code marks for translation."""
    apps = [folder for folder in ROOT.iterdir() if (folder / '__init__.py').is_file()]
    for path in (p for app in apps for p in app.rglob('*') if p.suffix in ('.py', '.html', '.txt')):
        name = path.relative_to(ROOT)
        if SKIPPED & set(name.parts) or re.search(r'test', path.name):
            continue
        source = path.read_text(encoding='utf-8').replace('\r\n', '\n')
        if path.suffix == '.py':
            for node in ast.walk(ast.parse(source)):
                if isinstance(node, ast.Call) and node.args and isinstance(node.args[0], ast.Constant):
                    if getattr(node.func, 'id', getattr(node.func, 'attr', '')) in MARKERS and node.args[0].value:
                        yield str(name), node.args[0].value
        else:
            source = re.sub(r'\{#.*?#\}|\{%\s*comment.*?endcomment\s*%\}', '', source, flags=re.S)
            for _quote, text in re.findall(r'\{%\s*(?:trans|translate)\s+(["\'])(.*?)\1', source):
                yield str(name), text


@pytest.mark.parametrize('path', CATALOGUES, ids=lambda path: f'{path.parts[-5]}/{path.name}')
def test_every_entry_is_translated(path):
    """Empty and fuzzy entries are not shown: the page falls back to English."""
    assert [msgid for msgid, translated in _entries(path) if not translated] == []


def test_every_marked_text_has_an_entry():
    known = {msgid for path in CATALOGUES for msgid, _translated in _entries(path)}
    with translation.override('de'):
        missing = {(name, text) for name, text in _marked()
                   if text not in known and text.replace('%', '%%') not in known
                   and translation.gettext(text) == text}
    assert sorted(missing) == []


def test_the_code_is_english():
    german = {(name, text) for name, text in _marked()
              if text not in GERMAN_NAMES and re.search('[äöüßÄÖÜ]', re.sub(r'\(.*?\)|".*?"|“.*?”', '', text))}
    assert sorted(german) == []
