"""Mouseia's scan-debris, OCR, repetition and ellipsis gates."""
import re
from typing import Any, List

from ..findings import Finding
from ..notes import mask_marks, paired_labels
from . import Check, Context, finding, gate_status, house_sections, legacy_label

OCR_MARKER = re.compile(r"\[OCR unclear", re.I)
DEBRIS = re.compile(r"[\^|«»{}~\\]|\*\*|__|&(?:lt|gt|amp|nbsp|quot|#\d+);|`[_*][^`\n]+[_*]`")
DOUBLED = re.compile(r"\b([A-Za-z][a-z]+)\s+\1\b")
DOUBLED_OK = frozenset({
    "cao", "yan", "had", "that", "very", "far", "so", "on", "o", "ah", "woe", "come", "go", "again",
    "by", "out", "more", "round", "ever", "two", "one", "deep", "do", "yes", "no", "is", "long", "little",
    "many", "fast", "slowly", "away", "well", "in", "cry", "imitate", "happens", "ambition", "it", "hope",
    "all", "up", "down", "back", "high", "now", "here", "there", "soon", "blessed", "holy", "kill",
    "strike", "burn", "hear", "listen", "look", "see", "alas", "oh", "ha", "hush", "quick"
})
# The strict checker enforces REG-9; compat.mouseia retains legacy patterns.
ELLIPSIS = re.compile(r"\.{2,}|\(\.\.\)")
NEUTRAL_DEBRIS = re.compile(r"\*\*|__|&(?:lt|gt|amp|nbsp|quot|#\d+);|`[_*][^`\n]+[_*]`")
CHATTER_LINE = re.compile(
    r"<<<(?:END )?[A-Z]+>>>"
    r"|^\s*```"
    r"|^\s*(?:Here is (?:the|my) (?:complete |revised )?translation|Translation:|以下是(?:译文|翻译)[:：])",
    re.IGNORECASE,
)
ES_ENGLISH_DASH = re.compile(r"[.?!,:;]—")
CJK_ASCII_PUNCT = re.compile(r"[\u3400-\u9fff\u3040-\u30ff][,;:?!]|[,;:?!][\u3400-\u9fff\u3040-\u30ff]")
NAMED_FOOTNOTE_TOKEN = re.compile(r"\[\^[A-Za-z0-9_-]+\]")
STRONG_MARKUP = re.compile(r"\*\*[^*\n]+\*\*")
RAW_FN_LINE = re.compile(r"^(?:\d+\)\s+\S|Footnote\s+\d+:)")
BARE_SUPERSCRIPT = re.compile(r"[¹²³⁴⁵⁶⁷⁸⁹⁰]")
SOURCE_CITE_LEAK_DE = re.compile(r"\b(?:Vgl\.|vgl\.|a\.\s*a\.\s*O\.|S\.\s*\d+\s*ff?\.|Bd\.\s*[IVX\d]+|Hrsg\.\s*v\.)")


def enabled(profile: Any) -> bool:
    """Return whether any hygiene policy is selected."""
    return (profile.checks.debris or profile.checks.ellipsis != "off" or
            profile.checks.chatter or profile.checks.locale_punctuation)


def _target_lang(ctx: Context) -> str:
    target = ctx.profile.target
    return target["tag"].split("-")[0].lower() if target is not None else ""


def _english(ctx: Context) -> bool:
    target = ctx.profile.target
    return (target is not None and target["tag"].split("-")[0].lower() == "en") or (
        target is None and (ctx.profile.checks.archaisms == 'en-modern' or
                            ctx.profile.checks.spelling_profile == 'en-US'))


def run(ctx: Context) -> List[Finding]:
    """Scan house-register lines in legacy order, ignoring comment-start lines."""
    result: List[Finding] = []
    lang = _target_lang(ctx)
    for register, section in house_sections(ctx):
        label = legacy_label(register)
        for unit in section.units:
            # Author-note marks (SPEC §2.4) are debris only when unpaired.
            paired = paired_labels(text for _, text in unit.lines)
            for number, line in unit.lines:
                if line.lstrip().startswith("<!--"):
                    continue
                scanned = mask_marks(line, paired) if paired else line
                scanned = NAMED_FOOTNOTE_TOKEN.sub("", STRONG_MARKUP.sub("", scanned))
                args = {"unit": unit.title, "register": register.id, "line": number}
                if ctx.profile.checks.debris:
                    if OCR_MARKER.search(line):
                        result.append(finding(ctx, "VER-OCR-MARKER", "SEG-8",
                                              f"{label} line {number}: raw [OCR unclear] marker", **args))
                    # Quote conventions and mathematical punctuation are not universal debris.
                    debris = (DEBRIS if _english(ctx) else NEUTRAL_DEBRIS).search(scanned)
                    if debris:
                        context = line[max(0, debris.start() - 30):debris.end() + 30]
                        result.append(finding(ctx, "VER-DEBRIS", "VER-6",
                                              f"{label} line {number}: {debris.group(0)!r} in “…{context}…”", **args))
                    if _english(ctx):
                        for match in DOUBLED.finditer(line):
                            if match.group(1).lower() not in DOUBLED_OK:
                                result.append(finding(ctx, "VER-DOUBLED-WORD", "REG-9",
                                                      f"{label} line {number}: “{match.group(0)}”", **args))
                if ctx.profile.checks.chatter:
                    hit = CHATTER_LINE.search(line)
                    if hit:
                        result.append(finding(ctx, "VER-CHATTER", "PRV-4",
                                              f"{label} line {number}: leftover wrapper or commentary {hit.group(0)!r}",
                                              **args))
                if ctx.profile.checks.ellipsis != "off" and ELLIPSIS.search(line):
                    result.append(finding(ctx, "VER-ELLIPSIS", "REG-9",
                                          f"{label} line {number}: use a single “…”",
                                          severity=ctx.profile.checks.ellipsis, **args))
                if ctx.profile.checks.debris and lang and lang != "de" and (ctx.work.front.get("language", "").lower() in ("de", "german", "")):
                    cite_hit = SOURCE_CITE_LEAK_DE.search(line)
                    if cite_hit:
                        result.append(finding(
                            ctx, "VER-SOURCE-CITE-LEAK", "VER-6",
                            f"{label} line {number}: untranslated German citation abbreviation {cite_hit.group(0)!r}",
                            **args,
                        ))
                if ctx.profile.checks.locale_punctuation:
                    if lang == "es":
                        dash = ES_ENGLISH_DASH.search(line)
                        if dash:
                            result.append(finding(ctx, "VER-PUNCT-LOCALE", "REG-9",
                                                  f"{label} line {number}: English-style dash {dash.group(0)!r} in Spanish text",
                                                  **args))
                    elif lang in ("zh", "ja"):
                        ascii_p = CJK_ASCII_PUNCT.search(line)
                        if ascii_p:
                            result.append(finding(ctx, "VER-PUNCT-LOCALE", "REG-9",
                                                  f"{label} line {number}: ASCII punctuation adjacent to CJK {ascii_p.group(0)!r}",
                                                  **args))
            if ctx.profile.checks.debris:
                raw_fns = [n for n, ln in unit.lines if RAW_FN_LINE.match(ln.strip())]
                sup_lines = [n for n, ln in unit.lines if not RAW_FN_LINE.match(ln.strip()) and BARE_SUPERSCRIPT.search(ln)]
                if len(raw_fns) >= 2 and len(sup_lines) >= 2:
                    result.append(finding(
                        ctx, "VER-RAW-FOOTNOTES", "VER-6",
                        f"{label}: {len(raw_fns)} raw inline footnote line(s) paired with bare Unicode superscripts; "
                        f"use structured [^key] / [^key]: footnotes",
                        unit=unit.title, register=register.id, line=raw_fns[0],
                        evidence={"raw_footnote_lines": len(raw_fns), "superscript_lines": len(sup_lines)},
                    ))
            if ctx.profile.checks.locale_punctuation and lang == "es":
                unit_body = "\n".join(text for _, text in unit.lines if not text.lstrip().startswith("<!--"))
                u_args = {"unit": unit.title, "register": register.id, "line": unit.line}
                if unit_body.count("¿") != unit_body.count("?"):
                    result.append(finding(ctx, "VER-PUNCT-LOCALE", "REG-9",
                                          f"{label}: unbalanced Spanish question marks (¿/?)",
                                          **u_args))
                if unit_body.count("¡") != unit_body.count("!"):
                    result.append(finding(ctx, "VER-PUNCT-LOCALE", "REG-9",
                                          f"{label}: unbalanced Spanish exclamation marks (¡/!)",
                                          **u_args))
    return result


def statuses(ctx: Context, findings: List[Finding]) -> List[dict]:
    """Keep disabled subpolicies and non-English repetition limitations visible."""
    registers = [r.id for r, _ in house_sections(ctx)]
    base = "disabled" if not enabled(ctx.profile) else ("failed" if any(
        f.severity == "error" for f in findings) else "ran" if registers else "inapplicable")
    result = [gate_status("hygiene", base, registers,
                          "no house register is present" if base == "inapplicable" else "")]
    if not ctx.profile.checks.debris:
        result.append(gate_status("hygiene.debris", "disabled", registers, "debris is false"))
    elif not _english(ctx):
        result.append(gate_status("hygiene.doubled_word", "inapplicable", registers,
                                  "English doubled-word list does not apply to the declared target language"))
    if ctx.profile.checks.ellipsis == "off":
        result.append(gate_status("hygiene.ellipsis", "disabled", registers, "ellipsis is off"))
    if ctx.profile.checks.chatter:
        chatter_failed = any(f.code == "VER-CHATTER" for f in findings)
        result.append(gate_status("hygiene.chatter", "failed" if chatter_failed else ("ran" if registers else "inapplicable"),
                                  registers))
    if ctx.profile.checks.locale_punctuation:
        lang = _target_lang(ctx)
        if lang not in ("es", "zh", "ja"):
            result.append(gate_status("hygiene.locale_punctuation", "inapplicable", registers,
                                      "no locale punctuation rules for target language"))
        else:
            punct_failed = any(f.code == "VER-PUNCT-LOCALE" for f in findings)
            result.append(gate_status("hygiene.locale_punctuation",
                                      "failed" if punct_failed else ("ran" if registers else "inapplicable"),
                                      registers))
    return result


CHECK = Check("hygiene", enabled, run, statuses)
