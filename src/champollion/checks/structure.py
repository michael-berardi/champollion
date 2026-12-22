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
        if original is not None and register.alignment == "same-units" and expected == actual:
            result.extend(_inner_parity(ctx, register, original, section))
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
            repeated = _repeated_unit_heading(unit.title, unit.text)
            if repeated is not None:
                result.append(finding(
                    ctx, "SEG-REPEATED-HEADING", "SEG-1",
                    f"{label}: the unit opens with its own printed heading ({repeated!r}); the unit title already shows it",
                    severity="warning",
                    unit=unit.title,
                    register=None if reg_id == "original" else reg_id,
                    line=unit.line,
                    evidence={"heading": repeated},
                ))
            for offset, sample in _flipped_italics(unit.text):
                result.append(finding(
                    ctx, "SEG-ITALIC-FLIP", "SEG-1",
                    f"{label}: italics look inverted from {sample!r} on (runs open before punctuation or a space); "
                    f"compare the paragraph with the printing",
                    severity="warning",
                    unit=unit.title,
                    register=None if reg_id == "original" else reg_id,
                    line=unit.line + offset,
                    evidence={"sample": sample},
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

from ..notes import named_note_mismatch

_SUBHEADING = _re.compile(r"^(#{4,6}) +(.+?)[ \t]*$", _re.M)


def _same_language(ctx: Context) -> bool:
    """True when the source and target are known to be one language (a modernization keeps some headings)."""
    source = (ctx.profile.source or {}).get("tag") or ctx.work.front.get("language", "")
    target = (ctx.profile.target or {}).get("tag") or ""
    return bool(source and target) and source.split("-")[0].lower() == target.split("-")[0].lower()


def _inner_parity(ctx: Context, register: Any, original: Any, section: Any) -> List[Finding]:
    """Named footnotes and subheadings of each unit, compared with the Original (unit titles already agree)."""
    found: List[Finding] = []
    for source, target in zip(original.units, section.units):
        where = {"unit": source.title, "register": register.id, "line": target.line}
        gap = named_note_mismatch(source.text, target.text)
        if gap is not None:
            what = {"calls": "footnote calls differ from the Original", "notes": "footnote lines differ from the Original",
                    "empty": "a footnote is empty"}[gap["kind"]]
            keys = ", ".join(f"[^{k}]" for k in (gap["missing"] or gap["extra"])[:6]) or "order"
            found.append(finding(ctx, "SEG-NOTE-PARITY", "SEG-5", f"{register.label}: {what} ({keys})", evidence=gap, **where))
        want, have = _SUBHEADING.findall(source.text), _SUBHEADING.findall(target.text)
        if [level for level, _ in want] != [level for level, _ in have]:
            found.append(finding(ctx, "SEG-SUBHEADING", "SEG-2",
                                 f"{register.label}: {len(have)} subheading(s) for {len(want)} in the Original",
                                 severity="warning", evidence={"expected": len(want), "actual": len(have)}, **where))
        elif not _same_language(ctx):
            same = [a for (_, a), (_, b) in zip(want, have) if a == b and len(_re.findall(r"[^\W\d_]{2,}", a)) >= 3]
            if same:
                found.append(finding(ctx, "SEG-SUBHEADING", "SEG-2",
                                     f"{register.label}: {len(same)} subheading(s) left in the source language (e.g. {same[0]!r})",
                                     severity="warning", evidence={"untranslated": same[:10]}, **where))
    return found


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


_PRINTED_HEADING = _re.compile(
    r"(?:chapter|chapitre|cap[ií]tulo|capitolo|kapitel|book|livre|libro|buch|letter|lettre|carta|brief|part|partie|parte|teil|canto|chant)"
    r"\s+(?:[ivxlcdm]+|\d+|premier|premi[eè]re|primer[oa]|primo|prima|the first|first)\s*[.:]?"
    r"|第[一二三四五六七八九十百零〇\d]+[章卷编篇部封回]", _re.I)


def _repeated_unit_heading(title: str, text: str):
    """The first paragraph when it is only the unit's own number or title again, as the page printed it."""
    first = text.strip().split("\n\n", 1)
    line = first[0].strip()
    if len(first) < 2 or "\n" in line or line.startswith("#") or len(line) > 60:
        return None
    bare = lambda s: " ".join(_re.findall(r"\w+", s)).casefold()
    return line if _PRINTED_HEADING.fullmatch(line) or (bare(line) and bare(line) == bare(title)) else None


_CALL = _re.compile(r"\[\^[^\]\s]+\]:?")
_OMISSION = _re.compile(r"\*(?:\s+\*)+")  # "* * *", printed for words left out
_FLIPPED_OPENING = _re.compile(r"[.,;:)]?\s")


def _flipped_italics(text: str) -> List[tuple[int, str]]:
    """Paragraphs whose italics turned over: from some point on the roman words are marked and the italic ones are not. A
    transcription does this when a run is closed at a page break and the next page toggles it again. One odd opening can be
    an italic full stop, so two are needed."""
    hits: List[tuple[int, str]] = []
    for number, raw in enumerate(text.split("\n")):
        line = _OMISSION.sub("", _CALL.sub("", raw)).replace("**", "")
        marks = [m.end() for m in _re.finditer(r"\*", line)]
        if len(marks) < 4 or len(marks) % 2:
            continue
        odd = [at for at in marks[::2] if _FLIPPED_OPENING.match(line, at)]
        if len(odd) >= 2:
            hits.append((number, line[max(0, odd[0] - 30):odd[0] + 20].strip()))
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
