"""Profile-driven pairwise sentence and paragraph overlap; never proof of independence."""
import re
from itertools import combinations
from typing import Any, List, Set

from ..findings import Finding
from . import Check, Context, finding, gate_status, house_sections

_CJK_CHAR = re.compile(r"[\u3400-\u9fff\uf900-\ufaff\u3040-\u30ff\uac00-\ud7af]")
_LATIN_WORD = re.compile(r"[^\W_]+", re.UNICODE)


def _is_cjk_text(text: str) -> bool:
    non_space = sum(1 for ch in text if not ch.isspace())
    if non_space < 20:
        return False
    cjk = len(_CJK_CHAR.findall(text))
    return cjk >= 20 and (cjk / non_space) >= 0.25


def sentences(text: str, min_sentence_chars: int = 40) -> List[str]:
    """Split sentences cleanly for both spaced scripts and CJK."""
    if _is_cjk_text(text):
        minimum = 12 if min_sentence_chars == 40 else min_sentence_chars
        parts = re.split(r"(?<=[。！？；])\s*|(?<=[.!?;:])\s+|\n", text)
        return [s.strip() for s in parts if len(s.strip()) >= minimum]
    return [s.strip() for s in re.split(r"(?<=[.!?;:])\s+|\n", text)
            if len(s.strip()) >= min_sentence_chars]


def _paragraph_ngrams(paragraph: str, n: int) -> Set[tuple]:
    if _is_cjk_text(paragraph):
        tokens = _CJK_CHAR.findall(paragraph)
    else:
        tokens = [w.casefold() for w in _LATIN_WORD.findall(paragraph)]
    if len(tokens) < n:
        return set()
    return {tuple(tokens[i:i + n]) for i in range(len(tokens) - n + 1)}


def _paragraphs(text: str) -> List[str]:
    return [p.strip() for p in re.split(r"\n[ \t]*\n", text) if p.strip()]


def enabled(profile: Any) -> bool:
    """A configured threshold applies to the declared house-register pairs."""
    return (profile.checks.copy_ratio is not None or
            profile.checks.paragraph_copy_ratio is not None)


def _comparisons(ctx: Context) -> list:
    return [(left, right, list(zip(ls.units, rs.units)))
            for (left, ls), (right, rs) in combinations(house_sections(ctx), 2)]


def run(ctx: Context) -> List[Finding]:
    """Compare later-register occurrences with an earlier-register set."""
    result = []
    checks = ctx.profile.checks
    for left, right, pairs in _comparisons(ctx):
        for source, target in pairs:
            if checks.copy_ratio is not None:
                reference = set(sentences(source.text, checks.min_sentence_chars))
                compared = sentences(target.text, checks.min_sentence_chars)
                if len(compared) >= checks.min_sentences:
                    same = sum(sentence in reference for sentence in compared)
                    ratio = same / len(compared)
                    if ratio > checks.copy_ratio:
                        mouseia_pair = (left.id, right.id) == ('musean', 'plain')
                        message = (f'{same}/{len(compared)} Plain sentences identical to Musean ({ratio:.0%})'
                                   if mouseia_pair else
                                   f'{same}/{len(compared)} {right.label} sentences identical to {left.label} ({ratio:.0%})')
                        result.append(finding(ctx, 'REG-PLAIN-COPY' if mouseia_pair else 'REG-3', 'REG-3', message,
                                              unit=source.title, register=right.id, line=target.line,
                                              evidence={'same': same, 'total': len(compared), 'ratio': ratio,
                                                        'threshold': checks.copy_ratio, 'eligible_sentences': len(compared),
                                                        'compared_register': right.id, 'reference_register': left.id}))
            if checks.paragraph_copy_ratio is not None:
                n = checks.paragraph_ngram
                src_grams: Set[tuple] = set()
                for p in _paragraphs(source.text):
                    src_grams.update(_paragraph_ngrams(p, n))
                eligible_paras = [g for p in _paragraphs(target.text) if (g := _paragraph_ngrams(p, n))]
                if len(eligible_paras) >= 3 and src_grams:
                    shared = sum(1 for g in eligible_paras if not g.isdisjoint(src_grams))
                    ratio = shared / len(eligible_paras)
                    if ratio > checks.paragraph_copy_ratio:
                        message = (f'{shared}/{len(eligible_paras)} {right.label} paragraphs share a {n}-gram '
                                   f'with {left.label} ({ratio:.0%})')
                        result.append(finding(ctx, 'REG-PARAGRAPH-COPY', 'REG-3', message,
                                              unit=source.title, register=right.id, line=target.line,
                                              evidence={'shared': shared, 'total': len(eligible_paras), 'ratio': ratio,
                                                        'ngram': n, 'threshold': checks.paragraph_copy_ratio,
                                                        'compared_register': right.id, 'reference_register': left.id}))
    return result


def statuses(ctx: Context, findings: List[Finding]) -> List[dict]:
    """Keep disabled thresholds and insufficient evidence visibly distinct."""
    checks = ctx.profile.checks
    if not enabled(ctx.profile):
        return [gate_status('register', 'disabled', detail='copy_ratio is null')]
    comparisons = _comparisons(ctx)
    registers = [r.id for r, _ in house_sections(ctx)]
    sentence_applicable = (
        checks.copy_ratio is not None and
        any(len(sentences(target.text, checks.min_sentence_chars)) >= checks.min_sentences
            for _, _, pairs in comparisons for _, target in pairs)
    )
    para_applicable = (
        checks.paragraph_copy_ratio is not None and
        any(sum(1 for p in _paragraphs(target.text) if _paragraph_ngrams(p, checks.paragraph_ngram)) >= 3
            for _, _, pairs in comparisons for _, target in pairs)
    )
    if not sentence_applicable and not para_applicable:
        detail = ('no register pair has min_sentences eligible comparison sentences'
                  if checks.copy_ratio is not None else
                  'no register pair has at least 3 eligible comparison paragraphs')
        return [gate_status('register', 'inapplicable', registers, detail)]
    result = [gate_status('register', 'failed' if findings else 'ran', registers)]
    if checks.copy_ratio is not None:
        for left, right, pairs in comparisons:
            for source, target in pairs:
                if len(sentences(target.text, checks.min_sentence_chars)) < checks.min_sentences:
                    result.append(gate_status('register', 'inapplicable', [left.id, right.id],
                                              f'{source.title}: fewer than min_sentences eligible sentences'))
    return result


CHECK = Check('register', enabled, run, statuses)
