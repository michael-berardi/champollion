"""Book export: reference-number parsing, typesetting decisions, EPUB structure, optional PDF."""
import base64
import contextlib
import hashlib
import importlib.util
import io
import json
import os
import re
import sys
import tempfile
import unittest
from unittest import mock
import zipfile
from pathlib import Path
from unittest.mock import patch
from xml.dom import minidom

sys.dont_write_bytecode = True

from champollion.cli import main
from champollion.export.build import export_book, export_pdf
from champollion.export.epub import build_epub
from champollion.export.model import available_editions, load_book
from champollion.export.pdf import find_chrome
from champollion.export.refs import parse_body
from champollion.export.typeset import (Options, Theme, dek_ok, human_date, is_flow, is_poem_title, is_prose, prepare, print_html,
                                        _toc_markup, convert_mdc, render_blocks, smarten, split_label, tidy_title, unit_titles)
from champollion.findings import ChampollionError

WORK = """---
slug: demo-work
title: "The Demo of Tests"
author: Anon Author
tradition: greek
language: grc
genre: dialogue
period: c. 400 BCE
source_url: "https://github.com/PerseusDL/canonical-greekLit/blob/master/demo.xml"
musean_translator: Mouseia
musean_note: "A complete test edition."
as_of: 2026-10-14
unknowns: none known
---

## Original

### Stephanus 17a

Ἀνδρες Ἀθηναῖοι, τὸ μὲν ἐγώ.

### Stephanus 17b

ἔτι τοῦτο λέγω καὶ τὰ ἄλλα.

## Mouseia translation

### Stephanus 17a

"Men of Athens," he said, "it's true -- isn't it?" Wait...

### Stephanus 17b

And so it goes on, 'tis said.
"""

CHAPTERS = """---
slug: chaptered
title: "A Chaptered Work"
author: Someone
tradition: european
language: fr
as_of: 2026-10-14
---

## Original

### Chapter I

Premier chapitre en français, assez long pour compter comme un paragraphe.

### Chapter II

Second chapitre.

## Mouseia translation

### Chapter I

How the First Chapter Was Written, and Why It Was Short

The first chapter in English, long enough to count as running prose for the layout rules in this test, so that it is clearly past the one hundred and twenty character mark.

### Chapter II

The second chapter.
"""


def write(directory, name, text):
    path = Path(directory) / name
    path.write_text(text, "utf-8")
    return str(path)


class RefsCase(unittest.TestCase):
    def test_numbers_become_margin_references(self):
        blocks = parse_body("1.1 First passage\n\n1.2 Second passage")
        self.assertEqual([b.lines[0].lead for b in blocks], ["1.1", "1.2"])
        self.assertEqual(blocks[0].lines[0].plain(), "First passage")

    def test_papyrus_lines_and_rubrics(self):
        blocks = parse_body("(7.7) * rubric line\n(7.8) plain line")
        self.assertEqual([(l.lead, l.rubric) for l in blocks[0].lines], [("7.7", True), ("7.8", False)])

    def test_gita_verse_numbers_close_the_verse(self):
        blocks = parse_body("धर्मक्षेत्रे ॥१२- ७॥", original=True)
        self.assertEqual(blocks[0].lines[0].lead, "12.7")
        self.assertTrue(blocks[0].lines[0].plain().endswith("॥"))

    def test_inline_notes_and_stephanus_marks(self):
        segments = parse_body("Word.[11] more [17b] text")[0].lines[0].segments
        self.assertEqual([(s.note, s.ref) for s in segments if s.note or s.ref], [("11", ""), ("", "17b")])

    def test_bekker_markers_flow_as_one_paragraph(self):
        block = parse_body("[Bekker 1447a line 8]\nLet us speak.\n[Bekker 1447a line 10]\nof the art.")[0]
        self.assertEqual(len(block.lines), 1)
        self.assertEqual([s.ref for s in block.lines[0].segments if s.ref], ["1447a8", "10"])

    def test_years_are_not_reference_numbers(self):
        self.assertEqual(parse_body("1492\nColumbus sailed")[0].lines[0].lead, "")


class TypesetCase(unittest.TestCase):
    def test_perseus_sources_credit_the_project_trustees_not_the_library(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = write(tmp, "work.md", WORK)
            html = print_html(load_book(work, "musean"), Options())
            self.assertIn("Original text from the Perseus Project, Trustees of Tufts University.", html)
            self.assertNotIn("Perseus Digital Library", html)

    def test_smart_quotes_apostrophes_and_ellipses(self):
        self.assertEqual(smarten('"It\'s," he said... \'tis'), "“It’s,” he said… ‘tis")

    def test_unit_labels_split_into_kicker_and_title(self):
        self.assertEqual(split_label("Chapter 1 — Initial Assessments", 0, "Chapter"), ("Chapter 1", "Initial Assessments"))
        self.assertEqual(split_label("Book 1 學而篇第一", 0, "Book"), ("Book 1", "學而篇第一"))
        self.assertEqual(split_label("12", 11, "Chapter"), ("Chapter 12", ""))
        self.assertEqual(split_label("The Flight", 0, "Part"), ("", "The Flight"))

    def test_reference_divided_works_carry_numbers_in_the_margin(self):
        with tempfile.TemporaryDirectory() as tmp:
            book = prepare(load_book(write(tmp, "demo-work.md", WORK), "musean"))
            self.assertTrue(book.ref_mode and is_flow(book))
            self.assertEqual([u.blocks[0].lines[0].lead for u in book.units], ["17a", "17b"])
            html = print_html(book, Options())
            self.assertNotIn('class="opener', html)      # no heading per Stephanus page
            self.assertNotIn('class="front toc"', html)  # and no contents of 125 page numbers
            self.assertIn("“Men of Athens,”", html)
            # numbered text keeps the same visual centring as unnumbered text: the number gutter comes out of the page margins
            self.assertIn("@page body{margin:.95in .79in .98in .33in}", html)
            self.assertNotIn("half-title", html)

    def test_folio_restarts_at_one_and_contents_follow(self):
        with tempfile.TemporaryDirectory() as tmp:
            book = prepare(load_book(write(tmp, "demo-work.md", WORK), "musean"))
            plain = print_html(book, Options())
            self.assertNotIn("@counter-style folio", plain)
            shifted = print_html(book, Options(folio_offset=4, folio_pages=20))
            self.assertIn("@counter-style folio{system:fixed 5;symbols:\"1\" \"2\"", shifted)
            self.assertIn("content:counter(page,folio)", shifted)

    def test_right_to_left_reference_books_mirror_the_gutter(self):
        with tempfile.TemporaryDirectory() as tmp:
            book = prepare(load_book(write(tmp, "demo-work.md", WORK.replace("language: grc", "language: ar")), "original"))
            self.assertEqual(book.language, "ar")
            html = print_html(book, Options())
            self.assertIn("@page body{margin:.95in .33in .98in .79in}", html)
            self.assertNotIn("@page body{margin:.95in .79in .98in .33in}", html)

    def test_subtitle_lines_and_contents(self):
        with tempfile.TemporaryDirectory() as tmp:
            book = load_book(write(tmp, "chaptered.md", CHAPTERS), "musean")
            first = book.units[0].blocks
            self.assertTrue(dek_ok(first[0].lines[0], first + first))
            html = print_html(book, Options(unit_noun="Chapter"))
            self.assertIn('class="front toc"', html)
            self.assertIn("Contents", html)

    def test_toc_solid_leaders_preserve_flex_layout_and_folios(self):
        with tempfile.TemporaryDirectory() as tmp:
            book = load_book(write(tmp, "chaptered.md", CHAPTERS), "musean")
            placeholder = print_html(book, Options())
            numbered = print_html(book, Options(toc_pages={0: 6, 1: 12}, folio_offset=4))
            self.assertIn('.toc-rows .dots{flex:1 1 .2in;border-bottom:.8pt solid #b9ad94;'
                          'transform:translateY(-.03in);min-width:.2in}', numbered)
            self.assertIn('.toc-rows.dense .dots{min-width:.08in;flex-basis:.08in}', numbered)
            self.assertNotRegex(numbered, r'border[^;{}]*\bdotted\b')
            for i, folio in enumerate((2, 8)):
                self.assertIn(f'<span class="dots"></span><a class="n" href="#u{i}">{folio}</a>', numbered)
                self.assertIn(f'<span class="dots"></span><a class="n" href="#u{i}">000</a>', placeholder)

    def test_toc_dense_rows_and_grid_keep_their_distinct_markup(self):
        with tempfile.TemporaryDirectory() as tmp:
            book = load_book(write(tmp, "chaptered.md", CHAPTERS), "musean")
            titles = [(f"Chapter {i}", f"A long title & {i}") for i in range(51)]
            rows = _toc_markup(book, Options(toc_pages={0: 7}, folio_offset=4), titles)
            self.assertIn('<ol class="toc-rows two dense">', rows)
            self.assertEqual(rows.count('<span class="dots"></span>'), 51)
            self.assertIn('A long title &amp;\u00a00', rows)
            self.assertIn('<a class="n" href="#u0">3</a>', rows)
            self.assertIn('<a class="n" href="#u1"></a>', rows)
            grid = _toc_markup(book, Options(), [(f"Chapter {i}", "") for i in range(51)])
            self.assertIn('<ol class="toc-grid">', grid)
            self.assertNotIn('class="dots"', grid)
            self.assertIn('<span class="g">0</span><span class="n">000</span>', grid)


RUN_ON = """---
slug: run-on
title: "Run On"
author: Plato
tradition: greek
language: grc
musean_translator: Mouseia
as_of: 2026-10-14
---

## Original

### Stephanus 17a

ἀρχή.

### Stephanus 17b

τέλος.

### Stephanus 17c

ἔτι.

## Mouseia translation

### Stephanus 17a

I shall defend myself against the earlier

### Stephanus 17b

accusers first. That is fair.

### Stephanus 17c

Next the later ones.
"""


class LayoutCase(unittest.TestCase):
    def test_dashes(self):
        self.assertEqual(smarten("true -- isn't it"), "true\u00a0\u2014 isn\u2019t it")
        self.assertEqual(smarten("so--then"), "so\u2014then")
        self.assertEqual(smarten("a --- b"), "a --- b")

    def test_a_division_that_starts_mid_sentence_runs_on_with_its_number_in_the_margin(self):
        with tempfile.TemporaryDirectory() as tmp:
            book = prepare(load_book(write(tmp, "run-on.md", RUN_ON), "musean"))
            first = book.units[0].blocks[0].lines[0]
            self.assertEqual([s.margin for s in first.segments if s.margin], ["17b"])
            self.assertEqual(book.units[1].blocks, [])
            self.assertEqual(book.units[2].blocks[0].lines[0].lead, "17c")   # a new sentence keeps its own paragraph
            html = print_html(book, Options())
            self.assertIn('earlier <span class="ref run">17b</span>accusers first.', html)

    def test_long_lines_are_paragraphs_and_short_lines_are_verse(self):
        long = "A sentence long enough to be prose rather than verse, running on well past any line of poetry. " * 2
        prose = parse_body(f"{long}\n{long}")[0]
        verse = parse_body("Sing, goddess, the wrath\nof Peleus' son Achilles\nthat brought ten thousand sorrows")[0]
        self.assertTrue(is_prose(prose))
        self.assertFalse(is_prose(verse))
        html = render_blocks([prose], "en", Options())
        self.assertEqual(html.count('<p class="prose para'), 2)
        self.assertIn('prose para cont', html)

    def test_anthology_poem_titles(self):
        block = parse_body("Wang Wei \u2014 Clear Creek\nWhenever I enter Yellow Flower River,\nI follow the Clear Creek's waters.")[0]
        self.assertTrue(is_poem_title(block))
        self.assertIn('<span class="ln poem-title">Wang Wei', render_blocks([block], "en", Options()))
        self.assertFalse(is_poem_title(parse_body("Smintheus \u2014 if ever I roofed a temple,\nor burned the thighs\nof bulls")[0]))

    def test_hieroglyph_runs_can_break(self):
        html = render_blocks(parse_body("(1.1) \U00013337\U000130ED\U00013324 [\u2bd1]", original=True, language="egy"), "egy", Options())
        self.assertIn("\U00013337<wbr/>\U000130ED<wbr/>\U00013324", html)

    def test_english_headings_for_titles_in_the_source_script(self):
        work = CHAPTERS.replace("### Chapter I\n\nHow", "### Chapter 1 學而篇第一\n\nHow").replace("language: fr", "language: lzh")
        with tempfile.TemporaryDirectory() as tmp:
            book = load_book(write(tmp, "chaptered.md", work), "musean")
            self.assertEqual(unit_titles(book, Options(unit_noun="Chapter"))[0], ("", "Chapter 1"))
            html = print_html(book, Options(unit_noun="Chapter"))
            self.assertIn('<p class="src-title" lang="lzh">學而篇第一</p>', html)
            original = load_book(write(tmp, "chaptered.md", work), "original")
            self.assertNotIn('class="src-title"', print_html(original, Options(unit_noun="Chapter")))

    def test_stray_numbers_stay_in_the_text(self):
        body = "\n\n".join(["Plain paragraph of running prose."] * 30 + ["90  = 29,886", "80  = 23,638"])
        work = CHAPTERS.replace("Premier chapitre en français, assez long pour compter comme un paragraphe.", body)
        with tempfile.TemporaryDirectory() as tmp:
            book = prepare(load_book(write(tmp, "chaptered.md", work), "original"))
            lines = [l for u in book.units for b in u.blocks for l in b.lines]
            self.assertFalse(any(l.lead for l in lines))
            self.assertIn("90 = 29,886", [l.plain() for l in lines])

    def test_mostly_short_divisions_run_on(self):
        units = "".join(f"### Year {1550 + i}\n\n{'Short entry. ' * 5}\n\n" for i in range(8)) + "### Year 1600\n\n" + "Long entry. " * 1200
        work = CHAPTERS.split("## Original")[0] + "## Original\n\n" + units
        with tempfile.TemporaryDirectory() as tmp:
            self.assertTrue(is_flow(load_book(write(tmp, "chaptered.md", work), "original")))

    def test_title_case_small_words_and_repeated_headings(self):
        work = CHAPTERS.replace("### Chapter I\n\nHow the First", "### Chapter 1 — The Early Trade Of Latium And Etruria\n\nCHAPTER I\n\nTHE EARLY TRADE OF LATIUM AND ETRURIA\n\nHow the First")
        with tempfile.TemporaryDirectory() as tmp:
            book = prepare(load_book(write(tmp, "chaptered.md", work), "musean"))
            self.assertEqual(unit_titles(book, Options(unit_noun="Chapter"))[0], ("Chapter 1", "The Early Trade of Latium and Etruria"))
            self.assertTrue(book.units[0].blocks[0].lines[0].plain().startswith("How the First"))
        self.assertEqual(tidy_title(book, "Book One \u00b7 On Absorption"), "Book One \u00b7 On Absorption")

    def test_manuel_de_codage_becomes_standard_transliteration(self):
        work = CHAPTERS.replace("language: fr", "language: egy").replace(
            "Premier chapitre en français, assez long pour compter comme un paragraphe.", "i.wsx nmt m iwnw\nn ir.i isft Dd-mdw in N")
        with tempfile.TemporaryDirectory() as tmp:
            book = load_book(write(tmp, "chaptered.md", work), "original")
            self.assertTrue(convert_mdc(book))
            self.assertEqual([l.plain() for l in book.units[0].blocks[0].lines], ["j.ws\u1e2b nmt m jwnw", "n jr.j jsft \u1e0fd-mdw jn N"])
            self.assertFalse(convert_mdc(book))  # already standard letters: left alone

    def test_parenthetical_titles_become_subtitles(self):
        work = CHAPTERS.replace("### Chapter I\n\nHow", "### Chapter 1 (Mahabharata 3.293)\n\nHow")
        with tempfile.TemporaryDirectory() as tmp:
            book = load_book(write(tmp, "chaptered.md", work), "musean")
            self.assertEqual(unit_titles(book, Options(unit_noun="Chapter"))[0], ("", "Chapter 1"))
            self.assertIn('<p class="src-title">Mahabharata 3.293</p>', print_html(book, Options(unit_noun="Chapter")))

    def test_human_dates(self):
        self.assertEqual(human_date("2026-09-17"), "17 September 2026")
        self.assertEqual(human_date("c. 1600"), "c. 1600")


class EpubCase(unittest.TestCase):
    def test_epub_package_is_well_formed(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = write(tmp, "chaptered.md", CHAPTERS)
            out = Path(tmp) / "book.epub"
            info = build_epub(load_book(work, "musean"), Options(publisher="Test Press", unit_noun="Chapter"), str(out))
            self.assertGreater(info["bytes"], 1000)
            with zipfile.ZipFile(out) as z:
                names = z.namelist()
                self.assertEqual(names[0], "mimetype")
                self.assertEqual(z.getinfo("mimetype").compress_type, zipfile.ZIP_STORED)
                self.assertEqual(z.read("mimetype"), b"application/epub+zip")
                for name in names:
                    if name.endswith((".xhtml", ".opf", ".ncx", ".xml")):
                        minidom.parseString(z.read(name))
                opf = z.read("OEBPS/content.opf").decode()
                self.assertIn("<dc:title>A Chaptered Work — Musean Translation</dc:title>", opf)
                self.assertIn("<dc:publisher>Test Press</dc:publisher>", opf)
                self.assertIn('properties="nav"', opf)
                nav = z.read("OEBPS/nav.xhtml").decode()
                self.assertIn("Chapter I", nav)

    def test_same_input_gives_identical_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = write(tmp, "chaptered.md", CHAPTERS)
            for name in ("a.epub", "b.epub"):
                build_epub(load_book(work, "original"), Options(), str(Path(tmp) / name))
            self.assertEqual((Path(tmp) / "a.epub").read_bytes(), (Path(tmp) / "b.epub").read_bytes())

    @unittest.skipUnless(importlib.util.find_spec("fontTools"), "fonttools not installed (needed to re-save WOFF fonts)")
    def test_embedded_font_is_byte_stable_across_builds(self):
        # fontTools stamps head.modified with the clock on every save; a font converted at another
        # second must still produce identical bytes, and keep the source timestamp.
        import time
        from fontTools.fontBuilder import FontBuilder
        from fontTools.pens.ttGlyphPen import TTGlyphPen
        from fontTools.ttLib import TTFont
        from champollion.export.build import convert_font
        with tempfile.TemporaryDirectory() as tmp:
            pen = TTGlyphPen(None)
            pen.moveTo((0, 0)); pen.lineTo((0, 500)); pen.lineTo((500, 0)); pen.closePath()
            glyph = pen.glyph()
            fb = FontBuilder(1000, isTTF=True)
            fb.setupGlyphOrder([".notdef", "A"])
            fb.setupCharacterMap({65: "A"})
            fb.setupGlyf({".notdef": glyph, "A": glyph})
            fb.setupHorizontalMetrics({".notdef": (500, 0), "A": (500, 0)})
            fb.setupHorizontalHeader(ascent=800, descent=-200)
            fb.setupNameTable({"familyName": "Synthetic", "styleName": "Regular"})
            fb.setupOS2(); fb.setupPost()
            fb.setupHead(unitsPerEm=1000, created=3700000000, modified=3700000000)
            ttf = str(Path(tmp) / "synthetic.ttf")
            fb.save(ttf)
            # convert_font only re-saves WOFF/WOFF2 (TTF/OTF pass through), so the input must be a WOFF.
            woff = Path(tmp) / "synthetic.woff"
            font = TTFont(ttf, recalcTimestamp=False)
            font.flavor = "woff"
            font.save(str(woff))
            src = str(woff)
            first = convert_font(src)[1]
            time.sleep(1.1)
            second = convert_font(src)[1]
            self.assertEqual(first, second)
            self.assertEqual(TTFont(io.BytesIO(first), recalcTimestamp=False)["head"].modified, 3700000000)


    def test_epub_output_ignores_the_clock_and_source_date_epoch(self):
        # The exporter reads no clock: a SOURCE_DATE_EPOCH far from now must not change its bytes.
        import os
        with tempfile.TemporaryDirectory() as tmp:
            work = write(tmp, "chaptered.md", CHAPTERS)
            outputs = []
            for name, epoch in (("a.epub", None), ("b.epub", "1000000000")):
                saved = os.environ.get("SOURCE_DATE_EPOCH")
                try:
                    if epoch is None:
                        os.environ.pop("SOURCE_DATE_EPOCH", None)
                    else:
                        os.environ["SOURCE_DATE_EPOCH"] = epoch
                    build_epub(load_book(work, "original"), Options(), str(Path(tmp) / name))
                finally:
                    if saved is None:
                        os.environ.pop("SOURCE_DATE_EPOCH", None)
                    else:
                        os.environ["SOURCE_DATE_EPOCH"] = saved
                outputs.append((Path(tmp) / name).read_bytes())
            self.assertEqual(outputs[0], outputs[1])

def _woff2_available():
    try:
        from fontTools.ttLib.woff2 import haveBrotli
        return haveBrotli
    except ImportError:
        return False


class OptionalEngineTests(unittest.TestCase):
    def test_woff2_uses_fonttools_backend_capability(self):
        # Exercise the dependency gate independently of installed optional engines.
        import builtins
        import types
        from champollion.export.build import convert_font

        real_import = builtins.__import__
        for available in (True, False):
            def fake_import(name, *args, **kwargs):
                if name == "fontTools.ttLib":
                    font = mock.Mock()
                    font.__contains__ = mock.Mock(return_value=False)
                    return types.SimpleNamespace(TTFont=lambda *a, **kw: font)
                if name == "fontTools.ttLib.woff2":
                    return types.SimpleNamespace(haveBrotli=available)
                return real_import(name, *args, **kwargs)

            with self.subTest(backend=available), mock.patch("builtins.__import__", side_effect=fake_import):
                if not available:
                    with self.assertRaises(ChampollionError) as caught:
                        convert_font("synthetic.woff2")
                    self.assertEqual(caught.exception.cause, "ENGINE-MISSING")
                else:
                    self.assertEqual(convert_font("synthetic.woff2")[0], "synthetic.ttf")

    @unittest.skipUnless(importlib.util.find_spec("fontTools"), "fonttools not installed")
    def test_cff2_converts_to_otf_name(self):
        from champollion.export.build import convert_font
        font = mock.MagicMock()
        font.__contains__.side_effect = lambda name: name == "CFF2"
        with mock.patch("fontTools.ttLib.TTFont", return_value=font):
            self.assertEqual(convert_font("synthetic.woff")[0], "synthetic.otf")

    @unittest.skipUnless(importlib.util.find_spec("fontTools"), "fonttools not installed")
    def test_decode_failure_reports_engine_failure(self):
        from champollion.export.build import convert_font
        with mock.patch("fontTools.ttLib.TTFont", side_effect=RuntimeError("bad compressed stream")):
            with self.assertRaises(ChampollionError) as caught:
                convert_font("broken.woff")
            self.assertEqual(caught.exception.cause, "ENGINE-FAILED")
            self.assertIn("bad compressed stream", str(caught.exception))

    @unittest.skipUnless(importlib.util.find_spec("fontTools"), "fonttools not installed")
    def test_bad_font_reports_engine_failure(self):
        from champollion.export.build import convert_font
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "broken.woff"
            path.write_bytes(b"not a font")
            with self.assertRaises(ChampollionError) as caught:
                convert_font(str(path))
            self.assertEqual(caught.exception.cause, "ENGINE-FAILED")
            self.assertIn("broken.woff", str(caught.exception))

    # Engine-dependent tests skip when an optional engine is absent.
    @unittest.skipUnless(_woff2_available(), "fonttools WOFF2 backend not installed")
    def test_woff2_font_converts_with_fonttools_and_brotli(self):
        from fontTools.fontBuilder import FontBuilder
        from fontTools.pens.ttGlyphPen import TTGlyphPen
        from fontTools.ttLib import TTFont
        from champollion.export.build import convert_font
        with tempfile.TemporaryDirectory() as tmp:
            pen = TTGlyphPen(None)
            pen.moveTo((0, 0)); pen.lineTo((0, 500)); pen.lineTo((500, 0)); pen.closePath()
            glyph = pen.glyph()
            fb = FontBuilder(1000, isTTF=True)
            fb.setupGlyphOrder([".notdef", "A"])
            fb.setupCharacterMap({65: "A"})
            fb.setupGlyf({".notdef": glyph, "A": glyph})
            fb.setupHorizontalMetrics({".notdef": (500, 0), "A": (500, 0)})
            fb.setupHorizontalHeader(ascent=800, descent=-200)
            fb.setupNameTable({"familyName": "Synthetic", "styleName": "Regular"})
            fb.setupOS2(); fb.setupPost()
            fb.setupHead(unitsPerEm=1000, created=3700000000, modified=3700000000)
            ttf = str(Path(tmp) / "synthetic.ttf")
            fb.save(ttf)
            woff2 = Path(tmp) / "synthetic.woff2"
            font = TTFont(ttf, recalcTimestamp=False)
            font.flavor = "woff2"
            font.save(str(woff2))
            name, data = convert_font(str(woff2))
            self.assertEqual(name, "synthetic.ttf")
            self.assertEqual(TTFont(io.BytesIO(data), recalcTimestamp=False)["head"].modified, 3700000000)

    @unittest.skipUnless(importlib.util.find_spec("PIL"), "Pillow not installed (needed for a JPEG cover)")
    def test_pillow_writes_a_progressive_jpeg_cover(self):
        from PIL import Image
        from champollion.export.build import jpeg_cover
        png = io.BytesIO()
        Image.new("RGB", (40, 60), (0, 0, 0)).save(png, "PNG")
        data, ext = jpeg_cover(png.getvalue())
        self.assertEqual(ext, "jpg")
        self.assertEqual(data[:2], b"\xff\xd8")
        self.assertEqual(Image.open(io.BytesIO(data)).format, "JPEG")

    def test_cover_stays_png_without_pillow(self):
        from champollion.export.build import jpeg_cover
        raw = b"\x89PNG\r\n\x1a\nsynthetic"
        original = sys.modules.get("PIL", _MISSING)
        sys.modules["PIL"] = None  # makes "from PIL import Image" raise ImportError
        try:
            self.assertEqual(jpeg_cover(raw), (raw, "png"))
        finally:
            if original is _MISSING:
                sys.modules.pop("PIL", None)
            else:
                sys.modules["PIL"] = original


_MISSING = object()


class ModelCase(unittest.TestCase):
    def test_editions_present_and_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = write(tmp, "demo-work.md", WORK)
            self.assertEqual(available_editions(work), ["original", "musean"])
            with self.assertRaises(ChampollionError) as ctx:
                load_book(work, "plain")
            self.assertIn("plain", str(ctx.exception))

    def test_translator_and_note_come_from_front_matter(self):
        with tempfile.TemporaryDirectory() as tmp:
            book = load_book(write(tmp, "demo-work.md", WORK), "musean")
            self.assertEqual((book.translator, book.note, book.language), ("Mouseia", "A complete test edition.", "en"))
            self.assertEqual(load_book(write(tmp, "demo-work.md", WORK), "original").language, "grc")


class SafetyCase(unittest.TestCase):
    def test_unsafe_slug_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = write(tmp, "x.md", CHAPTERS.replace("slug: chaptered", "slug: ../../etc/x"))
            with self.assertRaises(ChampollionError) as ctx:
                load_book(work, "musean")
            self.assertIn("safe file name", str(ctx.exception))

    def test_figures_must_stay_inside_the_assets_directory(self):
        from champollion.export.typeset import _asset
        with tempfile.TemporaryDirectory() as tmp:
            assets = Path(tmp) / "assets"
            (assets / "figures").mkdir(parents=True)
            (assets / "figures" / "a.png").write_bytes(b"png")
            (Path(tmp) / "secret.txt").write_text("x")
            opts = Options(assets_dir=str(assets))
            self.assertTrue(_asset("/figures/a.png", opts).endswith("a.png"))
            for bad in ("/../secret.txt", "/figures/../../secret.txt", "/figures/missing.png"):
                with self.assertRaises(ChampollionError):
                    _asset(bad, opts)

    def test_markup_in_titles_is_escaped(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = write(tmp, "chaptered.md", CHAPTERS.replace('title: "A Chaptered Work"', 'title: "A <script>x</script> & Work"'))
            html = print_html(load_book(work, "musean"), Options())
            self.assertNotIn("<script>x", html)
            self.assertIn("&lt;script&gt;", html)

    def test_rtl_epub_declares_direction(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = write(tmp, "ar.md", CHAPTERS.replace("language: fr", "language: ar").replace("slug: chaptered", "slug: arabic"))
            out = Path(tmp) / "ar.epub"
            build_epub(load_book(work, "original"), Options(), str(out))
            with zipfile.ZipFile(out) as z:
                self.assertIn('page-progression-direction="rtl"', z.read("OEBPS/content.opf").decode())
                self.assertIn('dir="rtl"', z.read("OEBPS/c001.xhtml").decode())


def _chrome():
    try:
        return find_chrome()
    except ChampollionError:
        return None


def _synthetic_chrome_pdf(dates=None):
    if dates is None:
        dates = b"/CreationDate (D:20261014123456+05'30')\n/ModDate (D:20261014123457+05'30')"
    data = b"%PDF-1.4\n1 0 obj\n<< /Length 1024 >>\nstream\n" + b"x" * 1024 + b"\nendstream\nendobj\n"
    info_at = len(data)
    data += b"2 0 obj\n<</Title (nested (title) /CreationDate fake) /Producer <4142>\n" + dates + b"\n>>\nendobj\n"
    xref_at = len(data)
    return data + (b"xref\n0 3\n0000000000 65535 f \n0000000009 00000 n \n%010d 00000 n \n"
                   b"trailer\n<</Size 3 /Root 1 0 R /Info 2 0 R>>\nstartxref\n%d\n%%%%EOF\n" % (info_at, xref_at))


class PdfMetadataCase(unittest.TestCase):
    def test_dates_are_stable_and_offsets_and_other_bytes_are_preserved(self):
        from champollion.export import pdf as pdfmod
        a = _synthetic_chrome_pdf()
        b = _synthetic_chrome_pdf(b"/CreationDate (D:20271230101010-08'00')\n/ModDate (D:20271230101011-08'00')")
        with tempfile.TemporaryDirectory() as tmp:
            paths = [Path(tmp) / name for name in ("a.pdf", "b.pdf")]
            for path, data in zip(paths, (a, b)):
                path.write_bytes(data)
                pdfmod._normalize_chrome_dates(path)
            normalized = paths[0].read_bytes()
            self.assertEqual(normalized, paths[1].read_bytes())
            self.assertEqual(len(normalized), len(a))
            self.assertEqual(normalized.count(b"D:19700101000000+00'00'"), 2)
            self.assertEqual(normalized, a.replace(b"D:20261014123456+05'30'", b"D:19700101000000+00'00'")
                                      .replace(b"D:20261014123457+05'30'", b"D:19700101000000+00'00'"))
            pdfmod._normalize_chrome_dates(paths[0])
            self.assertEqual(paths[0].read_bytes(), normalized)
            for path in paths:
                pdfmod.set_info(str(path), {"Title": "Test"})
            self.assertEqual(paths[0].read_bytes(), paths[1].read_bytes())

    def test_table_header_structure_ids_are_numbered_by_rank(self):
        from champollion.export import pdf as pdfmod

        def tagged(first):
            ids = [b"(node%08d)" % (first + step) for step in (0, 2, 7)]
            elements = b"".join(b"%d 0 obj\n<</Type /StructElem /S /TH /ID %s>>\nendobj\n" % (4 + n, i) for n, i in enumerate(ids))
            cells = b"7 0 obj\n<</Type /StructElem /S /TD /A [<</O /Table /Headers [%s %s]>>]>>\nendobj\n" % (ids[2], ids[0])
            tree = b"8 0 obj\n<</Limits [%s %s]\n/Names [%s 4 0 R %s 5 0 R %s 6 0 R]>>\nendobj\n" % (ids[0], ids[2], *ids)
            return b"%PDF-1.4\n" + elements + cells + tree + b"trailer\n<</Size 9>>\nstartxref\n9\n%%EOF\n"

        with tempfile.TemporaryDirectory() as tmp:
            paths = [Path(tmp) / name for name in ("a.pdf", "b.pdf", "plain.pdf")]
            for path, data in zip(paths, (tagged(2921), tagged(2922), _synthetic_chrome_pdf())):
                path.write_bytes(data)
                pdfmod._normalize_structure_ids(path)
            normalized = paths[0].read_bytes()
            self.assertEqual(normalized, paths[1].read_bytes())        # one print numbered one apart from the other
            self.assertEqual(len(normalized), len(tagged(2921)))       # every byte offset kept
            self.assertEqual(re.findall(rb"/ID \(node(\d{8})\)", normalized), [b"00000001", b"00000002", b"00000003"])
            self.assertIn(b"/Headers [(node00000003) (node00000001)]", normalized)
            self.assertIn(b"/Limits [(node00000001) (node00000003)]", normalized)
            self.assertIn(b"/Names [(node00000001) 4 0 R (node00000002) 5 0 R (node00000003) 6 0 R]", normalized)
            pdfmod._normalize_structure_ids(paths[0])
            self.assertEqual(paths[0].read_bytes(), normalized)
            self.assertEqual(paths[2].read_bytes(), _synthetic_chrome_pdf())   # nothing to renumber, nothing written

    def test_malformed_metadata_is_named_and_never_partially_written(self):
        from champollion.export import pdf as pdfmod
        valid = _synthetic_chrome_pdf()
        cases = [
            _synthetic_chrome_pdf(b"/CreationDate (D:20260230123456Z) /ModDate (D:20260101123456Z)"),
            _synthetic_chrome_pdf(b"/CreationDate (D:20260101123456+25'00') /ModDate (D:20260101123456Z)"),
            _synthetic_chrome_pdf(b"/CreationDate (D:20260101123456Z)"),
            _synthetic_chrome_pdf(b"/CreationDate (D:20260101123456Z) /CreationDate (D:20260101123456Z) /ModDate (D:20260101123456Z)"),
            _synthetic_chrome_pdf(b"/CreationDate <44415445> /ModDate (D:20260101123456Z)"),
            valid.replace(b"/Info 2 0 R", b"/Info 1 0 R"),
            valid.replace(b"/Root 1 0 R", b"/Prev 0 /Root 1 0 R"),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad.pdf"
            for data in cases:
                with self.subTest(data=data[-200:]):
                    path.write_bytes(data)
                    with self.assertRaises(ChampollionError) as ctx:
                        pdfmod._normalize_chrome_dates(path)
                    self.assertEqual(ctx.exception.cause, "ENGINE-PDF-METADATA")
                    self.assertEqual(path.read_bytes(), data)

    def test_string_encodings_and_date_zone_variants(self):
        from champollion.export import pdf as pdfmod
        titles = (br"(escaped \(parentheses\) and \\ backslash \050octal\051 /CreationDate)",
                  b"<FEFF005400690074006C0065>")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "book.pdf"
            for title in titles:
                for zone in (b"Z", b""):
                    with self.subTest(title=title, zone=zone):
                        dates = (b"/CreationDate (D:20260101123456" + zone + b") "
                                 b"/ModDate (D:20260202123456" + zone + b")")
                        original = _synthetic_chrome_pdf(dates).replace(
                            b"(nested (title) /CreationDate fake)", title)
                        # Rebuild the xref offset after changing the title's length.
                        xref = original.index(b"xref\n")
                        original = re.sub(rb"startxref\n\d+", b"startxref\n" + str(xref).encode(), original)
                        path.write_bytes(original)
                        pdfmod._normalize_chrome_dates(path)
                        expected = original.replace(b"D:20260101123456", b"D:19700101000000").replace(
                            b"D:20260202123456", b"D:19700101000000")
                        self.assertEqual(path.read_bytes(), expected)

    def test_info_dictionary_cannot_cross_endobj(self):
        from champollion.export import pdf as pdfmod
        data = _synthetic_chrome_pdf().replace(
            b"\n>>\nendobj\nxref\n", b"\nendobj\n3 0 obj\n<< /Foo (bar)\n>>\nendobj\nxref\n")
        data = re.sub(rb"startxref\n\d+", b"startxref\n" + str(data.index(b"xref\n")).encode(), data)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad.pdf"
            path.write_bytes(data)
            with self.assertRaises(ChampollionError) as ctx:
                pdfmod._normalize_chrome_dates(path)
            self.assertEqual(ctx.exception.cause, "ENGINE-PDF-METADATA")
            self.assertEqual(path.read_bytes(), data)

    def test_incomplete_pdf_is_retried_and_preserves_existing_output(self):
        from champollion.export import pdf as pdfmod
        valid = _synthetic_chrome_pdf()
        incomplete = (valid[:valid.index(b"startxref")], valid.replace(b"xref\n0 3", b"xxxx\n0 3", 1))
        for data in incomplete:
            with self.subTest(tail=data[-50:]), tempfile.TemporaryDirectory() as tmp:
                out = Path(tmp) / "out.pdf"
                out.write_bytes(b"existing")
                calls = []
                def run(args, timeout, output):
                    calls.append(1)
                    self.assertEqual(out.read_bytes(), b"existing")
                    output.write_bytes(data if len(calls) == 1 else valid)
                with patch.object(pdfmod, "_run", side_effect=run):
                    pdfmod.html_to_pdf("<p/>", str(out), "chrome")
                self.assertEqual(len(calls), 2)
                self.assertIn(b"D:19700101000000+00'00'", out.read_bytes())
                calls.clear()
                def always_incomplete(args, timeout, output):
                    calls.append(1)
                    output.write_bytes(data)
                out.write_bytes(b"existing")
                with patch.object(pdfmod, "_run", side_effect=always_incomplete):
                    with self.assertRaises(ChampollionError) as ctx:
                        pdfmod.html_to_pdf("<p/>", str(out), "chrome")
                self.assertEqual(ctx.exception.cause, "ENGINE-FAILED")
                self.assertEqual(len(calls), 2)
                self.assertEqual(out.read_bytes(), b"existing")

    def test_export_retries_engine_failure_but_not_bad_metadata(self):
        from champollion.export import pdf as pdfmod
        calls = []
        def run(args, timeout, output):
            calls.append(1)
            if len(calls) == 1:
                raise ChampollionError("failed", cause="ENGINE-FAILED")
            output.write_bytes(_synthetic_chrome_pdf())
        with tempfile.TemporaryDirectory() as tmp, patch.object(pdfmod, "_run", side_effect=run):
            out = Path(tmp) / "out.pdf"
            pdfmod.html_to_pdf("<p/>", str(out), "chrome")
            self.assertEqual(len(calls), 2)
            self.assertIn(b"D:19700101000000+00'00'", out.read_bytes())
        calls.clear()
        def malformed(args, timeout, output):
            calls.append(1)
            output.write_bytes(_synthetic_chrome_pdf(b"/CreationDate (bad) /ModDate (bad)"))
        with tempfile.TemporaryDirectory() as tmp, patch.object(pdfmod, "_run", side_effect=malformed):
            out = Path(tmp) / "out.pdf"
            out.write_bytes(b"existing")
            with self.assertRaises(ChampollionError) as ctx:
                pdfmod.html_to_pdf("<p/>", str(out), "chrome")
            self.assertEqual(ctx.exception.cause, "ENGINE-PDF-METADATA")
            self.assertEqual(len(calls), 1)
            self.assertEqual(out.read_bytes(), b"existing")


class EngineRetryCase(unittest.TestCase):
    def test_complete_output_survives_a_teardown_exit_code(self):
        from champollion.export import pdf as pdfmod
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "book.pdf"
            out.write_bytes(b"%PDF" + b"x" * 2000)
            script = f"import sys; sys.stderr.write('ERROR CVDisplayLink\\n2004 bytes written to file {out}\\n'); sys.exit(2)"
            pdfmod._run([sys.executable, "-c", script], 30, out)          # complete output: accepted
            with self.assertRaises(ChampollionError):
                pdfmod._run([sys.executable, "-c", "import sys; sys.exit(2)"], 30, out)   # no confirmation: refused

    def test_an_abnormal_chrome_exit_is_retried_once(self):
        from champollion.export import pdf as pdfmod
        calls = []
        def flaky(*args):
            calls.append(1)
            if len(calls) == 1:
                raise ChampollionError("chrome exited 2", cause="ENGINE-FAILED")
            return b"png"
        original = pdfmod._screenshot
        pdfmod._screenshot = flaky
        try:
            self.assertEqual(pdfmod.html_to_png("<p/>", "chrome", 10, 10), b"png")
            self.assertEqual(len(calls), 2)
            calls.clear()
            pdfmod._screenshot = lambda *a: (_ for _ in ()).throw(ChampollionError("chrome exited 2", cause="ENGINE-FAILED"))
            with self.assertRaises(ChampollionError):
                pdfmod.html_to_png("<p/>", "chrome", 10, 10)
        finally:
            pdfmod._screenshot = original


COVER_PAGE = """<!doctype html><html><head><meta charset="utf-8"/>
<style>@font-face{font-family:"Cormorant Garamond";font-style:italic;font-display:swap;src:url(%s)}</style>
<style>html,body{margin:0;background:#000;color:#fff;font:italic 60px "Cormorant Garamond",serif}
body{padding:20px}</style></head><body>Quiet subtitle WWWWW</body></html>"""


def _cover_font(directory) -> Path:
    """A synthetic italic face with its own metrics, so a substitute face is visible in the bytes."""
    from fontTools.fontBuilder import FontBuilder
    from fontTools.pens.ttGlyphPen import TTGlyphPen
    path = Path(directory) / "cover-test.ttf"
    builder = FontBuilder(1000, isTTF=True)
    pen = TTGlyphPen(None)
    pen.moveTo((0, 0)); pen.lineTo((620, 0)); pen.lineTo((620, 700)); pen.lineTo((0, 700)); pen.closePath()
    glyph = pen.glyph()
    order = [".notdef", "space"] + [f"g{index}" for index in range(1, 95)]
    builder.setupGlyphOrder(order)
    builder.setupCharacterMap({0x20: "space", **{0x20 + index: f"g{index}" for index in range(1, 95)}})
    builder.setupGlyf({name: glyph for name in order})
    builder.setupHorizontalMetrics({name: (300 if name == "space" else 1000, 0) for name in order})
    builder.setupHorizontalHeader(ascent=800, descent=-200)
    builder.setupNameTable({"familyName": "Cormorant Garamond", "styleName": "Italic"})
    builder.setupOS2(sTypoAscender=800, sTypoDescender=-200)
    builder.setupPost()
    builder.save(str(path))
    return path


class CoverCaptureContractCase(unittest.TestCase):
    """The capture asks the page for its fonts first, and never shoots a page that stays silent."""

    class Recorder:
        def __init__(self, *args, **kwargs):
            self.calls = []
            self.closed = False

        def call(self, method, params=None, session_id=None, cause=None):
            self.calls.append((method, params or {}, cause))
            if method == "Target.createTarget":
                return {"targetId": "target"}
            if method == "Target.attachToTarget":
                return {"sessionId": "session"}
            if method == "Page.captureScreenshot":
                return {"data": base64.b64encode(b"png").decode()}
            return {}

        def close(self):
            self.closed = True

    def _render(self, *, stall=False, replies=None):
        from champollion.export import pdf as pdfmod
        recorder = self.Recorder()

        def stalling_call(method, params=None, session_id=None, cause=None):
            if stall and method == "Runtime.evaluate":
                raise ChampollionError("the page did not report its fonts", cause="ENGINE-FONTS")
            if replies and method in replies:
                recorder.calls.append((method, params or {}, cause))
                return replies[method]
            return self.Recorder.call(recorder, method, params, session_id, cause)

        recorder.call = stalling_call
        with patch.object(pdfmod, "DevToolsPipe", lambda *args, **kwargs: recorder):
            try:
                return pdfmod.html_to_png("<p/>", "chrome", 10, 10, attempts=1), recorder
            except ChampollionError as exc:
                return exc, recorder

    def test_the_page_reports_its_fonts_before_the_capture(self):
        data, recorder = self._render()
        self.assertEqual(data, b"png")
        methods = [method for method, _, _ in recorder.calls]
        self.assertLess(methods.index("Runtime.evaluate"), methods.index("Page.captureScreenshot"))
        self.assertLess(methods.index("Page.navigate"), methods.index("Runtime.evaluate"))
        wait = next(params for method, params, _ in recorder.calls if method == "Runtime.evaluate")
        self.assertIn("document.fonts.ready", wait["expression"])
        self.assertTrue(wait["awaitPromise"])
        causes = {method: cause for method, _, cause in recorder.calls}
        self.assertEqual(causes["Runtime.evaluate"], "ENGINE-FONTS")
        self.assertIn("Emulation.setDeviceMetricsOverride", methods)
        self.assertTrue(recorder.closed)

    def test_a_page_that_never_reports_its_fonts_is_not_captured(self):
        error, recorder = self._render(stall=True)
        self.assertIsInstance(error, ChampollionError)
        self.assertEqual(error.cause, "ENGINE-FONTS")
        self.assertNotIn("Page.captureScreenshot", [method for method, _, _ in recorder.calls])
        self.assertTrue(recorder.closed)

    def test_a_failed_navigation_is_not_captured(self):
        error, recorder = self._render(replies={"Page.navigate": {"frameId": "f", "errorText": "net::ERR_FILE_NOT_FOUND"}})
        self.assertIsInstance(error, ChampollionError)
        self.assertEqual(error.cause, "ENGINE-FAILED")
        self.assertIn("ERR_FILE_NOT_FOUND", str(error))
        self.assertNotIn("Page.captureScreenshot", [method for method, _, _ in recorder.calls])
        self.assertTrue(recorder.closed)

    def test_a_wait_that_throws_is_not_captured(self):
        error, recorder = self._render(replies={"Runtime.evaluate": {"result": {"type": "object"},
                                                                     "exceptionDetails": {"text": "Uncaught"}}})
        self.assertIsInstance(error, ChampollionError)
        self.assertEqual(error.cause, "ENGINE-FONTS")
        self.assertNotIn("Page.captureScreenshot", [method for method, _, _ in recorder.calls])
        self.assertTrue(recorder.closed)


@unittest.skipUnless(_chrome(), "Chrome/Chromium not installed")
@unittest.skipUnless(importlib.util.find_spec("fontTools"), "fonttools not installed (needed to build the cover font)")
class CoverFontCase(unittest.TestCase):
    """The cover is shot after the page's own font, so the same book keeps the same bytes.

    A font handed to the page as a data: URI is fetched from nothing, so no render budget and no
    network idle can tell Chrome to wait for it: that form is where a capture taken before the font
    was in always painted the fallback face. Under load the same happened for file: fonts, which is
    what made two builds of one book differ.
    """

    def test_the_capture_waits_for_the_page_font(self):
        from champollion.export import pdf as pdfmod
        chrome = _chrome()
        with tempfile.TemporaryDirectory() as tmp:
            font = _cover_font(tmp)
            def shot(url):
                return hashlib.sha256(pdfmod.html_to_png(COVER_PAGE % url, chrome, 576, 300, 2.5)).digest()
            loaded = shot(font.as_uri())
            substitute = shot((Path(tmp) / "missing.ttf").as_uri())
            inline = "data:font/ttf;base64," + base64.b64encode(font.read_bytes()).decode()
            first, second = shot(inline), shot(inline)
        self.assertNotEqual(loaded, substitute)   # the face does change the picture
        self.assertEqual(first, loaded)           # captured with the face, not with a substitute
        self.assertEqual(second, first)

    def test_two_builds_of_a_book_with_a_webfont_cover_are_identical(self):
        with tempfile.TemporaryDirectory() as tmp:
            font = _cover_font(tmp)
            css = Path(tmp) / "fonts.css"
            css.write_text('@font-face{font-family:"Cormorant Garamond";font-style:normal;font-weight:400;'
                           f'src:url({font.as_uri()})}}\n' + '@font-face{font-family:"Cormorant Garamond";'
                           f'font-style:italic;font-weight:400;src:url({font.as_uri()})}}\n', encoding="utf-8")
            work = write(tmp, "chaptered.md", CHAPTERS)
            built = []
            for attempt in ("one", "two"):
                files = export_book(work, "musean", ["epub"], str(Path(tmp) / attempt),
                                    Options(unit_noun="Chapter", font_css=str(css)))
                built.append(Path(files[0]["path"]).read_bytes())
        self.assertTrue(built[0].startswith(b"PK"))
        self.assertEqual(built[0], built[1])


# A stand-in browser for the pipe: it answers each command on fd 4 with what it read on fd 3,
# after an unrelated event, so crossed or borrowed descriptors show up as a wrong answer.
PIPE_ECHO = r"""
import json, os, stat
buffer = b""
while True:
    chunk = os.read(3, 65536)
    if not chunk:
        break
    buffer += chunk
    while b"\0" in buffer:
        raw, _, buffer = buffer.partition(b"\0")
        message = json.loads(raw)
        fifo = [stat.S_ISFIFO(os.fstat(fd).st_mode) for fd in (3, 4)]
        os.write(4, json.dumps({"method": "Page.loadEventFired", "params": {}}).encode() + b"\0")
        os.write(4, json.dumps({"id": message["id"], "result": {"echo": message["params"], "fifo": fifo}}).encode() + b"\0")
"""


@contextlib.contextmanager
def _host_descriptors():
    """Hold this process's own files on descriptors 3 and 4, as a host holding a lock file does."""
    import fcntl
    with tempfile.TemporaryDirectory() as tmp:
        saved = {}
        for fd in (3, 4):
            try:
                saved[fd] = (fcntl.fcntl(fd, fcntl.F_DUPFD_CLOEXEC, 10), os.get_inheritable(fd))
            except OSError:
                saved[fd] = None
        identities = {}
        try:
            for fd in (3, 4):
                own = os.open(str(Path(tmp) / f"host-{fd}"), os.O_RDWR | os.O_CREAT, 0o600)
                if own != fd:
                    os.dup2(own, fd, inheritable=False)
                    os.close(own)
                status = os.fstat(fd)
                identities[fd] = (status.st_dev, status.st_ino)
            yield identities
        finally:
            for fd, copy in saved.items():
                if copy is None:
                    with contextlib.suppress(OSError):
                        os.close(fd)
                else:
                    os.dup2(copy[0], fd, inheritable=copy[1])
                    os.close(copy[0])


@contextlib.contextmanager
def _watching(identities):
    """Record every moment descriptors 3 and 4 stop being the host's own files."""
    import threading
    import time
    moved, stop = [], threading.Event()

    def watch():
        while not stop.is_set():
            for fd, identity in identities.items():
                try:
                    status = os.fstat(fd)
                    now = (status.st_dev, status.st_ino)
                except OSError:
                    now = None
                if now != identity:
                    moved.append((fd, now))
            time.sleep(0.0005)

    watcher = threading.Thread(target=watch, daemon=True)
    watcher.start()
    try:
        yield moved
    finally:
        stop.set()
        watcher.join()


class DevToolsPipeCase(unittest.TestCase):
    """Each renderer gets its own pipe on its own fds 3 and 4; the exporting process's fds 3 and 4 are never touched."""

    def test_concurrent_pipes_stay_separate_and_leave_the_host_descriptors_alone(self):
        import time
        from concurrent.futures import ThreadPoolExecutor
        from champollion.export import pdf as pdfmod

        def converse(index):
            pipe = pdfmod.DevToolsPipe(sys.executable, ["-I", "-c", PIPE_ECHO], time.monotonic() + 60)
            try:
                return [pipe.call("Echo.say", {"who": index, "turn": turn}) for turn in range(20)]
            finally:
                pipe.close()

        with _host_descriptors() as identities, _watching(identities) as moved:
            with ThreadPoolExecutor(8) as pool:
                answers = list(pool.map(converse, range(16)))
            after = {fd: (os.fstat(fd).st_dev, os.fstat(fd).st_ino) for fd in identities}
        self.assertEqual(moved, [])
        self.assertEqual(after, identities)
        for index, replies in enumerate(answers):
            self.assertEqual([reply["echo"] for reply in replies], [{"who": index, "turn": turn} for turn in range(20)])
            self.assertTrue(all(reply["fifo"] == [True, True] for reply in replies))

    def test_a_renderer_that_exits_is_a_retried_engine_failure(self):
        import time
        from champollion.export import pdf as pdfmod
        pipe = pdfmod.DevToolsPipe(sys.executable, ["-I", "-c", "pass"], time.monotonic() + 30)
        try:
            time.sleep(1)   # gone before the first command, so writing it meets a closed pipe
            with self.assertRaises(ChampollionError) as caught:
                pipe.call("Echo.say")
        finally:
            pipe.close()
        self.assertIn(caught.exception.cause, pdfmod.RETRIED)

    def test_a_renderer_that_cannot_start_is_missing_not_retried(self):
        import time
        from champollion.export import pdf as pdfmod
        with self.assertRaises(ChampollionError) as caught:
            pdfmod.DevToolsPipe("/nonexistent/champollion-chrome", [], time.monotonic() + 5)
        self.assertEqual(caught.exception.cause, "ENGINE-MISSING")
        self.assertNotIn("ENGINE-MISSING", pdfmod.RETRIED)


@unittest.skipUnless(_chrome(), "Chrome/Chromium not installed")
@unittest.skipUnless(importlib.util.find_spec("fontTools"), "fonttools not installed (needed to build the cover font)")
class ConcurrentCoverCase(unittest.TestCase):
    """Covers rendered at the same time, as a consumer's parallel build does, are the cover rendered alone."""

    def test_concurrent_cover_renders_are_byte_identical(self):
        from concurrent.futures import ThreadPoolExecutor
        from champollion.export import pdf as pdfmod
        chrome = _chrome()
        with tempfile.TemporaryDirectory() as tmp:
            page = COVER_PAGE % _cover_font(tmp).as_uri()

            def shot(_=None):
                return hashlib.sha256(pdfmod.html_to_png(page, chrome, 576, 300, 2.5, attempts=1)).hexdigest()

            alone = shot()
            with _host_descriptors() as identities, _watching(identities) as moved:
                with ThreadPoolExecutor(4) as pool:
                    together = list(pool.map(shot, range(8)))
        self.assertEqual(moved, [])
        self.assertEqual(together, [alone] * 8)

    def test_concurrent_builds_of_a_webfont_book_are_byte_identical(self):
        from concurrent.futures import ThreadPoolExecutor
        with tempfile.TemporaryDirectory() as tmp:
            font = _cover_font(tmp)
            css = Path(tmp) / "fonts.css"
            css.write_text('@font-face{font-family:"Cormorant Garamond";font-style:italic;font-weight:400;'
                           f'src:url({font.as_uri()})}}\n', encoding="utf-8")
            work = write(tmp, "chaptered.md", CHAPTERS)

            def build(name):
                files = export_book(work, "musean", ["epub"], str(Path(tmp) / name),
                                    Options(unit_noun="Chapter", font_css=str(css)))
                return hashlib.sha256(Path(files[0]["path"]).read_bytes()).hexdigest()

            alone = build("alone")
            with ThreadPoolExecutor(3) as pool:
                together = list(pool.map(build, ("one", "two", "three")))
        self.assertEqual(together, [alone] * 3)


@unittest.skipUnless(_chrome(), "Chrome/Chromium not installed")
class PdfCase(unittest.TestCase):
    def test_printed_table_headers_get_rank_numbered_structure_ids(self):
        from champollion.export import pdf as pdfmod
        page = ("<!doctype html><html><head><meta charset='utf-8'/></head><body><p>Before.</p>"
                "<table><thead><tr><th>Term</th><th>Sense</th></tr></thead>"
                "<tbody><tr><td>a</td><td>b</td></tr><tr><td>c</td><td>d</td></tr></tbody></table></body></html>")
        with tempfile.TemporaryDirectory() as tmp:
            printed = []
            for name in ("one.pdf", "two.pdf"):
                pdfmod.html_to_pdf(page, str(Path(tmp) / name), _chrome(), timeout=120)
                printed.append((Path(tmp) / name).read_bytes())
        ids = re.findall(rb"\(node(\d{8})\)", printed[0])
        if not ids:
            self.skipTest("this Chrome does not tag table headers in its PDFs")
        self.assertEqual(sorted(set(ids)), [b"%08d" % n for n in range(1, len(set(ids)) + 1)])
        self.assertEqual(printed[0], printed[1])

    def test_a_right_to_left_book_with_chapters_finds_every_division(self):
        from champollion.export import pdf as pdfmod
        arabic = (CHAPTERS.replace("language: fr", "language: ar").replace("slug: chaptered", "slug: arabic")
                  .replace("### Chapter II\n", "### Book One, Preliminary Remarks on the Nature of Civilization and Its Conditions\n")
                  .replace("### Chapter I\n", "### الفصل الأول\n")
                  .replace("Premier chapitre en français, assez long pour compter comme un paragraphe.", "كان الفصل الأول قصيرا."))
        with tempfile.TemporaryDirectory() as tmp:
            book = load_book(write(tmp, "arabic.md", arabic), "original")
            self.assertEqual(book.direction, "rtl")
            self.assertGreater(len(book.units), 1)
            probe = str(Path(tmp) / "probe.pdf")
            pdfmod.html_to_pdf(print_html(book, Options(markers=True)), probe, _chrome(), timeout=120)
            found = pdfmod.locate_markers(probe, len(book.units))
            self.assertEqual(sorted(found), list(range(len(book.units))))
            self.assertEqual([found[i] for i in sorted(found)], sorted(found.values()))
            # The whole export settles its contents: an Arabic heading with a lam-alef ligature and a heading on two lines.
            out = str(Path(tmp) / "arabic.pdf")
            self.assertGreater(export_pdf(book, Options(), out, _chrome())["pages"], 3)

    def test_cli_exports_a_pdf_and_epub(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = write(tmp, "chaptered.md", CHAPTERS)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                status = main(["export", work, "--edition", "musean", "--out", str(Path(tmp) / "out"), "--json", "--unit-noun", "Chapter"])
            self.assertEqual(status, 0)
            files = json.loads(out.getvalue())["files"]
            self.assertEqual(sorted(f["format"] for f in files), ["epub", "pdf"])
            pdf = next(f for f in files if f["format"] == "pdf")
            self.assertTrue(Path(pdf["path"]).read_bytes().startswith(b"%PDF"))
            self.assertGreaterEqual(pdf["pages"], 4)  # cover, title, imprint, text
            info = __import__("subprocess").run(["pdfinfo", pdf["path"]], capture_output=True, text=True).stdout
            self.assertRegex(info, r"Author:\s+Someone")
            self.assertRegex(info, r"Producer:\s+Champollion \d+\.\d+\.\d+")

    def test_translator_credit_and_scale_guard(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = write(tmp, "chaptered.md", CHAPTERS.replace("as_of:", "musean_translator: House\nas_of:"))
            files = export_book(work, "musean", ["pdf"], str(Path(tmp) / "out"),
                                Options(unit_noun="Chapter", translator_names={"House": "Jane Doe"}))
            info = __import__("subprocess").run(["pdfinfo", files[0]["path"]], capture_output=True, text=True).stdout
            self.assertIn("translated by Jane Doe", info)
            # an unbreakable line wider than the page makes Chrome shrink every page: refused by name
            wide = CHAPTERS.replace("Second chapitre.", "\n".join(["a short line"] * 5 + ["W" * 300]))
            with self.assertRaises(ChampollionError) as ctx:
                export_book(write(tmp, "wide.md", wide), "original", ["pdf"], str(Path(tmp) / "wide"), Options(unit_noun="Chapter"))
            self.assertEqual(ctx.exception.cause, "PAGE-OVERFLOW")

    def test_pdf_settles_heading_drift_with_equal_page_counts(self):
        """The probe's invisible marker can push one heading to the next page while the probe's and
        clean page counts still agree (Chrome CJK pagination drift, 2026-11-08). The clean PDF must
        then be re-measured and re-settled, not refused."""
        from champollion.export import build as build_mod
        with tempfile.TemporaryDirectory() as tmp:
            book = load_book(write(tmp, "drift.md", CHAPTERS), "musean")
            book.units[0].label = "The First Great Chapter"
            book.units[1].label = "The Second Great Chapter"
            out = str(Path(tmp) / "out.pdf")
            renders, verifies = [], []
            texts = [""] * 12
            texts[5] = "The First Great Chapter"
            texts[8] = "The Second Great Chapter"

            def fake_verify(bk, o, path, pages):
                verifies.append(dict(pages))
                if len(verifies) <= 3:  # the probe keeps guessing; only the settled map is right
                    raise ChampollionError("contents numbers do not match headings", cause="ENGINE-FAILED")

            with mock.patch.object(build_mod, "require_poppler"), \
                 mock.patch.object(build_mod, "prepare", lambda b: b), \
                 mock.patch.object(build_mod, "print_html", lambda b, o, base_css="": "<html></html>"), \
                 mock.patch.object(build_mod, "html_to_pdf", lambda html, path, chrome, timeout: renders.append(path)), \
                 mock.patch.object(build_mod, "pdf_pages", lambda path: 12), \
                 mock.patch.object(build_mod, "locate_body", lambda path: 1), \
                 mock.patch.object(build_mod, "locate_markers", lambda path, count: {0: 7, 1: 9}), \
                 mock.patch.object(build_mod, "page_texts", lambda path: texts), \
                 mock.patch.object(build_mod, "_verify_contents", side_effect=fake_verify), \
                 mock.patch.object(build_mod, "_finish_pdf", lambda b, o, path: [{"kind": "pdf", "path": path}]):
                result = build_mod.export_pdf(book, Options(unit_noun="Chapter"), out, "chrome")
            self.assertEqual(result, [{"kind": "pdf", "path": out}])
            self.assertEqual(len(renders), 7)  # three probe/clean attempts, then the settled clean render
            self.assertEqual(verifies, [{0: 7, 1: 9}, {0: 7, 1: 9}, {0: 7, 1: 9}, {0: 6, 1: 9}])


    def test_pdf_settles_when_the_probe_is_pages_longer(self):
        """The probe's markers can add whole pages (292 against 290 in a 1759 treatise of 160 chapters), so a heading
        stands up to that many pages before the probe's guess, and a search of one page either way refused the book."""
        from champollion.export import build as build_mod
        with tempfile.TemporaryDirectory() as tmp:
            book = load_book(write(tmp, "drift.md", CHAPTERS), "musean")
            book.units[0].label = "The First Great Chapter"
            book.units[1].label = "The Second Great Chapter"
            texts = [""] * 12
            texts[4] = "The First Great Chapter"
            texts[6] = texts[8] = "The Second Great Chapter"  # page 9 only names it again; the drift so far says page 7
            settled = []

            def fake_verify(bk, o, path, pages):
                settled.append(dict(pages))

            with mock.patch.object(build_mod, "require_poppler"), \
                 mock.patch.object(build_mod, "prepare", lambda b: b), \
                 mock.patch.object(build_mod, "print_html", lambda b, o, base_css="": "<html></html>"), \
                 mock.patch.object(build_mod, "html_to_pdf", lambda html, path, chrome, timeout: None), \
                 mock.patch.object(build_mod, "pdf_pages", lambda path: 14 if path.endswith(".probe.pdf") else 12), \
                 mock.patch.object(build_mod, "locate_body", lambda path: 1), \
                 mock.patch.object(build_mod, "locate_markers", lambda path, count: {0: 7, 1: 9}), \
                 mock.patch.object(build_mod, "page_texts", lambda path: texts), \
                 mock.patch.object(build_mod, "_verify_contents", side_effect=fake_verify), \
                 mock.patch.object(build_mod, "_finish_pdf", lambda b, o, path: "done"):
                self.assertEqual(build_mod.export_pdf(book, Options(unit_noun="Chapter"), str(Path(tmp) / "out.pdf"), "chrome"), "done")
            self.assertEqual(settled, [{0: 5, 1: 7}])


# An original zh test text: short hard-wrapped lines (set as .ln), each ending in full-width closing punctuation after
# digits or a Latin run, the shape of the hall-secret-teachings-plain-zh line Chrome 157 set past the column.
ZH_LINES = """---
slug: zh-punctuation
title: "Punctuation Test"
author: Someone
tradition: chinese
language: zh-Hans
as_of: 2026-11-19
---

## Original

### Part 1

这一行是为排版测试而写的原创文字，它的各个数值都等于701。”
其中的拉丁字母 ABC DEF，以及数字12和34，都会出现在这里。”
最后一行用来检查句末的引号和句号是否会超出版心的右边。”
"""


def _synthetic_cjk_font(path):
    """A minimal CJK font: one box for every ideograph, half-em digits, and full-width punctuation whose `halt` and
    `chws` features halve it (as in Noto Serif SC). Generated here, so the tests ship no third-party font."""
    from fontTools.feaLib.builder import addOpenTypeFeaturesFromString
    from fontTools.fontBuilder import FontBuilder
    from fontTools.pens.ttGlyphPen import TTGlyphPen

    def rect(x0, y0, x1, y1):
        pen = TTGlyphPen(None)
        pen.moveTo((x0, y0)); pen.lineTo((x0, y1)); pen.lineTo((x1, y1)); pen.lineTo((x1, y0)); pen.closePath()
        return pen.glyph()

    close, opening = [0x3002, 0xFF0C, 0x3001, 0x201D, 0x2019, 0xFF1A], [0x201C, 0x2018, 0x300A]
    punct = {c: f"uni{c:04X}" for c in close + opening}
    order = [".notdef", "space", "han", *punct.values(), *(f"d{i}" for i in range(10))]
    fb = FontBuilder(1000, isTTF=True)
    fb.setupGlyphOrder(order)
    cmap = {c: "han" for c in range(0x4E00, 0xA000)}
    cmap.update(punct)
    cmap.update({0x30 + i: f"d{i}" for i in range(10)})
    cmap[0x20] = "space"
    fb.setupCharacterMap(cmap)
    glyphs = {".notdef": rect(60, -120, 440, 880), "space": TTGlyphPen(None).glyph(), "han": rect(60, -120, 940, 880)}
    glyphs.update({punct[c]: rect(100, -60, 220, 60) for c in close})
    glyphs.update({punct[c]: rect(780, -60, 900, 60) for c in opening})
    glyphs.update({f"d{i}": rect(40, 0, 460, 700) for i in range(10)})
    fb.setupGlyf(glyphs)
    metrics = {name: (1000, 0) for name in order}
    metrics.update({f"d{i}": (500, 40) for i in range(10)})
    metrics.update({".notdef": (500, 60), "space": (250, 0)})
    fb.setupHorizontalMetrics(metrics)
    fb.setupHorizontalHeader(ascent=880, descent=-120)
    fb.setupNameTable({"familyName": "Champollion Test CJK", "styleName": "Regular"})
    fb.setupOS2(sTypoAscender=880, sTypoDescender=-120, usWinAscent=880, usWinDescent=120)
    fb.setupPost()
    addOpenTypeFeaturesFromString(fb.font, (
        "languagesystem DFLT dflt; languagesystem hani dflt;\n"
        f"@close = [{' '.join(punct[c] for c in close)}]; @open = [{' '.join(punct[c] for c in opening)}];\n"
        "feature halt { pos @close <0 0 -500 0>; pos @open <-500 0 -500 0>; } halt;\n"
        "feature chws { pos @close @close' <0 0 -500 0>; pos @open' <-500 0 -500 0> @open; } chws;\n"))
    fb.save(str(path))


# Lays the page out at every column width from 200 to 600px and lists the lines wider than their box.
_WIDTH_SWEEP = """<script>document.fonts.ready.then(function(){var b=document.body,bad=[];
for(var w=200;w<=600;w+=0.5){b.style.width=w+'px';document.querySelectorAll('.text .ln,.text p').forEach(function(e){
if(e.scrollWidth>e.clientWidth+1&&bad.length<5)bad.push(w+'px '+(e.scrollWidth-e.clientWidth)+'px '+e.textContent.slice(-12))})}
var p=document.createElement('pre');p.id='sweep';p.textContent='SWEEP['+bad.join(' | ')+']SWEEP';document.body.appendChild(p)});</script>"""


@unittest.skipUnless(_chrome(), "Chrome/Chromium not installed")
@unittest.skipUnless(importlib.util.find_spec("fontTools"), "fonttools not installed (needed to build the test font)")
class CjkPunctuationCase(unittest.TestCase):
    def test_full_width_punctuation_never_runs_past_the_column(self):
        """Chrome 157's default text-spacing-trim fits a line by trimming its closing 。” and then paints them full
        width, up to half an em past the column (hall-secret-teachings-plain-zh, 2026-11-19). At no column width may a
        Chinese line be wider than its box."""
        import subprocess
        with tempfile.TemporaryDirectory() as tmp:
            font = Path(tmp) / "test-cjk.ttf"
            _synthetic_cjk_font(font)
            css = Path(tmp) / "fonts.css"
            css.write_text("".join(f"@font-face{{font-family:'{family}';src:url({font.as_uri()})}}\n"
                                   for family in ("Songti TC", "Songti SC", "Noto Serif CJK TC", "Noto Serif TC")), "utf-8")
            book = load_book(write(tmp, "zh.md", ZH_LINES), "original")
            html = print_html(book, Options(font_css=str(css)))
            self.assertIn('<span class="ln">', html)
            page = Path(tmp) / "page.html"
            page.write_text(html.replace("</body>", _WIDTH_SWEEP + "</body>"), "utf-8")
            done = subprocess.run([_chrome(), "--headless=new", "--disable-gpu", "--no-sandbox", "--no-first-run",
                                   "--hide-scrollbars", f"--user-data-dir={Path(tmp) / 'profile'}", "--allow-file-access-from-files",
                                   "--virtual-time-budget=30000", "--dump-dom", page.as_uri()],
                                  capture_output=True, text=True, timeout=180)
            found = re.search(r'<pre id="sweep">SWEEP\[(.*?)\]SWEEP</pre>', done.stdout, re.S)
            self.assertIsNotNone(found, done.stderr[-500:])
            self.assertEqual(found.group(1), "", "lines wider than the column (width, overflow, line end)")

    def test_overflow_probe_measures_again_once_fonts_have_loaded(self):
        """A line can fit in a fallback face while the probe first runs and overflow in the web font that prints: the
        same hall-secret-teachings-plain-zh HTML passed one print and failed the next. The probe must measure again
        after document.fonts.ready. Here a head script widens one line from that moment (its callback is registered
        first, so it runs before the probe's): a probe that measures only once passes it; this one refuses it."""
        from champollion.export.pdf import check_overflow, html_to_pdf
        late = ("<script>document.fonts.ready.then(function(){document.body.classList.add('late')})</script>"
                "<style>.late .text .ln{white-space:nowrap}</style>")
        with tempfile.TemporaryDirectory() as tmp:
            wide = CHAPTERS.replace("Second chapitre.", "\n".join(["une ligne courte"] * 4 + [" ".join(["mot"] * 120)]))
            html = print_html(load_book(write(tmp, "late.md", wide), "original"), Options(unit_noun="Chapter"))
            out = str(Path(tmp) / "late.pdf")
            html_to_pdf(html.replace("</head>", late + "</head>", 1), out, _chrome(), 180)
            with self.assertRaises(ChampollionError) as ctx:
                check_overflow(out)
            self.assertEqual(ctx.exception.cause, "PAGE-OVERFLOW")
            self.assertIn("mot mot", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
