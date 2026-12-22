"""Tests for structural formatting, raw inline footnote, and citation-leak gates."""
import tempfile
import unittest
from pathlib import Path

from champollion.checks import Context
from champollion.checks import hygiene, structure
from champollion.format import parse_work
from champollion.profile import load_profile


ROOT = Path(__file__).resolve().parents[1]
PROFILE = load_profile(ROOT / "profiles" / "mouseia.json")


def _ctx(testcase: unittest.TestCase, text: str, *, slug: str = "sample") -> Context:
    tmp = tempfile.TemporaryDirectory()
    testcase.addCleanup(tmp.cleanup)
    p = Path(tmp.name) / f"{slug}.md"
    p.write_text(text, encoding="utf-8")
    work = parse_work(str(p))
    return Context(work=work, profile=PROFILE, root=tmp.name, today="2026-12-15", sources={}, line_for_unit={})


class StructuralFormattingGateTests(unittest.TestCase):
    def test_flags_monolithic_unmarked_structure(self):
        filler = "Dies ist ein längerer philosophischer Absatz über das Sein und die Zeit. " * 120
        body = "\n\n".join([
            "§ 1. Erster Abschnitt.", filler,
            "§ 2. Zweiter Abschnitt.", filler,
            "§ 3. Dritter Abschnitt.", filler,
            "§ 4. Vierter Abschnitt.", filler,
            "§ 5. Fünfter Abschnitt.", filler,
        ])
        doc = f"""---
slug: sample
language: de
---
## Original

### 001 Complete Text

{body}

## Mouseia translation

### 001 Complete Text

{body}

## Plain English translation

### 001 Complete Text

{body}
"""
        findings = structure.run(_ctx(self, doc))
        codes = [f.code for f in findings]
        self.assertIn("SEG-UNMARKED-STRUCTURE", codes)

    def test_flags_merged_heading_prose(self):
        doc = """---
slug: sample
language: ru
---
## Original

### 001 Sample

Глава I
Марья Александровна Москалева, конечно, первая дама в Мордасове, и в этом не может быть никакого сомнения.

## Mouseia translation

### 001 Sample

Chapter I
Marya Alexandrovna Moskaleva is, of course, the first lady in Mordasov, and there can be no doubt about it.

## Plain English translation

### 001 Sample

#### Chapter I

No one can doubt that Maria Alexandrovna Moskaleva is the leading lady of Mordasov.
"""
        findings = structure.run(_ctx(self, doc))
        merged = [f for f in findings if f.code == "SEG-MERGED-HEADING"]
        self.assertEqual(len(merged), 2)

    def test_flags_a_unit_that_repeats_its_own_heading(self):
        doc = """---
slug: sample
language: fr
---
## Original

### Chapter IV

CHAPITRE IV.

Des Gaulois et de Pyrrhus.

## Mouseia translation

### Chapter IV

The Gauls. Pyrrhus.

## Plain English translation

### Chapter IV

Chapter four of the war opens with the Gauls.

Then comes Pyrrhus.
"""
        found = [f for f in structure.run(_ctx(self, doc)) if f.code == "SEG-REPEATED-HEADING"]
        self.assertEqual([(f.severity, f.evidence["heading"]) for f in found], [("warning", "CHAPITRE IV.")])
        for line, title, hit in (("第四章", "Chapter IV", True), ("CAPÍTULO PRIMERO", "Chapter I", True), ("Preface.", "Preface", True),
                                 ("Book lovers.", "Chapter I", False), ("Of the Gauls", "Chapter IV", False)):
            self.assertEqual(structure._repeated_unit_heading(title, line + "\n\nText.") is not None, hit, line)
        self.assertIsNone(structure._repeated_unit_heading("Amen", "Amen"))

    def test_flags_italics_that_turn_over_inside_a_paragraph(self):
        flipped = ("He wrote: *I speak here of political virtue; and* not at all of revealed truth*. The next chapter has a note; the author "
                   "defined his virtue as* love of country*. He defines that as* love of equality*. The book rests on these.*")
        self.assertEqual(len(structure._flipped_italics("First line.\n" + flipped)), 1)
        self.assertEqual(structure._flipped_italics("First line.\n" + flipped)[0][0], 1)
        for text in ("*What I call* virtue *in a republic is love of country; it is* political *virtue.*", "He read *Emile*, *Candide*. Then *Zadig*.",
                     "The deities and genii. * * * Thus their temple. * * * It stood.", "In the collection of *Stobaeus*[^3]*.*", "**Bold**, *one*, *two*."):
            self.assertEqual(structure._flipped_italics(text), [], text)

    def test_flags_title_page_boilerplate(self):
        doc = """---
slug: sample
language: de
---
## Original

### Opening

Sein und Zeit
von
Martin Heidegger (Marburg a. L.).

Haben wir heute eine Antwort auf die Frage?

## Mouseia translation

### Opening

Being and Time
by
Martin Heidegger.

Do we today have an answer to the question?

## Plain English translation

### Opening

Do we have an answer to the question today?
"""
        findings = structure.run(_ctx(self, doc))
        boiler = [f for f in findings if f.code == "SEG-TITLE-DEBRIS"]
        self.assertEqual(len(boiler), 2)

    def test_flags_raw_inline_footnotes_and_accepts_named_footnotes(self):
        bad = """---
slug: sample
language: de
---
## Original

### Unit 1

Ein Satz mit Anmerkung.¹

1) Plato, Sophistes 244 a.

Ein zweiter Satz mit Anmerkung.²

2) Aristoteles, Met. B 4.

## Mouseia translation

### Unit 1

A sentence with a note.¹

1) Plato, Sophist 244a.

A second sentence with a note.²

2) Aristotle, Met. B 4.

## Plain English translation

### Unit 1

A sentence with a note.[^1]

[^1]: Plato, Sophist 244a.

A second sentence with a note.[^2]

[^2]: Aristotle, Met. B 4.
"""
        findings = hygiene.run(_ctx(self, bad))
        self.assertTrue(any(f.code == "VER-RAW-FOOTNOTES" and f.register == "musean" for f in findings))
        self.assertFalse(any(f.register == "plain" and f.code in ("VER-RAW-FOOTNOTES", "VER-DEBRIS") for f in findings))

    def test_flags_german_citation_leaks_in_english_translation(self):
        doc = """---
slug: sample
language: de
---
## Original

### Unit 1

Vgl. dazu a. a. O. S. 180 f.

## Mouseia translation

### Unit 1

Cf. on this op. cit., pp. 180f.

## Plain English translation

### Unit 1

Vgl. Kant, a. a. O. S. 180 f.
"""
        findings = hygiene.run(_ctx(self, doc))
        leaks = [f for f in findings if f.code == "VER-SOURCE-CITE-LEAK"]
        self.assertEqual(len(leaks), 1)
        self.assertEqual(leaks[0].register, "plain")


    def test_clean_structured_work_passes_zero_findings(self):
        clean = """---
slug: sample
language: de
---
## Original

### Opening

Einleitender Absatz.[^1]

[^1]: Plato, Sophistes 244 a.

### Introduction, Chapter I

#### § 1. Die Notwendigkeit der Frage.

Die genannte Frage ist heute in Vergessenheit gekommen.

## Mouseia translation

### Opening

An opening paragraph.[^1]

[^1]: Plato, Sophist 244a.

### Introduction, Chapter I

#### § 1. The necessity of the question.

The question named above has fallen into oblivion today.

## Plain English translation

### Opening

An opening paragraph.[^1]

[^1]: Plato, Sophist 244a.

### Introduction, Chapter I

#### § 1. Why the question must be asked again.

This question has been forgotten today.
"""
        ctx = _ctx(self, clean)
        self.assertEqual(structure.run(ctx), [])
        self.assertEqual(hygiene.run(ctx), [])


if __name__ == "__main__":
    unittest.main()
