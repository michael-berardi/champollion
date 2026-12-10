"""Regression and feature tests for Champollion 1.11.0 improvements."""
import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest

from champollion import chunking
from champollion.checks import hygiene, language, numbering, register, speech
from champollion.cli import main
from champollion.findings import ChampollionError
from champollion.profile import profile_json, validate_profile
from champollion.review import (ReviewWork, apply_findings, review_record,
                                review_status, verify_packets, write_review_packets)
from tests.fixtures.support import TODAY, ProjectCase
from tests.test_review import ReviewCase, finding, reply_bytes


class ReviewCoverageAndGuardTests(ReviewCase):
    def test_partial_unit_review_is_excluded_from_reviewed_units_and_blocks_ver10(self):
        body = "\n\n".join(f"Paragraph {i} " + "word " * 30 for i in range(6))
        self.replace_units([("One", body)], [("One", body)], [("One", body)])
        packets = self.packets(piece_chars=200)
        self.assertGreater(len(packets["pieces"]), 1)
        # Only review the first piece of unit One.
        self.write_review_reply(packets["pieces"][0], [])
        self.verify()
        out = self.root / "records" / "partial.json"
        rec = review_record(self.review_work(), str(self.review_dir / "verify"),
                            "Synthetic test reviewer", str(out), today=TODAY)
        record = rec["record"]
        self.assertEqual(record["units"], [])
        self.assertEqual(record["coverage"], "partial")
        self.assertEqual(record["pieces_reviewed"], 1)
        self.assertEqual(record["pieces_total"], len(packets["pieces"]))
        self.record(reviews=[record])
        report = self.report()
        self.assertEqual(report["publication_gate"]["status"], "blocked")
        self.assertTrue(any("VER-10" in b for b in report["works"][0]["publication_gate"]["blockers"]))

    def test_handcrafted_record_with_passages_not_reviewed_still_blocks_ver10(self):
        self.run_pipeline([])
        out = self.root / "records" / "rec.json"
        rec = review_record(self.review_work(), str(self.review_dir / "verify"),
                            "Synthetic test reviewer", str(out), today=TODAY)["record"]
        rec["passages_not_reviewed"] = [{"id": "0001-002", "unit": 1, "title": "One", "reason": "no reviewer reply"}]
        self.record(reviews=[rec])
        report = self.report()
        self.assertEqual(report["publication_gate"]["status"], "blocked")
        self.assertTrue(any("VER-10" in b for b in report["works"][0]["publication_gate"]["blockers"]))

    def test_stale_passage_without_proposals_is_recorded_as_not_reviewed(self):
        self.run_pipeline([])
        self.change_text("The bird sings badly.", "The bird sings poorly.")
        result = self.apply(write=False)
        self.assertEqual(result["reviewed_units"], [])
        self.assertEqual(result["coverage"], "partial")
        self.assertEqual([n["reason"] for n in result["not_reviewed"]], ["passage changed since review"])

    def test_review_status_and_require_complete_cli(self):
        self.replace_units([("One", "The sun rises."), ("Two", "The rain falls.")],
                           [("One", "The sun rises."), ("Two", "The rain falls.")],
                           [("One", "The sun rises."), ("Two", "The rain falls.")])
        packets = self.packets()
        self.write_review_reply(packets["pieces"][0], [])
        status, out, err = self.cli("review", "status", "--root", self.root, "--work", "works/synthetic.md",
                                    "--replies", self.review_dir / "packets", "--json")
        self.assertEqual((status, err), (1, ""))
        data = json.loads(out)
        self.assertFalse(data["complete"])
        self.assertEqual(data["pieces_reviewed"], 1)
        self.assertEqual(data["missing_replies"], 1)
        self.verify()
        status, out, err = self.cli("review", "record", "--root", self.root, "--work", "works/synthetic.md",
                                    "--replies", self.review_dir / "verify", "--reviewer", "Synthetic test reviewer",
                                    "--out", self.root / "blocked.json", "--require-complete")
        self.assertEqual(status, 1)
        self.assertIn("VER-10:", err)
        self.assertFalse((self.root / "blocked.json").exists())
        # Complete the second piece and re-verify into a fresh directory.
        self.write_review_reply(packets["pieces"][1], [])
        verify2 = self.review_dir / "verify2"
        verify_packets(self.review_work(), str(self.review_dir / "packets"), str(verify2))
        status, out, err = self.cli("review", "status", "--root", self.root, "--work", "works/synthetic.md",
                                    "--replies", verify2, "--json")
        self.assertEqual((status, err), (0, ""))
        self.assertTrue(json.loads(out)["complete"])
        status, out, err = self.cli("review", "record", "--root", self.root, "--work", "works/synthetic.md",
                                    "--replies", verify2, "--reviewer", "Synthetic test reviewer",
                                    "--out", self.root / "complete.json", "--require-complete", "--json")
        self.assertEqual((status, err), (0, ""))
        self.assertEqual(json.loads(out)["coverage"], "complete")

    def test_wholesale_rewrite_and_quote_balance_guards(self):
        long_quote = "The steady wind blows across the quiet valley where shepherds watch the flock at dusk."
        self.replace_units([("One", long_quote)], [("One", long_quote)], [("One", long_quote)])
        self.run_pipeline([finding(quote=long_quote,
                                   fix="Completely unrelated prose about maritime commerce and distant harbors altogether.")],
                          lambda f: {"verdict": "confirm"})
        result = self.apply()
        self.assertEqual(result["applied"], [])
        self.assertEqual([r["refusal"] for r in result["refused"]],
                         ["replacement rewrites too much of the quotation"])

        self.setUp()
        quoted = 'He said “the bird sings badly” today.'
        self.replace_units([("One", quoted)], [("One", quoted)], [("One", quoted)])
        self.run_pipeline([finding(quote='“the bird sings badly”', fix='“the bird sings well')],
                          lambda f: {"verdict": "confirm"})
        result = self.apply()
        self.assertEqual(result["applied"], [])
        self.assertEqual([r["refusal"] for r in result["refused"]],
                         ["replacement breaks quotation-mark balance"])


class RegisterIndependenceTests(ProjectCase):
    def test_cjk_sentence_copy_ratio_catches_identical_registers(self):
        zh_unit = "太阳从东方的山巅缓缓升起，照亮了静谧的溪谷与田野。飞鸟在林间放声歌唱，微风拂过清澈的河面。牧羊人沿着熟悉的小路走向草坡，露水在青草尖上闪烁。远处的钟声回荡在山谷之中，唤醒了沉睡的村庄。" * 3
        settings = self.settings()
        settings["target"] = {"tag": "zh-Hans", "name": "Simplified Chinese"}
        settings["target_locale"] = "zh-CN"
        settings["checks"].update(archaisms="off", plain_archaisms=False, spelling_profile=None,
                                  name_table=None, copy_ratio=0.35, min_sentences=4)
        profile = validate_profile(settings, "zh.json")
        self.replace_units([("One", "Original text.")], [("One", zh_unit)], [("One", zh_unit)])
        found = register.run(self.context(profile))
        self.assertEqual([f.code for f in found], ["REG-PLAIN-COPY"])

    def test_paragraph_copy_ratio_catches_shared_ngrams_and_passes_independent_rewrites(self):
        shared = "The ancient philosopher argued that justice requires harmony between every citizen and the city."
        musean = "\n\n".join([
            shared + " In his view, reason guides appetite.",
            shared + " Courage defends that balanced order.",
            shared + " Wisdom oversees the whole community.",
        ])
        plain_copy = "\n\n".join([
            "Put plainly, " + shared,
            "In other words, " + shared,
            "Simply put, " + shared,
        ])
        plain_indep = "\n\n".join([
            "An old thinker held that fair dealing depends on agreement linking each resident with civic life.",
            "Bravery protects that steady civic balance against panic and greed.",
            "Good sense watches over everyone who lives inside the walls.",
        ])
        settings = self.settings()
        settings["checks"].update(paragraph_copy_ratio=0.25, paragraph_ngram=8)
        profile = validate_profile(settings, "para.json")
        self.replace_units([("One", "Source.")], [("One", musean)], [("One", plain_copy)])
        found = register.run(self.context(profile))
        self.assertIn("REG-PARAGRAPH-COPY", [f.code for f in found])
        self.replace_units([("One", "Source.")], [("One", musean)], [("One", plain_indep)])
        found_clean = register.run(self.context(profile))
        self.assertNotIn("REG-PARAGRAPH-COPY", [f.code for f in found_clean])


class NumberingAndMultilingualTests(ProjectCase):
    def test_new_notations_cjk_decimal_and_prose_numeral_guard(self):
        self.assertEqual(numbering.extract_markers("See [11] and [12].", "bracket-number"), ["[11]", "[12]"])
        self.assertEqual(numbering.extract_markers("§ 4 First\n§5 Second", "section-sign"), ["§ 4", "§5"])
        self.assertEqual(numbering.extract_markers("1.1子曰学而时习之\n1.2有子曰", "cjk-decimal"), ["1.1", "1.2"])
        # Default decimal does not misread CJK quantities like 1.5亿.
        self.assertEqual(numbering.extract_markers("1.5亿人口\n2.5米长", "decimal"), [])
        prose = "5 octobre 1806 letter\n1928年春天\n12 May 1850 note\n2.º artículo\n1. Real item\n12 May the Lord"
        self.assertEqual(numbering.extract_markers(prose, ignore_prose_numerals=True), ["1.", "12"])
        # Legacy default still extracts bare numerals when ignore_prose_numerals is False.
        self.assertIn("5", numbering.extract_markers(prose, ignore_prose_numerals=False))

    def test_numbering_evidence_includes_first_mismatch(self):
        self.replace_units([("One", "1. A\n2. B")], [("One", "1. A\n3. B")], [("One", "1. A\n2. B")])
        found = numbering.run(self.context(self.profile()))
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0].evidence["first_mismatch"], {"index": 1, "expected": "2.", "actual": "3."})

    def test_chatter_backtick_debris_locale_punctuation_and_hans_script(self):
        settings = self.settings()
        settings["target"] = {"tag": "es", "name": "Spanish"}
        settings["target_locale"] = "es-ES"
        settings["checks"].update(archaisms="off", plain_archaisms=False, spelling_profile=None,
                                  name_table=None, chatter=True, locale_punctuation=True,
                                  speech_quote_pairs=[["«", "»"], ["“", "”"]])
        profile = validate_profile(settings, "es.json")
        self.replace_units(
            [("One", "Source line.")],
            [("One", "Here is the translation:\nUn texto con `_énfasis_` y raya.— ¿Falta cierre\n«Cita sin cerrar")],
            [("One", "—¿Vienes? —preguntó.\n—¡Basta! —gritó.\nDijo: —Vámonos.\n¿Es verso\nque sigue aquí?\nTexto limpio con «comillas».")],
        )
        ctx = self.context(profile)
        h_findings = hygiene.run(ctx)
        h_codes = [f.code for f in h_findings]
        self.assertIn("VER-CHATTER", h_codes)
        self.assertIn("VER-DEBRIS", h_codes)
        self.assertIn("VER-PUNCT-LOCALE", h_codes)
        # Valid RAE Spanish dialogue and multi-line Spanish questions in plain must not flag.
        self.assertEqual([f for f in h_findings if f.register == "plain"], [])
        s_codes = [f.code for f in speech.run(ctx)]
        self.assertEqual(s_codes, ["VER-SPEECH-MARKS"])

        zh_settings = self.settings()
        zh_settings["target"] = {"tag": "zh-Hans", "name": "Simplified Chinese"}
        zh_settings["target_locale"] = "zh-CN"
        zh_settings["checks"].update(archaisms="off", plain_archaisms=False, spelling_profile=None,
                                     name_table=None, target_script="Hans", locale_punctuation=True)
        zh_profile = validate_profile(zh_settings, "zh.json")
        self.replace_units(
            [("One", "Source.")],
            [("One", "這是繁體字，還有神祇。中文,标点")],
            [("One", "这是标准简体中文，敬畏神祇。")],
        )
        zh_ctx = self.context(zh_profile)
        self.assertEqual([f.code for f in language.run(zh_ctx)], ["VER-SCRIPT"])
        self.assertEqual([f.code for f in hygiene.run(zh_ctx)], ["VER-PUNCT-LOCALE"])

    def test_profile_json_omits_default_optional_fields_and_rejects_bad_values(self):
        prof = self.profile()
        serialized = profile_json(prof)
        for key in ("paragraph_copy_ratio", "paragraph_ngram", "target_script",
                    "chatter", "locale_punctuation", "speech_quote_pairs", "ignore_prose_numerals"):
            self.assertNotIn(key, serialized["checks"])
        bad = self.settings()
        bad["checks"]["target_script"] = "Latn"
        with self.assertRaises(ChampollionError) as caught:
            validate_profile(bad, "bad.json")
        self.assertEqual(caught.exception.cause, "PROFILE-SCHEMA")
        bad2 = self.settings()
        bad2["checks"]["speech_quote_pairs"] = [["\"", "\""]]
        with self.assertRaises(ChampollionError) as caught2:
            validate_profile(bad2, "bad2.json")
        self.assertEqual(caught2.exception.cause, "PROFILE-SCHEMA")


class CjkChunkingTests(unittest.TestCase):
    def test_cjk_word_counting_and_max_chars_cli(self):
        blocks = ["太阳从东方升起，照亮了宁静的山谷与河岸。" * 3 for _ in range(4)]
        text = "\n\n".join(blocks) + "\n"
        # Previously len(block.split()) was 1, so max_words=80 put everything in 1 packet.
        by_words = chunking.split_text(text, max_words=80)
        self.assertEqual(len(by_words), 4)
        by_chars = chunking.split_text(text, max_chars=70)
        self.assertEqual(len(by_chars), 4)
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "zh.md"
            out_dir = Path(tmp) / "packets"
            src.write_text(text, encoding="utf-8")
            stdout, stderr = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                code = main(["packets", "split", str(src), "--max-chars", "70", "--out", str(out_dir), "--json"])
            self.assertEqual((code, stderr.getvalue()), (0, ""))
            manifest = json.loads(stdout.getvalue())
            self.assertEqual(manifest["max_chars"], 70)
            self.assertEqual(len(manifest["packets"]), 4)
            self.assertIn("chars", manifest["packets"][0])


if __name__ == "__main__":
    unittest.main()


class IndependenceScreenTests(unittest.TestCase):
    def _write(self, root, name, texts):
        d = Path(root) / name
        d.mkdir()
        for stem, text in texts.items():
            (d / f"{stem}.{name}.txt").write_text(text, encoding="utf-8")
        return str(d)

    BASE = ("the old man walked slowly down to the river and sat beside the water thinking "
            "about everything that had happened that long summer ")

    def _paras(self, n, tail=""):
        return "\n\n".join(self.BASE + str(i) + tail for i in range(n)) + "\n"

    def test_near_copies_fail_but_shared_phrases_do_not(self):
        from champollion import independence
        with tempfile.TemporaryDirectory() as root:
            m = self._write(root, "musean", {"p1": self._paras(5)})
            same = self._write(root, "plain", {"p1": self._paras(5)})
            result = independence.screen(m, same)
            self.assertFalse(result["valid"])
            self.assertEqual(result["packets"][0]["near_copy_paragraphs"], [1, 2, 3, 4, 5])
        with tempfile.TemporaryDirectory() as root:
            m = self._write(root, "musean", {"p1": self._paras(5)})
            # a real second translation shares the opening clause but then goes its own way
            mixed = "\n\n".join(
                "the old man walked slowly down to the river and then, tired out, he lowered himself onto the bank "
                f"and stared at the moving water for a good while, remembering how the summer {i} had gone" for i in range(5)) + "\n"
            p = self._write(root, "plain", {"p1": mixed})
            result = independence.screen(m, p)
            self.assertTrue(result["valid"])
            self.assertEqual(result["near_copy"], 0)
            self.assertGreater(result["coverage_median"], 0)

    def test_reports_register_contrast_and_optional_min_contrast_gate(self):
        from champollion import independence
        long_s = "the old man walked slowly down to the river and sat beside the water thinking about everything that had happened that long summer"
        short = "The old man went to the river. He sat by the water. He thought about that long summer. It had been a hard one for him. He did not sleep well."
        with tempfile.TemporaryDirectory() as root:
            m = self._write(root, "musean", {"p1": "\n\n".join(long_s + f" {i}." for i in range(4)) + "\n"})
            p = self._write(root, "plain", {"p1": "\n\n".join(short for _ in range(4)) + "\n"})
            result = independence.screen(m, p)
            self.assertGreater(result["sentence_length_contrast"], 0.5)
            self.assertTrue(result["valid"])
        with tempfile.TemporaryDirectory() as root:
            m = self._write(root, "musean", {"p1": "\n\n".join(long_s + f" {i}." for i in range(4)) + "\n"})
            p = self._write(root, "plain", {"p1": "\n\n".join(long_s.replace("walked", "strolled") + f" {i}." for i in range(4)) + "\n"})
            self.assertFalse(independence.screen(m, p, min_contrast=0.15)["valid"])

    def test_screen_cli_exit_status_and_rewrite_orders(self):
        with tempfile.TemporaryDirectory() as root:
            m = self._write(root, "musean", {"p1": self._paras(4)})
            p = self._write(root, "plain", {"p1": self._paras(4)})
            out = Path(root) / "orders"
            with contextlib.redirect_stdout(io.StringIO()):
                code = main(["packets", "screen", m, p, "--rewrite-orders", str(out), "--json"])
            self.assertEqual(code, 1)
            orders = list(out.glob("*.rewrite.txt"))
            self.assertEqual(len(orders), 1)
            self.assertIn("1, 2, 3, 4", orders[0].read_text())

    def test_screen_refuses_when_no_packet_pairs(self):
        from champollion import independence
        with tempfile.TemporaryDirectory() as root:
            a = self._write(root, "musean", {"a": "x " * 30})
            b = self._write(root, "plain", {"b": "y " * 30})
            with self.assertRaises(ChampollionError):
                independence.screen(a, b)
