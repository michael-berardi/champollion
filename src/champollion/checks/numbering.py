"""Declared ordered reference-marker support and line-for-line checking."""
import re
from typing import Any, List, Optional, Union

from ..findings import ChampollionError, Finding
from . import Check, Context, finding, gate_status, house_sections, source_record

SUPPORTED_NOTATIONS = ("leading-number", "decimal", "cjk-decimal", "bracket-decimal",
                       "bracket-number", "parenthesis-decimal", "section-sign", "bare-number",
                       "word-number", "double-danda", "folio", "bekker")

_UNAMBIGUOUS_MONTHS = (
    "january|february|april|june|july|september|october|november|december|"
    "enero|febrero|marzo|abril|mayo|junio|julio|agosto|septiembre|setiembre|octubre|noviembre|diciembre|"
    "janvier|février|fevrier|avril|juin|juillet|août|aout|septembre|octobre|novembre|décembre|decembre|"
    "januar|februar|märz|marz|juni|juli|oktober|dezember"
)
_AMBIGUOUS_MONTHS = "march|may|august|mars|mai"
_PROSE_DATE_AFTER = re.compile(
    rf"^(?:[ \t]+(?:de[ \t]+)?(?:{_UNAMBIGUOUS_MONTHS})\b"
    rf"|[ \t]+(?:{_AMBIGUOUS_MONTHS})[ \t]+\d{{4}}\b"
    rf"|[ \t]*[年月日])",
    re.IGNORECASE,
)
_ORDINAL_AFTER = re.compile(r"^[ºª]")


def _notation_id(name: str) -> str:
    aliases = {"N.": "leading-number", "N.N": "decimal", "[N.N]": "bracket-decimal",
               "[N]": "bracket-number", "(N.N)": "parenthesis-decimal", "§ N": "section-sign",
               "NNN": "bare-number", "[<word> N]": "word-number", "॥…॥": "double-danda",
               "[17b]": "folio", "[Bekker 1447a line 8]": "bekker"}
    return aliases.get(name, name.lower())


def _selected(notation: Optional[Union[str, List[str]]]) -> tuple:
    if notation is None or notation == "auto":
        # Keep auto backward-compatible (exclude cjk-decimal unless explicitly requested).
        return tuple(n for n in SUPPORTED_NOTATIONS if n != "cjk-decimal"), []
    names = [s.strip() for s in notation.split(",")] if isinstance(notation, str) else notation
    if not isinstance(names, (list, tuple)) or not all(isinstance(n, str) for n in names):
        return (), [repr(notation)]
    ids = tuple(_notation_id(name) for name in names)
    return ids, [name for name, ident in zip(names, ids) if ident not in SUPPORTED_NOTATIONS]


def extract_markers(text: str, notation: Optional[Union[str, List[str]]] = None,
                    ignore_prose_numerals: bool = False) -> List[str]:
    """Return supported marker lexemes in order, refusing unknown notation."""
    selected, unsupported = _selected(notation)
    if unsupported:
        raise ChampollionError("unsupported numbering notation: " + ", ".join(unsupported), cause="SEG-NUMBERING")
    patterns = {
        "leading-number": r"^[ \t]*\d+\.(?!\d)",
        "decimal": r"^[ \t]*\d+(?:\.\d+)+(?:\.(?!\d))?(?=\s|$)",
        "cjk-decimal": r"^[ \t]*\d+(?:\.\d+)+(?:\.(?!\d))?(?=\s|$|[\u3400-\u9fff\u3040-\u30ff])",
        "bracket-decimal": r"\[\d+(?:\.\d+)+\]",
        "bracket-number": r"\[\d+\]",
        "parenthesis-decimal": r"\(\d+(?:\.\d+)+\)",
        "section-sign": r"§[ \t]*\d+(?:\.\d+)*",
        "bare-number": r"^[ \t]*\d+(?=[ \t]+|$)",
        "word-number": r"\[[^\W\d_]+[ \t]+\d+\]",
        "double-danda": r"॥[^॥\n]+॥",
        "folio": r"\[\d+[a-zA-Z]\]",
        "bekker": r"\[Bekker[ \t]+\d+[ab][ \t]+line[ \t]+\d+\]",
    }
    hits = []
    clean = re.sub(r"<!--[\s\S]*?-->", "", text)
    for name in selected:
        for match in re.finditer(patterns[name], clean, flags=re.M):
            if ignore_prose_numerals:
                tail = clean[match.end():match.end() + 32]
                token = match.group(0).strip()
                if name == "leading-number" and _ORDINAL_AFTER.match(tail):
                    continue
                if name == "bare-number":
                    val = int(token)
                    if _PROSE_DATE_AFTER.match(tail) and (val <= 31 or tail.lstrip().startswith(("年", "月", "日"))):
                        continue
            hits.append((match.start(), match.end(), match.group(0).strip()))
    # Prefer the longest match at a position; numeric-prefix patterns overlap.
    hits.sort(key=lambda hit: (hit[0], -hit[1]))
    result = []
    last_end = -1
    for start, end, marker in hits:
        if start >= last_end:
            result.append(marker)
            last_end = end
    return result


def _policy(ctx: Context) -> tuple:
    record = source_record(ctx) or {}
    policy = record.get("numbering", {})
    if not isinstance(policy, dict):
        return policy, False
    notation = ctx.work.front.get("numbering_notation") or record.get("numbering_notation") or policy.get("notation")
    line_for_line = record.get("line_for_line", policy.get("line_for_line", False))
    front_line_policy = ctx.work.front.get("line_for_line")
    if front_line_policy is not None:
        if front_line_policy.casefold() not in ('true', 'false'):
            raise ChampollionError('line_for_line must be true or false', cause='schema')
        line_for_line = front_line_policy.casefold() == 'true'
    if type(line_for_line) is not bool:
        raise ChampollionError('source line_for_line policy must be a boolean', cause='schema')
    return notation, line_for_line


def enabled(profile: Any) -> bool:
    """Return whether numbering continuity is selected."""
    return profile.checks.numbering


def _lines(text: str) -> int:
    clean = re.sub(r"<!--[\s\S]*?-->", "", text)
    return sum(1 for line in clean.splitlines() if line.strip())


def _first_mismatch(expected: List[str], actual: List[str]) -> dict:
    for idx in range(max(len(expected), len(actual))):
        exp = expected[idx] if idx < len(expected) else None
        act = actual[idx] if idx < len(actual) else None
        if exp != act:
            return {"index": idx, "expected": exp, "actual": act}
    return {}


def run(ctx: Context) -> List[Finding]:
    """Compare each paired unit's marker sequence and declared line count."""
    notation, line_for_line = _policy(ctx)
    _, unsupported = _selected(notation)
    if unsupported:
        return []
    original = ctx.work.section("Original")
    if original is None:
        return []
    ignore_prose = bool(ctx.profile.checks.ignore_prose_numerals)
    result: List[Finding] = []
    for register, section in house_sections(ctx):
        for index, source in enumerate(original.units):
            target = section.units[index] if index < len(section.units) else None
            expected = extract_markers(source.text, notation, ignore_prose_numerals=ignore_prose)
            actual = [] if target is None else extract_markers(target.text, notation, ignore_prose_numerals=ignore_prose)
            if expected != actual:
                result.append(finding(ctx, "SEG-NUMBERING", "SEG-5",
                                      "target marker sequence differs from Original",
                                      unit=source.title, register=register.id,
                                      line=source.line if target is None else target.line,
                                      evidence={"expected": expected, "actual": actual,
                                                "first_mismatch": _first_mismatch(expected, actual),
                                                "supported_notations": list(SUPPORTED_NOTATIONS)}))
            if line_for_line and _lines(source.text) != (0 if target is None else _lines(target.text)):
                result.append(finding(ctx, "SEG-NUMBERING", "SEG-6",
                                      "target line count differs from Original under line-for-line policy",
                                      unit=source.title, register=register.id,
                                      line=source.line if target is None else target.line,
                                      evidence={"expected": _lines(source.text),
                                                "actual": 0 if target is None else _lines(target.text)}))
    return result


def statuses(ctx: Context, findings: List[Finding]) -> List[dict]:
    """Declare notation support and never call unavailable marker evidence a pass."""
    registers = [r.id for r, _ in house_sections(ctx)]
    detail = "supported notations: " + ", ".join(SUPPORTED_NOTATIONS)
    if not enabled(ctx.profile):
        return [gate_status("numbering", "disabled", registers, detail)]
    notation, line_for_line = _policy(ctx)
    _, unsupported = _selected(notation)
    if unsupported:
        return [gate_status("numbering", "unsupported", registers,
                            "unsupported numbering notation: " + ", ".join(unsupported) + "; " + detail)]
    original = ctx.work.section("Original")
    if findings:
        return [gate_status("numbering", "failed", registers, detail)]
    if original is None or not original.units or not registers:
        return [gate_status("numbering", "inapplicable", registers, "no paired source/target units; " + detail)]
    ignore_prose = bool(ctx.profile.checks.ignore_prose_numerals)
    if not line_for_line and not any(extract_markers(u.text, notation, ignore_prose_numerals=ignore_prose) for u in original.units):
        return [gate_status("numbering", "inapplicable", registers, "no recognized source markers; " + detail)]
    return [gate_status("numbering", "ran", registers, detail)]


CHECK = Check("numbering", enabled, run, statuses)
