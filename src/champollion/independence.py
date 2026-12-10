"""Early register-independence screen for packet drafts (REG-3, WRK-2).

`champollion packets screen` compares two registers' draft packets while the work is
still being translated, so a pilot of a few packets can stop a batch whose registers
converge before the whole work is spent. It uses the same paragraph n-gram measure as
the assembled-work gate (`REG-PARAGRAPH-COPY`), reports exactly which paragraphs of
which packets overlap, and can write a rewrite work order per flagged packet. It is a
mechanical screen: a low ratio never proves independence (VER-5).
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from .checks.register import _paragraph_ngrams
from .chunking import blocks
from .findings import ChampollionError
from .sources import mkdir_private, write_bytes_atomic

DEFAULT_NGRAM = 10
DEFAULT_LIMIT = 0.25
REWRITE_RULE = (
    "REWRITE ORDER (register independence, REG-3). The listed paragraphs of this packet "
    "share long word runs with another register's draft. Translate those paragraphs again "
    "directly from the source, with different sentence boundaries, clause order and word "
    "choice from your earlier draft; keep every fact, name, number and image; never "
    "summarize or add. Do not look at the other register. Copy all unlisted paragraphs unchanged."
)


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


def _grams(texts: List[str], n: int) -> Set[tuple]:
    grams: Set[tuple] = set()
    for text in texts:
        for block in blocks(text):
            grams.update(_paragraph_ngrams(block, n))
    return grams


def screen(reference_dir: str, compared_dir: str, ngram: int = DEFAULT_NGRAM,
           limit: float = DEFAULT_LIMIT, pool: bool = False, min_paragraphs: int = 3) -> dict:
    """Screen every packet present in both directories; partial drafts are fine."""
    if ngram < 2 or not 0 <= limit <= 1:
        raise ChampollionError("ngram must be at least 2 and limit within 0..1", cause="usage")
    ref, cmp_ = _files(reference_dir), _files(compared_dir)
    names = sorted(set(ref) & set(cmp_))
    if not names:
        raise ChampollionError("no packet stem exists in both directories", cause="WRK-5")
    texts = {name: ref[name].read_text(encoding="utf-8") for name in names}
    pooled = _grams(list(texts.values()), ngram) if pool else None
    packets: List[dict] = []
    total = shared_total = 0
    for name in names:
        reference = pooled if pool else _grams([texts[name]], ngram)
        flagged: List[int] = []
        eligible = 0
        for index, block in enumerate(blocks(cmp_[name].read_text(encoding="utf-8")), 1):
            grams = _paragraph_ngrams(block, ngram)
            if not grams:
                continue
            eligible += 1
            if not grams.isdisjoint(reference):
                flagged.append(index)
        ratio = len(flagged) / eligible if eligible else 0.0
        total += eligible
        shared_total += len(flagged)
        packets.append({"packet": name, "eligible": eligible, "shared": len(flagged), "ratio": ratio,
                        "flagged_paragraphs": flagged,
                        "over_limit": eligible >= min_paragraphs and ratio > limit})
    overall = shared_total / total if total else 0.0
    failing = [p["packet"] for p in packets if p["over_limit"]]
    return {"rule": "REG-3", "ngram": ngram, "limit": limit, "pool": "directory" if pool else "packet",
            "packets_screened": len(packets), "paragraphs": total, "shared": shared_total, "ratio": overall,
            "valid": overall <= limit and not failing, "failing_packets": failing, "packets": packets,
            "advice": (None if overall <= limit and not failing else
                       "Stop dispatching this register. Strengthen its register definition (shorter sentences, "
                       "different clause order, everyday word choice), re-pilot a few packets, and only then "
                       "fan out; write rewrite orders for the flagged packets with --rewrite-orders.")}


def _match(directory: str, key: str) -> str:
    found = _files(directory).get(key)
    return str(found.resolve()) if found else f"(no packet {key} in {directory})"


def write_rewrite_orders(result: dict, source_dir: str, compared_dir: str, out: str) -> List[str]:
    """Write one deterministic rewrite work order per over-limit packet."""
    destination = Path(out).resolve()
    mkdir_private(destination)
    written = []
    for packet in result["packets"]:
        if not packet["over_limit"]:
            continue
        name = packet["packet"]
        text = (f"{REWRITE_RULE}\n\nSource packet: {_match(source_dir, name)}\n"
                f"Draft to revise in place: {_match(compared_dir, name)}\n"
                f"Paragraphs to redo (1-based blocks, headings counted): "
                f"{', '.join(map(str, packet['flagged_paragraphs']))}\n")
        path = destination / f"{name}.rewrite.txt"
        write_bytes_atomic(path, text.encode("utf-8"))
        written.append(str(path))
    return written


def render(result: dict) -> str:
    lines = [f"screened {result['packets_screened']} packets: {result['shared']}/{result['paragraphs']} paragraphs "
             f"share a {result['ngram']}-gram ({result['ratio']:.0%}, limit {result['limit']:.0%}, "
             f"pool={result['pool']})"]
    for p in result["packets"]:
        if p["over_limit"]:
            lines.append(f"  OVER {p['packet']}: {p['shared']}/{p['eligible']} ({p['ratio']:.0%}) "
                         f"paragraphs {','.join(map(str, p['flagged_paragraphs']))}")
    lines.append("REG-3 screen passed" if result["valid"] else f"REG-3 screen FAILED: {result['advice']}")
    return "\n".join(lines)
