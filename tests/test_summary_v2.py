"""Tests for champollion-summary/2 schema, navigation, paragraphs, and /1 backward compatibility."""
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from champollion.summary import basis_hash, ending_problem, load_work, summary_prompt_spec, validate


PROFILE = SimpleNamespace(registers=[SimpleNamespace(id="plain", sections=["Plain English translation"])])


def make_work(tmp: Path, units: list[tuple[str, str]], slug="ode"):
    body = "\n\n".join(f"### {lbl}\n\n{txt}" if lbl else txt for lbl, txt in units)
    p = tmp / f"{slug}.md"
    p.write_text(
        f"---\nslug: {slug}\ntitle: Test Work\nauthor: Test Author\n---\n\n"
        f"## Plain English translation\n\n{body}\n",
        encoding="utf-8",
    )
    return load_work(p), body


class SummaryV2Tests(unittest.TestCase):
    def test_v2_miniature_with_no_ideas_or_unit_prose_is_valid(self):
        with tempfile.TemporaryDirectory() as td:
            work, body = make_work(Path(td), [("", "Do not ask what end the gods have set. Strain the wine and seize today.")])
            obj = {
                "schema": "champollion-summary/2",
                "work": "ode",
                "title": "Test Work",
                "author": "Test Author",
                "basis": {"register": "plain", "sha256": basis_hash(body), "units": 1, "unit_sha256": [basis_hash(body)]},
                "aid": "Editorial summary.",
                "generated": "2026-12-15",
                "review": {"status": "reviewed", "by": "Editor", "date": "2026-12-15", "notes": "Reviewed."},
                "summary": {
                    "blurb": "In eight lines, the poet urges his friend to strain the wine and leave the future to the gods.",
                    "overview": "After warning against predictions, the poem makes one it knows will come true. Even the advice to seize today costs a piece of it.",
                    "key_facts": {},
                    "key_ideas": [],
                    "navigation": {"mode": "none"},
                    "units": [{"n": 1, "label": "", "ideas": []}],
                    "figures": [],
                    "terms": [],
                    "passages": [],
                },
                "index": {
                    "genres": ["lyric-poetry"], "forms": ["ode"], "themes": ["mortality"],
                    "concepts": [], "people": [], "places": [], "period": "Augustan Rome",
                    "keywords": [], "related": [],
                },
            }
            findings = validate(obj, work, PROFILE)
            self.assertEqual([f for f in findings if f.severity == "error"], [])

    def test_v2_multi_paragraph_and_spoiler_overview_and_ranges(self):
        with tempfile.TemporaryDirectory() as td:
            u1 = "The council meets in winter."
            u2 = "The envoy departs at dawn."
            u3 = "The city falls before spring."
            work, body = make_work(Path(td), [("Book I", u1), ("Book II", u2), ("Book III", u3)], slug="chronicle")
            obj = {
                "schema": "champollion-summary/2",
                "work": "chronicle",
                "title": "Test Work",
                "author": "Test Author",
                "basis": {
                    "register": "plain",
                    "sha256": basis_hash(body),
                    "units": 3,
                    "unit_sha256": [basis_hash(u1), basis_hash(u2), basis_hash(u3)],
                },
                "aid": "Editorial summary.",
                "generated": "2026-12-15",
                "review": {"status": "reviewed", "by": "Editor", "date": "2026-12-15", "notes": "Reviewed."},
                "summary": {
                    "blurb": "A three-book chronicle tracing a winter council that fails to stop a siege.",
                    "gist": "Watch how each delay narrows the city's choices.",
                    "overview": "A winter council meets under pressure.\n\nIts compromise sends an envoy too late to alter the outcome.",
                    "spoiler_overview": "The envoy is turned back at the river.\n\nBefore spring arrives, the walls give way.",
                    "context": "Written a decade after the siege.\n\nIts account draws on surviving council minutes.",
                    "key_facts": {},
                    "key_ideas": [{"id": "indecision", "title": "The cost of delay", "explanation": "Postponing a hard choice hands the timetable to the enemy.", "units": [1, 2]}],
                    "navigation": {
                        "mode": "ranges",
                        "entries": [
                            {"title": "The winter embassies", "from": 1, "to": 2, "summary": "Deliberation gives way to a belated mission."},
                            {"title": "The siege", "from": 3, "to": 3, "summary": "The defenses collapse before spring."},
                        ],
                    },
                    "units": [
                        {"n": 1, "label": "Book I", "ideas": ["indecision"]},
                        {"n": 2, "label": "Book II", "ideas": ["indecision"]},
                        {"n": 3, "label": "Book III", "ideas": []},
                    ],
                    "figures": [],
                    "terms": [],
                    "passages": [{"unit": 3, "text": "The city falls before spring.", "why": "Closes the arc on the exact deadline the council ignored."}],
                },
                "index": {
                    "genres": ["history"], "forms": ["chronicle"], "themes": ["war", "politics"],
                    "concepts": [], "people": [], "places": [], "period": "", "keywords": [], "related": [],
                },
            }
            self.assertEqual([f for f in validate(obj, work, PROFILE) if f.severity == "error"], [])

            # Overlapping ranges must fail
            obj["summary"]["navigation"]["entries"][1]["from"] = 2
            errs = [f.code for f in validate(obj, work, PROFILE) if f.severity == "error"]
            self.assertIn("SUM-NAV", errs)

    def test_multi_paragraph_ending_problem_catches_first_paragraph_cutoff(self):
        self.assertEqual(ending_problem("First paragraph ends cleanly.\n\nSecond paragraph too.", True), "")
        self.assertNotEqual(ending_problem("First paragraph cut off,\n\nSecond paragraph ends.", True), "")
        self.assertNotEqual(ending_problem("First paragraph without period\n\nSecond paragraph ends.", True), "")

    def test_v1_schema_remains_strict(self):
        s1 = summary_prompt_spec(1)
        s2 = summary_prompt_spec(2)
        self.assertEqual(s1["properties"]["summary"]["properties"]["key_ideas"]["minItems"], 3)
        self.assertEqual(s2["properties"]["summary"]["properties"]["key_ideas"]["minItems"], 0)
        self.assertIn("navigation", s2["properties"]["summary"]["properties"])
        self.assertNotIn("navigation", s1["properties"]["summary"]["properties"])


if __name__ == "__main__":
    unittest.main()
