"""Register-independence screen for packet drafts (REG-3, WRK-2): a diagnostic, not a pass/fail percentage.

`champollion packets screen` compares two registers' draft packets while the work is still
being translated, so a pilot can show whether the registers really differ in the way their
definitions promise. It reports, per packet and overall:

* near-copy paragraphs: the target paragraph is almost entirely covered by runs of at least
  `--run` tokens that also occur in the reference (default 8 tokens, coverage >= 80%). Those
  are copies in practice and are the only thing that can fail the screen;
* run coverage distribution (median / 90th percentile): context, because two honest
  translations of one source share many short phrases and long literary sentences share more;
* register contrast: mean sentence length and long-word share of each register. A "plain"
  register that matches its literary sibling's sentence length is a lightly edited copy even
  when no run is long, which is the failure this screen exists to catch.

Nothing here is a threshold for quality. Mouseia's published works show Plain sentences about
a quarter shorter than Musean (median over 94 pairs, from 0% to 70%), and a median of 65% of
paragraphs sharing a ten-word run, so a fixed paragraph-overlap percentage is not a sound gate
and is not used. The screen exits non-zero only for near-copies above `--max-near-copy`
(default 0.10 of paragraphs) or when `--min-contrast` is given and the registers' mean sentence
lengths differ by less than that fraction. Read the report, then read the text (VER-5).
"""
from __future__ import annotations

import re
import statistics
from pathlib import Path
from typing import Dict, List, Optional

from .checks.register import _CJK_CHAR, _is_cjk_text
from .chunking import blocks
from .findings import ChampollionError
from .sources import mkdir_private, write_bytes_atomic

DEFAULT_RUN = 8
NEAR_COPY = 0.80
DEFAULT_MAX_NEAR_COPY = 0.10
MIN_TOKENS = 20
_WORD = re.compile(r"[^\W_]+(?:['’][^\W_]+)*", re.UNICODE)
REWRITE_RULE = (
    "REWRITE ORDER (register distinctness, REG-3). The listed paragraphs of this packet follow another "
    "register's draft almost word for word. Translate them again directly from the source in this register's own "
    "spirit, as a fresh and accurate translation, not a reword of the other draft. Keep every fact, name, number and "
    "image; never summarize or add. Do not look at the other register. Copy all unlisted paragraphs unchanged."
)


def _tokens(text: str) -> List[str]:
    if _is_cjk_text(text):
        return _CJK_CHAR.findall(text)
    return [w.casefold() for w in _WORD.findall(text)]


def _sentences(text: str) -> List[str]:
    if _is_cjk_text(text):
        parts = re.split(r"(?<=[。！？；])\s*|\n", text)
    else:
        parts = re.split(r"(?<=[.!?…])\s+|\n", re.sub(r"[ \t]+", " ", text))
    return [p for p in parts if len(_tokens(p)) >= 3]


def _profile(text: str) -> dict:
    toks = _tokens(text)
    sents = _sentences(text)
    mean = (sum(len(_tokens(s)) for s in sents) / len(sents)) if sents else 0.0
    long_share = (sum(len(t) >= 9 for t in toks) / len(toks)) if toks and not _is_cjk_text(text) else 0.0
    return {"tokens": len(toks), "sentences": len(sents), "mean_sentence_tokens": round(mean, 2),
            "long_word_share": round(long_share, 4)}


def _covered(target: List[str], reference_grams: set, run: int) -> float:
    cov = [False] * len(target)
    for i in range(len(target) - run + 1):
        if tuple(target[i:i + run]) in reference_grams:
            for j in range(i, i + run):
                cov[j] = True
    return sum(cov) / len(target) if target else 0.0


def _grams(tokens: List[str], run: int) -> set:
    return {tuple(tokens[i:i + run]) for i in range(len(tokens) - run + 1)}


def _key(name: str) -> str:
    """Pair packets by stem so `u001.musean.txt` meets `u001.plain.txt`."""
    return name.split(".")[0]


def _files(directory: str) -> Dict[str, Path]:
    path = Path(directory)
    if not path.is_dir():
        raise ChampollionError(f"{path}: packet directory missing", cause="IO")
    found: Dict[str, Path] = {}
    for p in sorted(path.rglob("*")):
        if p.is_file() and p.suffix in (".md", ".txt") and not p.is_symlink():
            if _key(p.name) in found:
                raise ChampollionError(f"{p}: two packets share the stem {_key(p.name)!r}", cause="WRK-5")
            found[_key(p.name)] = p
    return found


def screen(reference_dir: str, compared_dir: str, run: int = DEFAULT_RUN,
           max_near_copy: float = DEFAULT_MAX_NEAR_COPY, min_contrast: Optional[float] = None) -> dict:
    """Screen every packet present in both directories; partial drafts are fine."""
    if run < 3 or not 0 <= max_near_copy <= 1 or (min_contrast is not None and not 0 <= min_contrast <= 1):
        raise ChampollionError("run must be at least 3; thresholds must lie within 0..1", cause="usage")
    ref, cmp_ = _files(reference_dir), _files(compared_dir)
    names = sorted(set(ref) & set(cmp_))
    if not names:
        raise ChampollionError("no packet stem exists in both directories", cause="WRK-5")
    packets: List[dict] = []
    coverages: List[float] = []
    ref_text: List[str] = []
    cmp_text: List[str] = []
    for name in names:
        rtext = ref[name].read_text(encoding="utf-8")
        ctext = cmp_[name].read_text(encoding="utf-8")
        ref_text.append(rtext)
        cmp_text.append(ctext)
        rgrams = _grams(_tokens(rtext), run)
        flagged, eligible = [], 0
        for index, block in enumerate(blocks(ctext), 1):
            toks = _tokens(block)
            if len(toks) < MIN_TOKENS:
                continue
            eligible += 1
            c = _covered(toks, rgrams, run)
            coverages.append(c)
            if c >= NEAR_COPY:
                flagged.append(index)
        packets.append({"packet": name, "eligible": eligible, "near_copy": len(flagged),
                        "near_copy_paragraphs": flagged})
    total = sum(p["eligible"] for p in packets)
    near = sum(p["near_copy"] for p in packets)
    near_share = near / total if total else 0.0
    rprof, cprof = _profile("\n".join(ref_text)), _profile("\n".join(cmp_text))
    contrast = (1 - cprof["mean_sentence_tokens"] / rprof["mean_sentence_tokens"]) if rprof["mean_sentence_tokens"] else 0.0
    ordered = sorted(coverages)
    q = lambda f: round(ordered[int(f * (len(ordered) - 1))], 4) if ordered else 0.0
    problems = []
    if near_share > max_near_copy:
        problems.append(f"{near}/{total} paragraphs ({near_share:.0%}) are near-copies of the reference (run>={run}, coverage>={NEAR_COPY:.0%})")
    if min_contrast is not None and abs(contrast) < min_contrast:
        problems.append(f"mean sentence length differs by only {abs(contrast):.0%} (< {min_contrast:.0%})")
    return {"rule": "REG-3", "run": run, "packets_screened": len(packets), "paragraphs": total,
            "near_copy": near, "near_copy_share": round(near_share, 4), "max_near_copy": max_near_copy,
            "coverage_median": q(0.5), "coverage_p90": q(0.9),
            "reference_profile": rprof, "compared_profile": cprof, "sentence_length_contrast": round(contrast, 4),
            "valid": not problems, "problems": problems, "packets": packets}


def _match(directory: str, key: str) -> str:
    found = _files(directory).get(key)
    return str(found.resolve()) if found else f"(no packet {key} in {directory})"


def write_rewrite_orders(result: dict, source_dir: str, compared_dir: str, out: str) -> List[str]:
    """Write one deterministic rewrite work order per packet that contains near-copies."""
    destination = Path(out).resolve()
    mkdir_private(destination)
    written = []
    for packet in result["packets"]:
        if not packet["near_copy"]:
            continue
        name = packet["packet"]
        text = (f"{REWRITE_RULE}\n\nSource packet: {_match(source_dir, name)}\n"
                f"Draft to revise in place: {_match(compared_dir, name)}\n"
                f"Paragraphs to redo (1-based blocks, headings counted): "
                f"{', '.join(map(str, packet['near_copy_paragraphs']))}\n")
        path = destination / f"{name}.rewrite.txt"
        write_bytes_atomic(path, text.encode("utf-8"))
        written.append(str(path))
    return written


def render(result: dict) -> str:
    r, c = result["reference_profile"], result["compared_profile"]
    lines = [
        f"screened {result['packets_screened']} packets, {result['paragraphs']} paragraphs "
        f"(shared runs of {result['run']}+ tokens)",
        f"  run coverage: median {result['coverage_median']:.0%}, 90th percentile {result['coverage_p90']:.0%}; "
        f"near-copies (>= {NEAR_COPY:.0%}): {result['near_copy']} ({result['near_copy_share']:.0%})",
        f"  mean sentence: reference {r['mean_sentence_tokens']} tokens, compared {c['mean_sentence_tokens']} tokens "
        f"({result['sentence_length_contrast']:+.0%} shorter)",
        f"  long-word share: reference {r['long_word_share']:.1%}, compared {c['long_word_share']:.1%}"]
    for p in result["packets"]:
        if p["near_copy"]:
            lines.append(f"  near-copy {p['packet']}: paragraphs {','.join(map(str, p['near_copy_paragraphs']))}")
    lines.append("REG-3 screen: no near-copies beyond the allowance; read the text (VER-5)" if result["valid"]
                 else "REG-3 screen FAILED: " + "; ".join(result["problems"]))
    return "\n".join(lines)
