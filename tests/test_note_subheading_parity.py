"""SEG-NOTE-PARITY and SEG-SUBHEADING: named footnotes and #### subheadings survive translation."""
import tempfile
import unittest
from pathlib import Path

from champollion.checks import Context, structure
from champollion.format import parse_work
from champollion.notes import named_note_mismatch
from champollion.profile import load_profile

ROOT = Path(__file__).resolve().parents[1]
PROFILE = load_profile(ROOT / "profiles" / "mouseia.json")
SOURCE = """#### De la curiosité de l’âme

Notre âme est faite pour penser[^1], c’est-à-dire pour apercevoir[^2].

[^1]: Voyez le livre premier.

[^2]: *Ibid.*"""
GOOD = """#### On the Curiosity of the Soul

Our soul is made to perceive[^2], that is, to think[^1].

[^1]: See the first book.

[^2]: *Ibid.*"""


class NoteAndSubheadingParityTests(unittest.TestCase):
    def codes(self, target, *, language="fr"):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "sample.md"
        path.write_text(f"---\nslug: sample\nlanguage: {language}\n---\n\n## Original\n\n### Essay\n\n{SOURCE}\n\n## Mouseia translation\n\n### Essay\n\n{target}\n\n"
                        f"## Plain English translation\n\n### Essay\n\n{GOOD}\n", encoding="utf-8")
        ctx = Context(work=parse_work(str(path)), profile=PROFILE, root=tmp.name, today="2026-12-21", sources={}, line_for_unit={})
        return [(f.code, f.register) for f in structure.run(ctx) if f.code in ("SEG-NOTE-PARITY", "SEG-SUBHEADING")]

    def test_calls_may_move_inside_a_sentence(self):
        self.assertEqual(self.codes(GOOD), [])

    def test_call_before_a_colon_is_a_call(self):
        source = "Il fit deux choses[^4]: il combattit.\n\n[^4]: Appien."
        self.assertIsNone(named_note_mismatch(source, "He did two things[^4]: he fought.\n\n[^4]: Appian."))
        self.assertEqual(named_note_mismatch(source, "He did two things: he fought.\n\n[^4]: Appian.")["missing"], ["4"])

    def test_lost_call(self):
        self.assertEqual(self.codes(GOOD.replace("think[^1]", "think")), [("SEG-NOTE-PARITY", "musean")])

    def test_lost_note_line(self):
        self.assertEqual(self.codes(GOOD.replace("\n\n[^2]: *Ibid.*", "")), [("SEG-NOTE-PARITY", "musean")])

    def test_empty_note_and_reordered_notes_are_named(self):
        self.assertEqual(named_note_mismatch(SOURCE, GOOD.replace("See the first book.", ""))["kind"], "empty")
        swapped = "a[^1] b[^2]\n\n[^2]: x\n\n[^1]: y"
        self.assertTrue(named_note_mismatch("a[^1] b[^2]\n\n[^1]: y\n\n[^2]: x", swapped)["order"])

    def test_merged_subheading(self):
        self.assertEqual(self.codes(GOOD.replace("#### ", "")), [("SEG-SUBHEADING", "musean")])

    def test_untranslated_subheading(self):
        left = GOOD.replace("On the Curiosity of the Soul", "De la curiosité de l’âme")
        self.assertEqual(self.codes(left), [("SEG-SUBHEADING", "musean")])
        self.assertEqual(self.codes(left, language="en"), [])  # a same-language modernization may keep a heading


if __name__ == "__main__":
    unittest.main()
