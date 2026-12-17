"""Cross-check ASR cues against burned-in subtitle cues.

Two witnesses, both imperfect, failing in different directions:

* **ASR** gets the sentence structure right (it segments on pauses) but is
  confidently wrong on homophones: 刀下 for 当下, 荒板 for 荒坂.
* **Burned-in subtitles** are human-typed, so they are right on names — but the
  creator also rewrites words to survive platform review (``合规`` becomes
  ``hg``), so they are *not* the spoken word either.

Picking one and pretending it is the truth hides an error the reader cannot
see. This module aligns the two, learns short substitutions that recur, applies
the ones it trusts, and returns the per-line diff plus the observations it
rejected — so every correction stays auditable.

Only substitutions seen at least ``min_count`` times are applied. A single
occurrence may be an OCR twitch or a time-alignment slip; leaving the error in
place and reporting it is cheaper than silently corrupting the text.

Chinese segmentation needs ``jieba`` (the ``subtitle`` extra). Without it,
alignment cannot produce phrase-level pairs and the caller gets
``CrosscheckUnavailable`` rather than a bad correction.
"""

from __future__ import annotations

import difflib
import re
from collections import Counter
from typing import Any, Iterable

__all__ = [
    "CrosscheckUnavailable",
    "crosscheck_cues",
    "collect_pairs",
    "build_term_map",
    "apply_term_map",
    "normalise",
]

# Function words whose substitution would silently change meaning: subtitles
# legitimately switch 他们/它们, or 这个/那个, and a global swap corrupts prose.
BLOCK = {
    "他们", "她们", "它们", "我们", "你们", "咱们",
    "这个", "那个", "这些", "那些", "什么", "自己",
}

MIN_PAIR_LENGTH = 2
MAX_PAIR_LENGTH = 8
ALIGN_SLACK_SECONDS = 1.0


class CrosscheckUnavailable(RuntimeError):
    """Raised when the optional segmentation dependency is missing."""


def _load_jieba():
    try:
        import jieba  # type: ignore[import-not-found]
    except ImportError as exc:
        raise CrosscheckUnavailable(
            "Cross-checking ASR against subtitles needs jieba; "
            "install the extra: pip install 'envoy-cli[subtitle]'"
        ) from exc
    return jieba


def normalise(text: str) -> str:
    """Keep only CJK, latin letters and digits; drop punctuation and spaces.

    Punctuation differs between any two transcribers and carries no term, so it
    must not enter the diff.
    """

    return re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]", "", text or "")


def _cue_window(texts: Iterable[str]) -> str:
    return normalise("".join(texts))


def collect_pairs(
    asr_cues: list[dict],
    subtitle_cues: list[dict],
    *,
    slack: float = ALIGN_SLACK_SECONDS,
    max_samples: int = 200,
) -> tuple[Counter, list[dict]]:
    """Find word-level substitutions between the two cue tracks.

    Each ASR cue is paired with every subtitle cue overlapping its time range,
    then both sides are segmented into words and diffed word by word.
    Character-level diffing would give single-character pairs (``板``->``坂``)
    that cannot be applied safely; word-level pairs (``荒板``->``荒坂``) can.
    """
    jieba = _load_jieba()
    pairs: Counter = Counter()
    samples: list[dict] = []
    cursor = 0
    subtitle_cues = sorted(subtitle_cues, key=lambda cue: float(cue.get("start") or 0))
    for asr_cue in asr_cues:
        try:
            start = float(asr_cue.get("start"))
            end = float(asr_cue.get("end"))
        except (TypeError, ValueError):
            continue
        if end <= start:
            continue
        # Strict interval overlap first: a cue that starts exactly at our end
        # belongs to the next segment. Using end+slack as the bound pulls that
        # cue into both segments and the diff compares half a sentence against
        # the whole one.
        while cursor < len(subtitle_cues) and float(subtitle_cues[cursor].get("end") or 0) <= start:
            cursor += 1
        bucket: list[str] = []
        index = cursor
        while index < len(subtitle_cues) and float(subtitle_cues[index].get("start") or 0) < end:
            text = str(subtitle_cues[index].get("text") or "")
            if text.strip():
                bucket.append(text)
            index += 1
        if not bucket:
            # No overlap (clock drift between the two tracks): fall back to a
            # nearest-by-start cue within the slack window.
            index = cursor
            while index < len(subtitle_cues) and float(subtitle_cues[index].get("start") or 0) < end + slack:
                if float(subtitle_cues[index].get("end") or 0) > start - slack:
                    text = str(subtitle_cues[index].get("text") or "")
                    if text.strip():
                        bucket.append(text)
                index += 1
        if not bucket:
            continue
        subtitle_text = _cue_window(bucket)
        asr_text = normalise(str(asr_cue.get("text") or ""))
        if not subtitle_text or not asr_text:
            continue
        asr_words = list(jieba.cut(asr_text))
        subtitle_words = list(jieba.cut(subtitle_text))
        matcher = difflib.SequenceMatcher(None, asr_words, subtitle_words, autojunk=False)
        for tag, i1, i2, j1, j2 in matcher.get_opcodes():
            if tag != "replace":
                continue
            left = "".join(asr_words[i1:i2])
            right = "".join(subtitle_words[j1:j2])
            if (
                left == right
                or len(left) < MIN_PAIR_LENGTH
                or len(right) < MIN_PAIR_LENGTH
                or len(left) > MAX_PAIR_LENGTH
                or len(right) > MAX_PAIR_LENGTH
            ):
                continue
            pairs[(left, right)] += 1
            if len(samples) < max_samples:
                samples.append({"t": round(start, 3), "asr": left, "sub": right})
    return pairs, samples


def build_term_map(pairs: Counter | dict, *, min_count: int = 2) -> dict[str, dict]:
    """Keep substitutions that recur; drop those shadowed by a longer mapping.

    ``min_count=2`` is deliberate: one sighting may be OCR noise or a one-cue
    alignment slip, and a wrong global substitution is invisible afterwards.
    """
    best: dict[str, tuple[str, int]] = {}
    for (source, target), count in Counter(pairs).most_common():
        if count < min_count or source in best:
            continue
        best[source] = (target, count)

    final: dict[str, dict] = {}
    for source, (target, count) in best.items():
        if source in BLOCK or target in BLOCK:
            continue
        shadowed = any(
            source != other and source in other and count <= other_count
            for other, (_target, other_count) in best.items()
        )
        if not shadowed:
            final[source] = {"to": target, "count": count}
    return final


def apply_term_map(text: str, term_map: dict[str, dict]) -> tuple[str, list[tuple[str, str]]]:
    """Apply a term map longest-key-first and report every hit.

    Longest-first matters: with both ``合规``->``hg`` and ``规``->``X`` in the
    map, applying the short key first would corrupt the longer match.
    """
    hits: list[tuple[str, str]] = []
    sources = [key for key, info in term_map.items() if key and info.get("to")]
    if not sources:
        return text, hits

    def replace(match):
        source = match.group()
        target = str(term_map[source]["to"])
        hits.append((source, target))
        return target

    # Never run another correction on text inserted by an earlier one.
    pattern = "|".join(map(re.escape, sorted(sources, key=len, reverse=True)))
    return re.sub(pattern, replace, text), hits


def crosscheck_cues(
    asr_cues: list[dict],
    subtitle_cues: list[dict],
    *,
    min_count: int = 2,
    max_samples: int = 200,
) -> dict[str, Any]:
    """Correct ASR cues with the subtitle track and return an auditable report.

    Returns::

        {
          "status": "ready" | "no_change",
          "cues": [...corrected ASR cues...],
          "term_map": {source: {"to": target, "count": n}},
          "replacements": int,
          "diff": [{"start": float, "before": str, "after": str, "hits": [[a, b]]}],
          "samples": [...raw pairs, including rejected ones...],
        }

    Raises ``CrosscheckUnavailable`` when jieba is not installed: a caller that
    asked for the check must not receive an uncorrected transcript that looks
    checked.
    """
    pairs, samples = collect_pairs(asr_cues, subtitle_cues, max_samples=max_samples)
    term_map = build_term_map(pairs, min_count=min_count)

    corrected: list[dict] = []
    diff: list[dict] = []
    replacements = 0
    for cue in asr_cues:
        text = str(cue.get("text") or "")
        new_text, hits = apply_term_map(text, term_map)
        replacements += len(hits)
        if hits:
            try:
                start = float(cue.get("start"))
            except (TypeError, ValueError):
                start = 0.0
            diff.append(
                {
                    "start": round(start, 3),
                    "before": text,
                    "after": new_text,
                    "hits": hits,
                }
            )
        corrected.append({**cue, "text": new_text})

    return {
        "status": "ready" if replacements else "no_change",
        "cues": corrected,
        "term_map": term_map,
        "replacements": replacements,
        "diff": diff,
        "samples": samples,
    }
