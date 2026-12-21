"""`source compare`: a transcription that names one printing and follows another is seen only beside a second witness."""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from champollion import witness
from champollion.cli import main
from champollion.findings import ChampollionError

# Synthetic wording: the defect class (a transcription carrying another printing's words) in a made-up letter.
WORK = """---
slug: letters
---

## Original

### Letter I

Il vous est permis, mon cher ami, d’attendre une fleur qui fleurit tous les jours[^1]. Il s’en alla travailler sa terre.

[^1]: Note que le second témoin ne donne pas.

### Letter II

Je connoissois le maître de la maison, et sa maison étoit en paix.

## Plain translation

### Letter I

Not compared.
"""
PRINTED = """AVIS DU LIBRAIRE

Il vous est permis, mon cher ami, d'espérer une fleur qui périt tous les jours. Il s'en alla travail-
ler ses terres. Je connoissois le maître de la maison, et sa maison étoit en paix. FIN.
"""
FAITHFUL = PRINTED.replace("espérer", "attendre").replace("périt", "fleurit").replace("ses terres", "sa terre")


class SourceCompareTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.work = self.write("work.md", WORK)

    def write(self, name, text):
        path = self.root / name
        path.write_text(text, encoding="utf-8")
        return str(path)

    def run_cli(self, *argv):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = main(["source", "compare", *argv])
        return code, out.getvalue()

    def test_words_of_another_printing_are_listed_with_their_unit(self):
        result = witness.compare(self.work, self.write("w.txt", PRINTED), start="Il vous", end="en paix")
        self.assertEqual([(v["unit"], v["original"], v["witness"]) for v in result["variants"]],
                         [("Letter I", "attendre", "espérer"), ("Letter I", "fleurit", "périt"), ("Letter I", "sa terre", "ses terres")])
        self.assertTrue(result["valid"])  # a diagnostic: it never fails unless a limit is declared

    def test_a_faithful_witness_has_no_variants(self):
        result = witness.compare(self.work, self.write("w.txt", FAITHFUL), start="Il vous", end="en paix")
        self.assertEqual((result["variants"], result["unaligned"], result["changed_per_1000"]), ([], [], 0.0))

    def test_front_and_back_matter_is_named_not_counted(self):
        result = witness.compare(self.work, self.write("w.txt", FAITHFUL))
        self.assertEqual(result["variants"], [])
        self.assertEqual([u["witness_words"] for u in result["unaligned"]], [3, 1])
        titled = witness.compare(self.work, self.write("t.txt", FAITHFUL.replace("Je connoissois", "LETTRE II. Je connoissois")))
        self.assertEqual((titled["variants"], [u["witness"] for u in titled["unaligned"]]), ([], ["AVIS DU LIBRAIRE", "LETTRE II", "FIN"]))

    def test_declared_spelling_and_accents_are_not_variants(self):
        modern = self.write("w.txt", FAITHFUL.replace("connoissois", "connaissais").replace("étoit", "etait"))
        self.assertEqual(len(witness.compare(self.work, modern, start="Il vous", end="en paix")["variants"]), 2)
        folded = witness.compare(self.work, modern, start="Il vous", end="en paix", folds=["oi=ai"])
        self.assertEqual(folded["variants"], [])

    def test_ocr_noise_is_dropped_only_on_request(self):
        noisy = self.write("w.txt", FAITHFUL.replace("maître", "maîlre").replace("mon cher", "mon paix"))
        full = witness.compare(self.work, noisy, start="Il vous", end="en paix")
        self.assertEqual([v["witness"] for v in full["variants"]], ["paix", "maîlre"])
        self.assertEqual([v["witness"] for v in witness.compare(self.work, noisy, start="Il vous", end="en paix", ocr=True)["variants"]], ["paix"])

    def test_limit_and_exit_status(self):
        printed, faithful = self.write("p.txt", PRINTED), self.write("f.txt", FAITHFUL)
        span = ("--start", "Il vous", "--end", "en paix", "--max-per-1000", "5", "--json")
        code, out = self.run_cli(self.work, printed, *span)
        self.assertEqual((code, json.loads(out)["valid"]), (1, False))
        self.assertEqual(self.run_cli(self.work, faithful, *span)[0], 0)
        self.assertIn("[attendre → espérer]", self.run_cli(self.work, printed)[1])

    def test_named_input_errors(self):
        w = self.write("w.txt", PRINTED)
        for kwargs, message in (({"start": "Nowhere"}, "is not in"), ({"folds": ["oi"]}, "OLD=NEW")):
            with self.assertRaisesRegex(ChampollionError, message):
                witness.compare(self.work, w, **kwargs)
        with self.assertRaisesRegex(ChampollionError, "no words"):
            witness.compare(self.work, self.write("empty.txt", " \n"))


if __name__ == "__main__":
    unittest.main()
