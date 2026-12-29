"""No foreign scripts, and no unescaped values in HTML built by JavaScript."""

from pathlib import Path
import re

import pytest
from django.conf import settings
from django.contrib.staticfiles import finders
from django.template.loader import render_to_string


FOREIGN = re.compile(
    r'<(?:script|link|img|iframe)\b[^>]*?\b(?:src|href)=\\?["\'](?:https?:)?//[^>]*>', re.I)
HELPER = "ok_tools/js/escape.js"

# Fields with text that people typed, or an error that may quote it.
TEXT = (r'(?:title|subtitle|name|filename|\w+_name|description|email|\w+_email|author|project|purpose|'
        r'notes|location|category|manufacturer|owner|message|error|city|gender|project_leader|'
        r'user_name|userName|userEmail|senderResponsible|inventory_number|availability_info)')
IN_TEMPLATE_LITERAL = re.compile(r'\$\{\(?(?!\w+I18n\.)(?:[\w.]+\.)?' + TEXT + r'\b(?!\s*\?[^.?])[^}]*\}')
CONCATENATED = re.compile(r"(?:>|=\")'\s*\+\s*\(?(?:[\w.]+\.)?" + TEXT + r"\b")


def _sources(*suffixes):
    """Own files of the project, without vendored, built and test files."""
    base = Path(settings.BASE_DIR)
    for path in base.rglob('*'):
        parts = path.relative_to(base).parts
        if path.suffix in suffixes and not {
                'vendor', 'build', 'node_modules', 'tests', 'collected_static', 'static_root', 'media',
        }.intersection(parts) and not parts[0].startswith('.') and not path.name.endswith('tests.py'):
            yield path, path.read_text(encoding='utf-8')


def test__scripts__no_foreign_files():
    """A changed file on a CDN would run with the rights of the staff."""
    found = [f'{path}: {match[0]}' for path, text in _sources('.html', '.js', '.jsx', '.py')
             for match in FOREIGN.finditer(text) if not re.match(r'<link[^>]*rel="canonical"', match[0])]
    assert not found


def test__scripts__values_in_html_are_escaped():
    """Names and titles go through escapeHtml() where a script writes HTML."""
    found = []
    for path, text in _sources('.html', '.js'):
        for number, line in enumerate(text.splitlines(), 1):
            if re.search(r'</?[a-z]', line) and (
                    IN_TEMPLATE_LITERAL.search(line) or CONCATENATED.search(line)):
                found.append(f'{path}:{number}: {line.strip()[:150]}')
    assert not found


def test__scripts__tags_are_added_as_text():
    """The tags of a license are shown as text, not parsed as HTML."""
    text = Path(finders.find('licenses/js/tags_input.js')).read_text(encoding='utf-8')
    assert 'innerHTML = tag' not in text
    assert text.count('tagElement.append(tag)') == 2


def test__scripts__csv_cells_are_escaped():
    """Text cells of the CSV buttons go through csvCell()."""
    for path, text in _sources('.html'):
        assert not re.search(r'`,?"\$\{|\'"\' \+ cellText', text), path


@pytest.mark.parametrize('base', ('base.html', 'dashboard/base.html'))
def test__scripts__helper_is_loaded(base):
    """Pages whose scripts call the helper load it, themselves or by their base."""
    assert finders.find(HELPER)
    text = render_to_string(base) if base != 'dashboard/base.html' else (
        Path(settings.BASE_DIR) / 'dashboard/templates/dashboard/base.html').read_text(encoding='utf-8')
    assert HELPER.rsplit('/', 1)[1] in text
    loads = re.compile(r"extends ['\"](?:dashboard/)?base\.html|js/escape\.js")
    for path, text in _sources('.html'):
        if re.search(r'\b(?:escapeHtml|csvCell)\(', text) and 'function escapeHtml(' not in text:
            assert loads.search(text), path


def test__audio_job__measurements_are_escaped():
    """Values measured from a file are no HTML."""
    from tools.models import AudioNormalizeJob
    job = AudioNormalizeJob(pk=1, analysis_before={'x': '<img src=x>'}, analysis_after={'x': '<img src=x>'})
    page = render_to_string('tools/audio_normalize_job_detail.html', {'job': job})
    assert '<img src=x>' not in page
    assert page.count('&lt;img src=x&gt;') == 2
