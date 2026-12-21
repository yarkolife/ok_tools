import io
from pathlib import Path
import shutil
import subprocess
import unittest

from pypdf import PdfReader

from .fdf import build_text_fdf


class LicenseFormTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('pdftk'), 'PDFtk required')
    def test_unicode_fields_survive_pdftk(self):
        template = Path(__file__).parent / 'files/2017_Antrag_Einzelgenehmigung_ausfuellbar.pdf'
        fields = [('title', '🎆 Grüße – 🥂 ✨'), ('subtitle', r'(Teil 1) \ Шоу')]
        result = subprocess.run(
            ['pdftk', str(template), 'fill_form', '-', 'output', '-'],
            input=build_text_fdf(fields), capture_output=True, check=True,
        )
        values = PdfReader(io.BytesIO(result.stdout)).get_form_text_fields()
        for name, value in fields:
            self.assertEqual(values[name], value)
