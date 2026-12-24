"""Tests for automatic cover generation (media_files.covers).

Pure logic (series parsing, deterministic variation, config resolving,
template rendering) uses SimpleTestCase; resolver rules and config loading
from the database use TestCase.
"""

from django.test import SimpleTestCase, TestCase, override_settings
from PIL import Image, ImageDraw

from media_files.covers import variations
from media_files.covers import renderer
from media_files.covers.config import (
    ASSETS_DIR,
    CoverConfig,
    DEFAULT_BODY_FONT,
    DEFAULT_TITLE_FONT,
    get_cover_config,
)
from media_files.covers.data import CoverData
from media_files.covers.resolver import resolve_template
from media_files.covers.series import parse_series
from media_files.covers.templates import (
    BaseCover,
    JournalCover,
    TrailerCover,
    get_template,
)


def _synthetic_bg(size=(1280, 720)):
    """A plain RGB image standing in for an extracted video frame."""
    return Image.new('RGB', size, (90, 90, 110))


def _test_config(**overrides):
    """A CoverConfig pointing at the bundled assets."""
    base = dict(
        enabled=True,
        logo_path=str(ASSETS_DIR / 'logo.png'),
        title_font_path=str(DEFAULT_TITLE_FONT),
        body_font_path=str(DEFAULT_BODY_FONT),
    )
    base.update(overrides)
    return CoverConfig(**base)


class SeriesParserTest(SimpleTestCase):
    """Episode/series extraction from titles."""

    def test_parses_folge(self):
        info = parse_series('Haltestelle - das Straßenbahnmagazin Folge 248')
        self.assertTrue(info.matched)
        self.assertEqual(info.part, 248)
        self.assertEqual(info.marker, 'Folge')
        self.assertEqual(info.series, 'Haltestelle - das Straßenbahnmagazin')

    def test_parses_teil_with_total(self):
        info = parse_series('CSD Halle 13.09.2025 Teil: 2/4')
        self.assertEqual(info.part, 2)
        self.assertEqual(info.total, 4)
        self.assertEqual(info.series, 'CSD Halle 13.09.2025')

    def test_no_marker(self):
        info = parse_series('Democrazy')
        self.assertFalse(info.matched)
        self.assertIsNone(info.part)

    def test_empty_title(self):
        self.assertFalse(parse_series('').matched)


class VariationsTest(SimpleTestCase):
    """Deterministic per-number variation."""

    def test_stable_for_same_number(self):
        self.assertEqual(
            variations.variant_index(17150, 3),
            variations.variant_index(17150, 3),
        )

    def test_index_in_range(self):
        for n in range(0, 500, 7):
            self.assertIn(variations.variant_index(n, 3), (0, 1, 2))

    def test_count_one_is_zero(self):
        self.assertEqual(variations.variant_index(123, 1), 0)

    def test_distributes_across_numbers(self):
        seen = {variations.variant_index(n, 3) for n in range(100)}
        self.assertGreater(len(seen), 1)

    def test_pick_stable(self):
        choices = ('a', 'b', 'c')
        self.assertEqual(
            variations.pick(42, choices), variations.pick(42, choices))
        self.assertIsNone(variations.pick(42, []))


class CoverConfigTest(SimpleTestCase):
    """Accent and template resolution on a plain CoverConfig."""

    def test_accent_override_wins(self):
        cfg = _test_config(category_colors={'Trailer': '#123456'})
        self.assertEqual(cfg.accent_for_category('Trailer'), '#123456')

    def test_builtin_category_color(self):
        cfg = _test_config()
        self.assertEqual(cfg.accent_for_category('Trailer'), '#FF6B00')

    def test_unknown_category_stable_hash(self):
        cfg = _test_config()
        a = cfg.accent_for_category('Some Channel Specific Category')
        b = cfg.accent_for_category('Some Channel Specific Category')
        self.assertEqual(a, b)
        self.assertTrue(a.startswith('#'))

    def test_template_for_category_builtin(self):
        self.assertEqual(_test_config().template_for_category('Trailer'), 'trailer')

    def test_template_for_category_default_base(self):
        self.assertEqual(_test_config().template_for_category('Heimatdoku'), 'base')

    def test_template_rules_override(self):
        cfg = _test_config(category_templates={'Heimatdoku': 'journal'})
        self.assertEqual(cfg.template_for_category('Heimatdoku'), 'journal')


class TemplateRegistryTest(SimpleTestCase):
    """The name->class registry used by config/resolver."""

    def test_known_names(self):
        self.assertIs(get_template('base'), BaseCover)
        self.assertIs(get_template('journal'), JournalCover)
        self.assertIs(get_template('trailer'), TrailerCover)

    def test_unknown_defaults_to_base(self):
        self.assertIs(get_template('does-not-exist'), BaseCover)


class RenderSmokeTest(SimpleTestCase):
    """Each template renders a 1280x720 RGB image without crashing."""

    def _assert_cover(self, image):
        self.assertEqual(image.mode, 'RGB')
        self.assertEqual(image.size, (1280, 720))

    def test_base_renders(self):
        data = CoverData(title='Ein Test über Umläute: äöüß',
                         author='Max Mustermann', category='Heimatdoku', number=17150)
        self._assert_cover(BaseCover().render(_synthetic_bg(), data, _test_config()))

    def test_journal_renders(self):
        data = CoverData(title='Rudi Ra Teil 14', author='Studio', category='Familie',
                         number=14, series='Rudi Ra', episode_marker='Teil', episode_part=14)
        self._assert_cover(JournalCover().render(_synthetic_bg(), data, _test_config()))

    def test_trailer_renders(self):
        data = CoverData(title='Filmfest 2025', author='OK', category='Trailer', number=84)
        self._assert_cover(TrailerCover().render(_synthetic_bg(), data, _test_config()))

    def test_renders_without_metadata(self):
        # No license -> empty fields must not crash (only frame + logo).
        data = CoverData(number=999)
        self._assert_cover(BaseCover().render(_synthetic_bg(), data, _test_config()))

    def test_theme_override_applies(self):
        data = CoverData(title='X', category='Heimatdoku', number=5)
        theme = {'accent': '#FFD400', 'background_style': 'cinematic'}
        self._assert_cover(
            BaseCover().render(_synthetic_bg(), data, _test_config(), theme=theme))

    def test_overlay_renders_png(self):
        import tempfile
        from types import SimpleNamespace
        from PIL import Image
        from media_files.covers.templates.overlay import OverlayCover

        with tempfile.NamedTemporaryFile(suffix='.png', delete=False) as tmp:
            Image.new('RGBA', (1280, 720), (230, 0, 126, 180)).save(tmp.name)
            overlay = SimpleNamespace(
                image=SimpleNamespace(path=tmp.name, name=tmp.name),
                text_area={'x': 60, 'y': 560, 'w': 1160, 'h': 120,
                           'align': 'left', 'color': '#FFFFFF'},
                logo_area=None,
                accent='', use_video_frame=True, darken_frame=True, draw_logo=True)
            data = CoverData(title='Podcast Folge 3', author='Host', number=3)
            self._assert_cover(
                OverlayCover(overlay).render(_synthetic_bg(), data, _test_config()))

    def test_overlay_can_disable_title_rendering(self):
        import tempfile
        from types import SimpleNamespace
        from unittest.mock import patch
        from PIL import Image
        from media_files.covers.templates.overlay import OverlayCover

        with tempfile.NamedTemporaryFile(suffix='.png', delete=False) as tmp:
            Image.new('RGBA', (1280, 720), (0, 0, 0, 0)).save(tmp.name)
            overlay = SimpleNamespace(
                image=SimpleNamespace(path=tmp.name, name=tmp.name),
                text_area={'x': 60, 'y': 80, 'w': 420, 'h': 220,
                           'align': 'left', 'color': '#FFFFFF'},
                logo_area=None,
                accent='', use_video_frame=True, darken_frame=False,
                draw_logo=False, draw_title=False)
            data = CoverData(title='Should not be drawn', author='Host', number=3)

            with patch('media_files.covers.renderer.draw_text_with_stroke') as mocked:
                self._assert_cover(
                    OverlayCover(overlay).render(
                        _synthetic_bg(), data, _test_config()))

            mocked.assert_not_called()

    def test_overlay_text_layout_uses_tall_regions(self):
        from types import SimpleNamespace
        from media_files.covers.templates.overlay import OverlayCover

        overlay = SimpleNamespace(text_area={})
        cover = OverlayCover(overlay)

        short_height, short_lines, short_size = cover._title_layout(120, True)
        tall_height, tall_lines, tall_size = cover._title_layout(420, True)

        self.assertGreater(tall_height, short_height)
        self.assertGreater(tall_lines, short_lines)
        self.assertGreater(tall_size, short_size)

    def test_overlay_text_block_fits_selected_region_height(self):
        from types import SimpleNamespace
        from media_files.covers.templates.overlay import OverlayCover

        image = Image.new('RGB', (1280, 720), (0, 0, 0))
        draw = ImageDraw.Draw(image)
        cover = OverlayCover(SimpleNamespace(text_area={}))
        title = ('Merseburg Report Grün ist Leben Nr. 2 2006 mit weiteren '
                 'Informationen')
        secondary = 'OK Merseburg'
        height = 220

        font, lines, line_step, sfont = cover._fit_text_block(
            draw, title, secondary, _test_config(), 420, height, 3)

        line_h = cover._line_height(draw, font, 3)
        block_h = line_h + max(0, len(lines) - 1) * line_step
        sbox = draw.textbbox((0, 0), secondary, font=sfont, stroke_width=3)
        block_h += 6 + (sbox[3] - sbox[1])

        self.assertLessEqual(block_h, height)

    def test_fit_text_keeps_long_words_inside_width(self):
        image = Image.new('RGB', (1280, 720), (0, 0, 0))
        draw = ImageDraw.Draw(image)

        font, lines = renderer.fit_text(
            draw,
            'Resilienzstrategien gleichstellungspolitischer Akteur*innen - '
            'Erfahrungen aus Ostachsen',
            str(DEFAULT_TITLE_FONT),
            max_width=420,
            max_height=384,
            max_size=112,
            min_size=18,
            max_lines=12)

        self.assertIn('Ostachsen', lines)
        self.assertLessEqual(len(lines), 12)
        for line in lines:
            self.assertLessEqual(renderer._text_size(draw, line, font)[0], 420)


    def test_fit_text_shrinks_instead_of_cutting_a_word(self):
        image = Image.new('RGB', (1280, 720), (0, 0, 0))
        draw = ImageDraw.Draw(image)
        title = 'Wie schützen wir studentische Selbstverwaltung?'
        font, lines = renderer.fit_text(
            draw, title, str(DEFAULT_TITLE_FONT), max_width=430, max_height=470,
            max_size=112, min_size=18, max_lines=12)
        self.assertEqual(' '.join(lines), title)          # every word whole

    def test_overlay_shrinks_instead_of_cutting_a_word(self):
        from types import SimpleNamespace
        from media_files.covers.templates.overlay import OverlayCover

        image = Image.new('RGB', (1280, 720), (0, 0, 0))
        draw = ImageDraw.Draw(image)
        cover = OverlayCover(SimpleNamespace(text_area={}))
        title = 'Wie schützen wir Forschung, Lehre und studentische Selbstverwaltung?'
        font, lines, _, _ = cover._fit_text_block(
            draw, title, 'Max Mustermann', _test_config(), 430, 470, 3)
        self.assertEqual(' '.join(lines), title)
        self.assertIn('Selbstverwaltung?', lines[-1])

    def test_long_compound_breaks_after_its_hyphen(self):
        image = Image.new('RGB', (1280, 720), (0, 0, 0))
        draw = ImageDraw.Draw(image)
        font, lines = renderer.fit_text(
            draw, 'Gedenkzeichen-Zeitgeschehen', str(DEFAULT_TITLE_FONT), max_width=430,
            max_height=470, max_size=112, min_size=18, max_lines=12)
        self.assertEqual(lines, ['Gedenkzeichen-', 'Zeitgeschehen'])
        self.assertGreater(font.size, 45)                # one line would need about 30

    def _title_top(self, valign, title='CaFe'):
        """y of the first title line drawn into a tall area."""
        import tempfile
        from types import SimpleNamespace
        from unittest.mock import patch
        from media_files.covers.templates.overlay import OverlayCover

        with tempfile.NamedTemporaryFile(suffix='.png', delete=False) as tmp:
            Image.new('RGBA', (1280, 720), (0, 0, 0, 0)).save(tmp.name)
        area = {'x': 60, 'y': 100, 'w': 500, 'h': 500, 'align': 'left', 'color': '#FFFFFF'}
        if valign:
            area['valign'] = valign
        overlay = SimpleNamespace(
            image=SimpleNamespace(path=tmp.name, name=tmp.name), text_area=area,
            logo_area=None, use_video_frame=True, darken_frame=False,
            draw_logo=False, draw_title=True)
        with patch('media_files.covers.renderer.draw_text_with_stroke') as mocked:
            OverlayCover(overlay).render(
                _synthetic_bg(), CoverData(title=title, author='Max Mustermann'), _test_config())
        call = mocked.call_args_list[0]
        font, stroke = call.args[3], call.kwargs['stroke_width']
        top = ImageDraw.Draw(Image.new('RGB', (1, 1))).textbbox(
            (0, 0), 'Ag', font=font, stroke_width=stroke)[1]
        return call.args[1][1] + top          # where the glyphs begin

    def test_short_title_sits_in_the_middle_of_the_area(self):
        self.assertEqual(self._title_top('top'), 100)
        middle, bottom = self._title_top(None), self._title_top('bottom')
        self.assertGreater(middle, 150)                  # not glued to the top
        self.assertGreater(bottom, middle)


    def _drawn(self, **overlay_fields):
        """Render with a transparent overlay; return the draw_text_with_stroke calls."""
        import tempfile
        from types import SimpleNamespace
        from unittest.mock import patch
        from media_files.covers.templates.overlay import OverlayCover

        with tempfile.NamedTemporaryFile(suffix='.png', delete=False) as tmp:
            Image.new('RGBA', (1280, 720), (0, 0, 0, 0)).save(tmp.name)
        fields = dict(
            image=SimpleNamespace(path=tmp.name, name=tmp.name),
            text_area={'x': 60, 'y': 480, 'w': 900, 'h': 200, 'align': 'left',
                       'color': '#FFFFFF'},
            logo_area=None, use_video_frame=True, darken_frame=False,
            draw_logo=False, draw_title=True)
        fields.update(overlay_fields)
        with patch('media_files.covers.renderer.draw_text_with_stroke') as mocked:
            OverlayCover(SimpleNamespace(**fields)).render(
                _synthetic_bg(), CoverData(title='Bunt und wild', author='Max Mustermann'),
                _test_config())
        return mocked.call_args_list

    def test_overlay_typography_of_its_own(self):
        from types import SimpleNamespace

        calls = self._drawn(
            title_font=SimpleNamespace(path=str(DEFAULT_BODY_FONT)), uppercase=True,
            text_outline=False, subtitle_color='#CF9A5E', title_max_size=40)
        title, author = calls[0], calls[-1]
        self.assertEqual(title.args[2], 'BUNT UND WILD')
        self.assertEqual(title.args[3].path, str(DEFAULT_BODY_FONT))
        self.assertLessEqual(title.args[3].size, 40)
        self.assertEqual(title.kwargs['stroke_width'], 0)
        self.assertEqual(author.kwargs['fill'], (207, 154, 94))

    def test_overlay_without_typography_keeps_the_old_look(self):
        calls = self._drawn()
        self.assertEqual(calls[0].args[2], 'Bunt und wild')
        self.assertEqual(calls[0].args[3].path, str(DEFAULT_TITLE_FONT))
        self.assertEqual(calls[0].kwargs['stroke_width'], 3)
        self.assertEqual(calls[-1].kwargs['fill'], (255, 255, 255))

    def test_overlay_subtitle_in_its_own_box(self):
        calls = self._drawn(text_area={
            'x': 60, 'y': 300, 'w': 900, 'h': 150, 'color': '#FFFFFF',
            'subtitle': {'x': 60, 'y': 600, 'w': 500, 'h': 60}})
        author = [c for c in calls if c.args[2] == 'Max Mustermann']
        self.assertEqual(len(author), 1)
        font = author[0].args[3]
        top = author[0].args[1][1] + font.getbbox('Max Mustermann')[1]
        self.assertGreaterEqual(top, 600)
        self.assertGreater(font.size, 25)
        title = [c for c in calls if c.args[2] != 'Max Mustermann']
        self.assertTrue(all(c.args[1][1] < 450 for c in title))

    def test_overlay_right_alignment(self):
        calls = self._drawn(text_area={'x': 60, 'y': 480, 'w': 900, 'h': 200,
                                       'align': 'right', 'color': '#FFFFFF'})
        self.assertGreater(calls[0].args[1][0], 300)     # pushed towards x + w


class ResolverTest(TestCase):
    """Template resolution with DB-backed CoverTemplate rules."""

    def setUp(self):
        self.config = _test_config()

    def test_series_resolves_journal(self):
        data = CoverData(title='Rudi Ra Teil 3', number=3,
                         series='Rudi Ra', episode_marker='Teil', episode_part=3)
        template, theme = resolve_template(data, self.config)
        self.assertIsInstance(template, JournalCover)
        self.assertEqual(theme, {})

    def test_category_resolves_via_config(self):
        data = CoverData(title='Teaser', category='Trailer', number=1)
        template, _ = resolve_template(data, self.config)
        self.assertIsInstance(template, TrailerCover)

    def test_default_is_base(self):
        data = CoverData(title='Etwas', category='Heimatdoku', number=2)
        template, _ = resolve_template(data, self.config)
        self.assertIsInstance(template, BaseCover)

    def test_db_rule_overrides_with_theme(self):
        from media_files.models import CoverTemplate
        CoverTemplate.objects.create(
            name='Politik als Trailer', scope='category', match_pattern='Politisch',
            template='trailer', theme={'accent': '#FFD400'}, priority=10)
        data = CoverData(title='Demo', category='Politisch orientiert', number=7)
        template, theme = resolve_template(data, self.config)
        self.assertIsInstance(template, TrailerCover)
        self.assertEqual(theme, {'accent': '#FFD400'})

    def test_db_rule_priority(self):
        from media_files.models import CoverTemplate
        CoverTemplate.objects.create(
            name='low', scope='category', match_pattern='Heimat',
            template='trailer', priority=50)
        CoverTemplate.objects.create(
            name='high', scope='category', match_pattern='Heimat',
            template='journal', priority=10)
        data = CoverData(title='Doku', category='Heimatdoku', number=9)
        template, _ = resolve_template(data, self.config)
        self.assertIsInstance(template, JournalCover)

    def test_inactive_rule_ignored(self):
        from media_files.models import CoverTemplate
        CoverTemplate.objects.create(
            name='off', scope='category', match_pattern='Heimat',
            template='trailer', priority=1, is_active=False)
        data = CoverData(title='Doku', category='Heimatdoku', number=11)
        template, _ = resolve_template(data, self.config)
        self.assertIsInstance(template, BaseCover)

    def test_invalid_regex_is_skipped(self):
        from media_files.models import CoverTemplate
        CoverTemplate.objects.create(
            name='bad', scope='category', match_pattern='[unclosed',
            template='trailer', priority=1)
        data = CoverData(title='Doku', category='Heimatdoku', number=13)
        template, _ = resolve_template(data, self.config)
        self.assertIsInstance(template, BaseCover)


class OverlayRuleTest(TestCase):
    """Overlay-pool rule matching and pool listing."""

    def test_rule_matches_title_and_lists_pool(self):
        import tempfile
        from PIL import Image
        from media_files.models import CoverOverlay, CoverOverlayRule
        from media_files.covers.resolver import resolve_overlay_rule, overlays_for_rule

        with tempfile.NamedTemporaryFile(suffix='.png', delete=False) as tmp:
            Image.new('RGBA', (8, 8), (0, 0, 0, 0)).save(tmp.name)
            CoverOverlay.objects.create(name='A', pool='podcast', image=tmp.name)
        rule = CoverOverlayRule.objects.create(
            name='Podcasts', scope='series', match_pattern='Podcast',
            pool='podcast', selection_mode='all', priority=5)

        match = resolve_overlay_rule(CoverData(title='Mein Podcast', number=1))
        self.assertEqual(match.pk, rule.pk)
        self.assertEqual(match.selection_mode, 'all')
        self.assertEqual(len(overlays_for_rule(rule)), 1)

    def test_explicit_overlays_override_pool(self):
        import tempfile
        from PIL import Image
        from media_files.models import CoverOverlay, CoverOverlayRule
        from media_files.covers.resolver import overlays_for_rule

        def mk(name, pool):
            with tempfile.NamedTemporaryFile(suffix='.png', delete=False) as tmp:
                Image.new('RGBA', (8, 8), (0, 0, 0, 0)).save(tmp.name)
                return CoverOverlay.objects.create(name=name, pool=pool, image=tmp.name)

        a, b, c = mk('A', 'big'), mk('B', 'big'), mk('C', 'big')
        rule = CoverOverlayRule.objects.create(
            name='Subset', scope='channel', pool='big', selection_mode='all')
        rule.overlays.set([a, c])  # explicit subset

        chosen = overlays_for_rule(rule)
        self.assertEqual({o.pk for o in chosen}, {a.pk, c.pk})

    def test_no_match_returns_none(self):
        from media_files.covers.resolver import resolve_overlay_rule
        self.assertIsNone(resolve_overlay_rule(CoverData(title='Nichts', number=1)))


class HandoffTest(TestCase):
    """generate_cover output location and force_single behavior (export hook)."""

    def _setup(self, mode):
        import os
        import tempfile
        from PIL import Image
        from media_files.models import (
            CoverOverlay, CoverOverlayRule, StorageLocation, VideoFile)

        from django.conf import settings

        out = tempfile.mkdtemp(prefix='handoff_')
        # FileField.path must resolve inside MEDIA_ROOT, so store the overlay
        # image there (the output dir can be anywhere).
        overlays_dir = os.path.join(settings.MEDIA_ROOT, 'cover_overlays')
        os.makedirs(overlays_dir, exist_ok=True)
        ov_rel = 'cover_overlays/handoff_test.png'
        Image.new('RGBA', (8, 8), (0, 0, 0, 0)).save(
            os.path.join(settings.MEDIA_ROOT, ov_rel))
        overlay = CoverOverlay.objects.create(name='A', pool='p', image=ov_rel)
        rule = CoverOverlayRule.objects.create(
            name='r', scope='channel', pool='p', selection_mode=mode)
        rule.overlays.set([overlay])
        storage = StorageLocation.objects.create(
            name='S', storage_type='CUSTOM', path=out)
        vf = VideoFile.objects.create(
            number=99001, filename='v.mp4', storage_location=storage,
            file_path='v.mp4', is_available=True)
        return out, vf

    def test_force_single_writes_canonical_even_for_all_rule(self):
        import os
        from unittest.mock import patch
        from PIL import Image
        from media_files.covers import service

        out, vf = self._setup('all')
        with patch.object(service.frames, 'extract_background',
                          return_value=Image.new('RGB', (1280, 720), (20, 20, 20))):
            path = service.generate_cover(
                vf, config=_test_config(output_dir=out), force_single=True)

        self.assertTrue(path.endswith('99001_cover.jpg'))
        self.assertTrue(os.path.isfile(os.path.join(out, '99001_cover.jpg')))
        vf.refresh_from_db()
        self.assertEqual(vf.thumbnail, path)

    def test_all_mode_without_force_single_makes_candidates_only(self):
        import os
        from unittest.mock import patch
        from PIL import Image
        from media_files.covers import service

        out, vf = self._setup('all')
        with patch.object(service.frames, 'extract_frames',
                          return_value=[Image.new('RGB', (1280, 720), (20, 20, 20))]):
            service.generate_cover_candidates(vf, config=_test_config(output_dir=out))

        # No canonical cover; variants live under candidates/.
        self.assertFalse(os.path.isfile(os.path.join(out, '99001_cover.jpg')))
        self.assertTrue(os.path.isfile(
            os.path.join(out, 'candidates', '99001', 'v1.jpg')))

    def test_candidates_fall_back_to_code_template_without_rule(self):
        import os
        import tempfile
        from unittest.mock import patch
        from PIL import Image
        from media_files.models import StorageLocation, VideoFile
        from media_files.covers import service
        from media_files.covers.storage import load_manifest

        out = tempfile.mkdtemp(prefix='fallback_')
        storage = StorageLocation.objects.create(
            name='S2', storage_type='CUSTOM', path=out)
        vf = VideoFile.objects.create(
            number=99002, filename='v.mp4', storage_location=storage,
            file_path='v.mp4', is_available=True)
        # No CoverOverlayRule exists -> code-template fallback candidate.
        with patch.object(service.frames, 'extract_frames',
                          return_value=[Image.new('RGB', (1280, 720), (20, 20, 20))]):
            sheet = service.generate_cover_candidates(
                vf, config=_test_config(output_dir=out))

        self.assertIsNotNone(sheet)
        self.assertTrue(os.path.isfile(
            os.path.join(out, 'candidates', '99002', 'v1.jpg')))
        self.assertTrue(load_manifest(99002, out)['1'].startswith('Standard'))


class GetCoverConfigTest(TestCase):
    """Loading CoverConfig from the MediaFilesConfig singleton."""

    def test_reflects_singleton_fields(self):
        from media_files.models import MediaFilesConfig
        cfg = MediaFilesConfig.get_config()
        cfg.cover_enabled = True
        cfg.cover_output_dir = '/tmp/covers-test'
        cfg.cover_category_colors = {'Foo': '#010203'}
        cfg.cover_template_rules = {'Foo': 'journal'}
        cfg.save()

        resolved = get_cover_config()
        self.assertTrue(resolved.enabled)
        self.assertEqual(resolved.output_dir, '/tmp/covers-test')
        self.assertEqual(resolved.accent_for_category('Foo'), '#010203')
        self.assertEqual(resolved.template_for_category('Foo'), 'journal')

    def test_output_dir_from_storage_with_subdir(self):
        from media_files.models import MediaFilesConfig, StorageLocation
        storage = StorageLocation.objects.create(
            name='Cover Store', storage_type='CUSTOM', path='/mnt/store')
        cfg = MediaFilesConfig.get_config()
        cfg.cover_output_storage = storage
        cfg.cover_output_subdir = 'covers'
        cfg.cover_output_dir = '/should/be/ignored'
        cfg.save()

        # Storage selection wins over the manual path.
        self.assertEqual(get_cover_config().output_dir, '/mnt/store/covers')


class CoverLogoTest(TestCase):
    """A cover carries the logo of its own installation or none at all."""

    def setUp(self):
        import tempfile
        from pathlib import Path
        from media_files.models import MediaFilesConfig
        from registration.models import OrganizationConfig

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        overridden = override_settings(
            MEDIA_ROOT=str(self.tmp / 'media'),
            BRANDING_STATIC_DIR=str(self.tmp / 'branding'))
        overridden.enable()
        self.addCleanup(overridden.disable)
        self.cfg = MediaFilesConfig.get_config()
        self.org = OrganizationConfig.get_config()

    def _png(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.new('RGBA', (300, 100), (255, 0, 0, 255)).save(path)
        return str(path)

    def _organisation_logo(self, name):
        path = self._png(self.tmp / 'media' / 'logo_large.png')
        if not name.endswith('.png'):
            path = str(self.tmp / 'media' / name)
            with open(path, 'w') as svg:
                svg.write('<svg/>')
        type(self.org).objects.filter(pk=self.org.pk).update(logo_large=name)
        return path

    def test_no_logo_configured_means_no_logo(self):
        self.assertEqual(get_cover_config().logo_path, '')

    def test_server_logo_is_the_last_choice(self):
        branding = self._png(self.tmp / 'branding' / 'img' / 'logo.png')
        self.assertEqual(get_cover_config().logo_path, branding)
        organisation = self._organisation_logo('logo_large.png')
        self.assertEqual(get_cover_config().logo_path, organisation)
        manual = self._png(self.tmp / 'manual.png')
        self.cfg.cover_logo_path = manual
        self.cfg.save()
        self.assertEqual(get_cover_config().logo_path, manual)
        uploaded = self._png(self.tmp / 'media' / 'uploaded.png')
        self.cfg.cover_logo = 'uploaded.png'
        self.cfg.save()
        self.assertEqual(get_cover_config().logo_path, uploaded)

    def test_svg_and_missing_files_are_skipped(self):
        branding = self._png(self.tmp / 'branding' / 'img' / 'logo.png')
        self._organisation_logo('logo_large.svg')
        self.cfg.cover_logo_path = '/does/not/exist.png'
        self.cfg.save()
        self.assertEqual(get_cover_config().logo_path, branding)

    def test_drawing_without_a_logo_leaves_the_picture_alone(self):
        image = _synthetic_bg()
        self.assertIs(renderer.paste_logo(image, ''), image)
        self.assertIs(renderer.paste_logo_at(image, '', 10, 10, 100), image)
