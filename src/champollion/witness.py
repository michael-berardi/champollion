"""Word comparison of an Original with a second witness of the printing it names (SRC-1, SRC-6): a diagnostic.

`champollion source compare ORIGINAL WITNESS` finds a transcription that does not follow the printing it cites. A free
transcription can name one edition and carry the words of another: every citation, hash and length check then passes, and
only a second witness of the same printing (another transcription, or OCR of its page images) shows the difference.

Case, accents, long s, ligatures and punctuation are ignored, so spelling habits of the two witnesses do not hide real
differences; `--fold OLD=NEW` adds a declared spelling equivalence (`--fold ois=ais`). `--ocr` drops variants whose witness
words are seen nowhere else in either text, which removes most recognition noise and may also remove a rare true reading.

The report is a list to read against the page, never a list to apply: a variant can be the printer's own misprint. The
command fails only when `--max-per-1000` is given and exceeded.
"""
from __future__ import annotations

import re
import unicodedata
from collections import Counter
from difflib import SequenceMatcher
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from .findings import ChampollionError

_WORD = re.compile(r"[^\W_]+")
_SECTION = re.compile(r"^##[ \t]+(.*)$", re.M)
_UNIT = re.compile(r"^###[ \t]+(.*)$", re.M)
_SKIP = re.compile(r"<!--[\s\S]*?-->|^\[\^[^\]\s]+\]:.*$|\[\^[^\]\s]+\]|^#{2,6}[ \t].*$", re.M)
_CJK = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff]")
_LIGATURES = str.maketrans({"œ": "oe", "æ": "ae", "ſ": "s", "ß": "ss"})
CONTEXT = 5
LONGEST = 400


def _fold(word: str, folds: Sequence[Tuple[str, str]]) -> str:
    plain = unicodedata.normalize("NFD", word.casefold().translate(_LIGATURES))
    plain = "".join(c for c in plain if not unicodedata.combining(c)).translate(_LIGATURES)
    for old, new in folds:
        plain = plain.replace(old, new)
    return plain


def _words(text: str) -> List[Tuple[str, int]]:
    out: List[Tuple[str, int]] = []
    for m in _WORD.finditer(text):
        if _CJK.search(m[0]):
            out.extend((c, m.start() + i) for i, c in enumerate(m[0]))
        else:
            out.append((m[0], m.start()))
    return out


def _read(path: str) -> str:
    try:
        return Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise ChampollionError(f"cannot read {path}: {error}", cause="input") from error


def original_text(text: str, label: str = "Original") -> str:
    """The Original section of a work document, or the whole of a plain text."""
    heads = list(_SECTION.finditer(text))
    for head, after in zip(heads, heads[1:] + [None]):
        if head[1].strip().casefold() == label.casefold():
            return text[head.end():after.start() if after else len(text)]
    return text


def _blank(text: str) -> str:
    """Hide notes, headings and comments without moving any offset."""
    return _SKIP.sub(lambda m: re.sub(r"[^\n]", " ", m[0]), text)


def _span(text: str, start: Optional[str], end: Optional[str], name: str) -> str:
    lo, hi = 0, len(text)
    for flag, mark in (("--start", start), ("--end", end)):
        if mark is None:
            continue
        at = text.find(mark, lo)
        if at < 0:
            raise ChampollionError(f"{flag} text {mark!r} is not in {name}", cause="input")
        if flag == "--start":
            lo = at
        else:
            hi = at + len(mark)
    return text[lo:hi]


def compare(original: str, witness: str, *, start: Optional[str] = None, end: Optional[str] = None, ocr: bool = False,
            folds: Sequence[str] = (), max_per_1000: Optional[float] = None) -> Dict[str, object]:
    pairs: List[Tuple[str, str]] = []
    for item in folds:
        old, sep, new = item.partition("=")
        if not sep or not old:
            raise ChampollionError(f"--fold takes OLD=NEW, not {item!r}", cause="usage")
        pairs.append((old.casefold(), new.casefold()))
    raw = original_text(_read(original))
    units = [(m.start(), m[1].strip()) for m in _UNIT.finditer(raw)]
    other = _read(witness)
    other = re.sub(r"(\w)[-\u00ac]\s*\n\s*(\w)", r"\1\2", _span(other, start, end, witness))
    a, b = _words(_blank(raw)), _words(_blank(other))
    if not a or not b:
        raise ChampollionError(f"no words to compare in {original if not a else witness}", cause="input")
    fa, fb = [_fold(w, pairs) for w, _ in a], [_fold(w, pairs) for w, _ in b]
    seen = Counter(fa) + Counter(fb)
    variants: List[Dict[str, object]] = []
    unaligned: List[Dict[str, object]] = []
    matched = changed = 0
    for op, i1, i2, j1, j2 in SequenceMatcher(None, fa, fb, autojunk=False).get_opcodes():
        if op == "equal":
            matched += i2 - i1
            continue
        if "".join(fa[i1:i2]) == "".join(fb[j1:j2]):  # one word printed as two
            matched += i2 - i1
            continue
        here = a[min(i1, len(a) - 1)][1]
        record: Dict[str, object] = {
            "unit": next((title for at, title in reversed(units) if at <= here), ""),
            "before": " ".join(w for w, _ in a[max(0, i1 - CONTEXT):i1]),
            "original": " ".join(w for w, _ in a[i1:i2]),
            "witness": " ".join(w for w, _ in b[j1:j2]),
            "after": " ".join(w for w, _ in a[i2:i2 + CONTEXT]),
        }
        only_one = i1 == i2 or j1 == j2
        edge = min(i1, j1) == 0 or (i2, j2) == (len(a), len(b))
        at_heading = i1 == i2 and 0 < i1 < len(a) and "\n#" in raw[a[i1 - 1][1]:a[i1][1]]
        if max(i2 - i1, j2 - j1) > LONGEST or only_one and (edge or at_heading):
            # Front or back matter, a printed heading, or a stretch only one witness has: name it, do not print it whole.
            record.update(original=str(record["original"])[:80], witness=str(record["witness"])[:80],
                          original_words=i2 - i1, witness_words=j2 - j1)
            unaligned.append(record)
            continue
        if ocr and any(seen[w] < 2 for w in fb[j1:j2]):
            continue
        changed += max(i2 - i1, j2 - j1)
        variants.append(record)
    rate = round(1000 * changed / len(a), 2)
    return {"original": original, "witness": witness, "original_words": len(a), "witness_words": len(b),
            "matched_words": matched, "variants": variants, "unaligned": unaligned, "changed_per_1000": rate,
            "max_per_1000": max_per_1000, "valid": max_per_1000 is None or rate <= max_per_1000}


def render(result: Dict[str, object]) -> str:
    lines = [f"{v['unit'] + ': ' if v['unit'] else ''}{v['before']} [{v['original']} → {v['witness']}] {v['after']}"
             for v in result["variants"]]  # type: ignore[union-attr]
    long = [u for u in result["unaligned"] if max(u["original_words"], u["witness_words"]) > 25]  # type: ignore[union-attr]
    if len(result["unaligned"]) > len(long):  # type: ignore[arg-type]
        lines.append(f"{len(result['unaligned']) - len(long)} headings or other short matter printed by one witness only")  # type: ignore[arg-type]
    for u in long:
        lines.append(f"unaligned{' in ' + u['unit'] if u['unit'] else ''}: {u['original_words']} words of the original "
                     f"against {u['witness_words']} of the witness, from “{u['original'] or u['witness']}”")
    lines.append(f"{len(result['variants'])} variants, {result['changed_per_1000']} changed words per 1000 "  # type: ignore[arg-type]
                 f"({result['original_words']} words compared). Read each against the page before changing the Original.")
    if not result["valid"]:
        lines.append(f"over the declared limit of {result['max_per_1000']} per 1000")
    return "\n".join(lines)
