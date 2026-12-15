"""Required sections, explicit units and positional alignment."""
from pathlib import Path
from typing import Any, List

from ..findings import Finding
from . import Check, Context, finding


def enabled(profile: Any) -> bool:
    """Return whether structural parity is selected."""
    return profile.checks.structure


def run(ctx: Context) -> List[Finding]:
    """Check required sections and exact declared alignment."""
    result: List[Finding] = []
    stem = Path(ctx.work.path).stem
    if ctx.work.front.get("slug", "") != stem:
        result.append(finding(ctx, "SEG-FRONT-MATTER", "SEG-1",
                              f"slug does not match filename stem {stem!r}",
                              evidence={"expected": stem, "actual": ctx.work.front.get("slug", "")}))
    original = ctx.work.section("Original")
    if original is None:
        result.append(finding(ctx, "SEG-PARITY", "SEG-2", "no Original section"))
    elif not original.units:
        result.append(finding(ctx, "SEG-PARITY", "SEG-1", "Original section has no units",
                              line=original.line))
    else:
        for unit in original.units:
            if not unit.text.strip():
                result.append(finding(ctx, "SEG-PARITY", "SEG-1", "Original unit has empty text",
                                      unit=unit.title, line=unit.line))
    for register in ctx.profile.registers:
        section = ctx.work.register_section(ctx.profile, register.id)
        if section is None:
            if register.required:
                result.append(finding(ctx, "REG-1", "REG-1", f"no {register.label} section",
                                      register=register.id))
            continue
        if not section.units:
            result.append(finding(ctx, "REG-1", "REG-1", f"{register.label} section has no units",
                                  register=register.id, line=section.line))
        for unit in section.units:
            if not unit.text.strip():
                result.append(finding(ctx, "REG-1", "REG-1", f"{register.label} unit has empty text",
                                      unit=unit.title, register=register.id, line=unit.line))
        if original is None:
            continue
        expected = [u.title for u in original.units]
        actual = [u.title for u in section.units]
        if register.alignment == "same-units" and expected != actual:
            index = next((i for i, pair in enumerate(zip(expected, actual))
                          if pair[0] != pair[1]), min(len(expected), len(actual)))
            wanted = expected[index] if index < len(expected) else "<end>"
            found = actual[index] if index < len(actual) else "<end>"
            result.append(finding(ctx, "SEG-PARITY", "SEG-2",
                                  f"{register.label} unit {index + 1}: expected {wanted!r}, found {found!r}",
                                  unit=wanted if wanted != "<end>" else found,
                                  register=register.id,
                                  line=section.units[index].line if index < len(actual) else section.line,
                                  evidence={"expected": expected, "actual": actual, "position": index + 1}))
        elif register.alignment == "by-position" and len(expected) != len(actual):
            result.append(finding(ctx, "SEG-PARITY", "SEG-7",
                                  f"{register.label} unit count differs from Original: {len(actual)} != {len(expected)}",
                                  register=register.id, line=section.line,
                                  evidence={"expected": len(expected), "actual": len(actual)}))
    # Structural formatting hygiene: catch monolithic unsplit dumps, merged heading/prose paragraphs,
    # and raw title-page boilerplate left inside section bodies.
    sections_to_check = [("original", "Original", original)] if original is not None else []
    for register in ctx.profile.registers:
        sec = ctx.work.register_section(ctx.profile, register.id)
        if sec is not None:
            sections_to_check.append((register.id, register.label, sec))
    for reg_id, label, sec in sections_to_check:
        if len(sec.units) == 1:
            unit = sec.units[0]
            if len(unit.text) >= _MONOLITHIC_CHARS:
                unmarked = _unmarked_structural_headings(unit.text)
                if len(unmarked) >= 3:
                    result.append(finding(
                        ctx, "SEG-UNMARKED-STRUCTURE", "SEG-1",
                        f"{label}: single {len(unit.text) // 1000} KB unit contains {len(unmarked)} unmarked "
                        f"structural headings (e.g. {unmarked[0]!r}); split into ### units and #### subheadings",
                        unit=unit.title,
                        register=None if reg_id == "original" else reg_id,
                        line=unit.line,
                        evidence={"chars": len(unit.text), "unmarked_count": len(unmarked), "sample": unmarked[:5]},
                    ))
        for unit in sec.units:
            for offset, head_line in _merged_heading_paragraphs(unit.text):
                result.append(finding(
                    ctx, "SEG-MERGED-HEADING", "SEG-1",
                    f"{label}: heading {head_line!r} is joined to body prose without a blank line; "
                    f"separate as a #### subheading",
                    unit=unit.title,
                    register=None if reg_id == "original" else reg_id,
                    line=unit.line + offset,
                    evidence={"heading": head_line},
                ))
        if sec.units:
            first_unit = sec.units[0]
            boiler = _title_page_boilerplate(first_unit.text)
            if boiler is not None:
                result.append(finding(
                    ctx, "SEG-TITLE-DEBRIS", "SEG-1",
                    f"{label}: opening paragraph looks like raw title-page boilerplate ({boiler!r})",
                    unit=first_unit.title,
                    register=None if reg_id == "original" else reg_id,
                    line=first_unit.line,
                    evidence={"boilerplate": boiler},
                ))
    return result


import re as _re

_MONOLITHIC_CHARS = 40_000
_UNMARKED_HEADING = _re.compile(
    r"^(?:§\s*\d+[\.\s]|"
    r"(?:Chapter|Book|Part|Section|Kapitel|Abschnitt|CHAPITRE|LIVRE|Глава|Часть|Capítulo|Parte)\s+[IVXLCDM\d]+[\.\s:]|"
    r"(?:Erster|Zweiter|Dritter|Erstes|Zweites|Drittes|Viertes|Fünftes|Sechstes)\s+(?:Teil|Abschnitt|Kapitel)\.?)"
)
_MERGED_HEAD = _re.compile(
    r"^(?:§\s*\d+\.\s+\S.{1,100}$|"
    r"(?:Глава|Часть|Chapter|Part|Book|Capítulo|Parte|Libro)\s+(?:[\dIVXLCDM]+|One|Two|Three|Four|Five|Six|Seven|Eight|Nine|Ten|первая|вторая|третья|четвертая|четвёртая|пятая|шестая|primera|segunda|tercera)(?:[\.\s:].{0,70})?$|"
    r"[IVXLCDM]{1,5}\.\s+[A-ZА-ЯЁ][A-ZА-ЯЁ\s,.'’\-]{2,70}$)"
)
_TITLE_CONNECTOR = _re.compile(r"^(?:by|von|de|par|por)$", _re.I)


def _unmarked_structural_headings(text: str) -> List[str]:
    found: List[str] = []
    for para in text.split("\n\n"):
        s = para.strip()
        if not s or s.startswith("#"):
            continue
        first = s.splitlines()[0].strip()
        if len(first) <= 140 and _UNMARKED_HEADING.match(first):
            found.append(first[:80])
    return found


def _merged_heading_paragraphs(text: str) -> List[tuple[int, str]]:
    hits: List[tuple[int, str]] = []
    line_no = 1
    for raw in text.split("\n\n"):
        s = raw.strip()
        if s and not s.startswith("#") and "\n" in s:
            lines = [ln.strip() for ln in s.splitlines() if ln.strip()]
            if len(lines) >= 2 and len(lines[0]) <= 85 and _MERGED_HEAD.match(lines[0]) and len(lines[-1]) > 60:
                hits.append((line_no, lines[0][:80]))
        line_no += raw.count("\n") + 2
    return hits


def _title_page_boilerplate(text: str):
    for para in text.split("\n\n"):
        s = para.strip()
        if not s or s.startswith("#"):
            continue
        lines = [ln.strip() for ln in s.splitlines() if ln.strip()]
        if len(lines) == 3 and len(lines[0]) <= 80 and _TITLE_CONNECTOR.match(lines[1]) and len(lines[2]) <= 80:
            return " / ".join(lines)
        return None
    return None


CHECK = Check("structure", enabled, run)
