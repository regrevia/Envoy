"""Correct an ASR transcript using the creator's burned-in subtitles.

The subtitles are author-written text, so where they disagree with whisper the
subtitles win. But rather than blind-replacing whole sentences (the two never
line up perfectly), this script learns a *term map* from the disagreements:

  1. align each ASR paragraph with the subtitle cues that overlap its time range
  2. diff them character by character
  3. collect short substitutions that recur (e.g. a recurring homophone typo -> the correct term)
  4. apply the frequent ones to the whole transcript

That keeps the ASR sentence structure (which is better than the subtitle line
breaks) while fixing the names and technical terms.

Usage:
    python correct_transcript.py <digest_dir>

Reads : transcript.txt, subtitle_ocr.txt
Writes: transcript-corrected.txt, term-map.json, 05-diff.md
"""
import difflib
import json
import os
import re
import sys
from collections import Counter

ASR_RE = re.compile(r"^\[(\d+):(\d+)\]\s*(.+)$")
SUB_RE = re.compile(r"^\[(\d+):(\d+)(?:\s*-\s*(\d+):(\d+))?\]\s*(.+)$")


def mmss(a, b):
    return int(a) * 60 + int(b)


def parse_asr(path):
    segs = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            m = ASR_RE.match(line.strip())
            if m:
                segs.append({"start": mmss(m.group(1), m.group(2)), "text": m.group(3).strip()})
    for i, s in enumerate(segs):
        s["end"] = segs[i + 1]["start"] if i + 1 < len(segs) else s["start"] + 30
    return segs


def parse_subs(path):
    cues = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            if line.startswith("#"):
                continue
            m = SUB_RE.match(line.strip())
            if not m:
                continue
            start = mmss(m.group(1), m.group(2))
            end = mmss(m.group(3), m.group(4)) if m.group(3) else start + 2
            cues.append({"start": start, "end": max(end, start + 1), "text": m.group(5).strip()})
    return cues


def normalise(s):
    """Keep only CJK + latin letters + digits; drop punctuation and spaces."""
    return re.sub(r"[^\u4e00-\u9fffA-Za-z0-9]", "", s)


def extend_pair(asr_text, sub_text, i1, i2, j1, j2, maxlen=4):
    """Grow a differing span outward while both sides still agree.

    A bare 1-char substitution is dangerous ("一"->"义" turns 一个/一样/第一
    into nonsense). Extending into the agreeing context turns it into a safe
    phrase by growing it into the agreeing context on both sides (so a single
    character substitution becomes a whole-word substitution).
    """
    a = asr_text[i1:i2]
    b = sub_text[j1:j2]
    while len(a) < maxlen and i1 > 0 and j1 > 0 and asr_text[i1 - 1] == sub_text[j1 - 1]:
        i1 -= 1
        j1 -= 1
        a = asr_text[i1] + a
        b = sub_text[j1] + b
    while len(a) < maxlen and i2 < len(asr_text) and j2 < len(sub_text) and asr_text[i2] == sub_text[j2]:
        a = a + asr_text[i2]
        b = b + sub_text[j2]
        i2 += 1
        j2 += 1
    return a, b


def collect_pairs(asr_segs, cues):
    """Find phrase-level substitutions using word segmentation.

    Character-level diffing gives single-character replacements ("一"->"义"),
    which cannot be applied safely. Segmenting both sides into words first makes
    the diff line up on whole terms rather than single characters.
    """
    import jieba

    pairs = Counter()
    samples = []
    ci = 0
    for seg in asr_segs:
        lo, hi = seg["start"] - 1, seg["end"] + 1
        while ci < len(cues) and cues[ci]["end"] < lo:
            ci += 1
        bucket = []
        j = ci
        while j < len(cues) and cues[j]["start"] <= hi:
            bucket.append(cues[j]["text"])
            j += 1
        if not bucket:
            continue
        sub_text = normalise("".join(bucket))
        asr_text = normalise(seg["text"])
        if not sub_text or not asr_text:
            continue
        a_words = list(jieba.cut(asr_text))
        b_words = list(jieba.cut(sub_text))
        sm = difflib.SequenceMatcher(None, a_words, b_words, autojunk=False)
        for tag, i1, i2, j1, j2 in sm.get_opcodes():
            if tag != "replace":
                continue
            a = "".join(a_words[i1:i2])
            b = "".join(b_words[j1:j2])
            if len(a) < 2 or len(b) < 2 or a == b or len(a) > 8 or len(b) > 8:
                continue
            pairs[(a, b)] += 1
            if len(samples) < 200:
                samples.append({"t": seg["start"], "asr": a, "sub": b})
    return pairs, samples


# Pronouns and function words: subtitles legitimately use 它们 where the
# narration means 他们 (or vice versa). A global swap silently corrupts meaning,
# so never learn a mapping that touches one of these.
BLOCK = {"他们", "她们", "它们", "我们", "你们", "咱们",
         "这个", "那个", "这些", "那些", "什么", "自己"}


def build_term_map(pairs, min_count=2):
    """Keep pairs that recur; drop ones that conflict with a more frequent pair."""
    import jieba

    jieba.initialize()

    def dictionary_veto(a, b):
        # Denser sampling can catch the same OCR misread several times (e.g.
        # 入伍 -> 人伍). Never replace a real dictionary word with a non-word.
        fa = jieba.get_FREQ(a) or 0
        fb = jieba.get_FREQ(b) or 0
        return fa > 0 and fb == 0

    best = {}
    for (a, b), n in pairs.most_common():
        if n < min_count:
            continue
        if a in best:
            continue
        if dictionary_veto(a, b):
            continue
        best[a] = (b, n)
    # drop a mapping if its source appears inside a longer, more frequent source
    final = {}
    for a, (b, n) in best.items():
        if a in BLOCK or b in BLOCK:
            continue
        shadowed = any(a != x and a in x and n <= m for x, (y, m) in best.items())
        if not shadowed:
            final[a] = {"to": b, "count": n}
    return final


def apply_map(text, term_map):
    hits = []
    out = text
    for a, info in sorted(term_map.items(), key=lambda kv: -len(kv[0])):
        if a in out:
            out = out.replace(a, info["to"])
            hits.append((a, info["to"]))
    return out, hits


def fmt(t):
    return "%02d:%02d" % (t // 60, t % 60)


JUNK_CHARS = set("/&%:°×·•|*#@~^")
CJK_RE = re.compile(r"[\u4e00-\u9fff]")
LATIN_RUN = re.compile(r"[A-Za-z]{4,}")


def _latin_noise_cues(texts):
    """Count cues containing gibberish Latin tokens (OCR misreads of logos /
    watermarks / scene text). Real English subtitles and model names rarely
    look like "HHIJEUH" or "XHZIULHHUJE"."""
    n = 0
    for t in texts:
        for m in LATIN_RUN.finditer(t):
            tok = m.group(0)
            upper = sum(1 for ch in tok if ch.isupper()) / len(tok)
            vowel = sum(1 for ch in tok if ch.upper() in "AEIOU") / len(tok)
            if upper >= 0.8 and vowel < 0.35:
                n += 1
                break
    return n


def asr_coverage(cues, asr):
    """Share of OCR cues whose CJK text is supported by ASR at the same time.

    Returns (mean_char_coverage, support_ratio, n_cues) or None when there is
    no usable ASR. A subtitle is the spoken line, so its characters should
    mostly show up in what whisper heard around that timestamp; a watermark
    or scene label will not.
    """
    if not asr:
        return None
    total = sum(len(normalise(s["text"])) for s in asr)
    if total < 40:
        return None
    covs = []
    supported = 0
    for c in cues:
        t = normalise(c["text"])
        cjk = [ch for ch in t if CJK_RE.match(ch)]
        if not cjk:
            continue
        window = "".join(s["text"] for s in asr
                         if s["start"] <= c["end"] + 2 and s["end"] >= c["start"] - 2)
        aw = normalise(window)
        cov = sum(1 for ch in cjk if ch in aw) / len(cjk)
        covs.append(cov)
        if cov >= 0.5:
            supported += 1
    if len(covs) < 3:
        return None
    return sum(covs) / len(covs), supported / len(covs), len(covs)


def looks_like_subtitle(cues, asr=None, min_cues=5):
    """Decide whether the OCR output is really burned-in subtitles.

    Game footage, screen recordings and slides have plenty of text that is not
    a subtitle: HUD numbers, labels, tables. Using that as "the correct text"
    would silently corrupt the transcript, so gate on simple statistics:
    subtitles are prose - few digits, few symbols, moderate line length.
    Two more checks catch OCR noise that passes those:
      * gibberish Latin tokens (all-caps consonant soup from misread logos)
      * low overlap with ASR at the same timestamp (watermark / scene text)
    """
    texts = [c["text"] for c in cues if c["text"].strip()]
    if len(texts) < min_cues:
        return False, "只有 %d 条文字" % len(texts)

    def junk_ratio(s):
        return sum(1 for ch in s if ch.isdigit() or ch in JUNK_CHARS) / max(len(s), 1)

    junk = sum(junk_ratio(t) for t in texts) / len(texts)
    avg_len = sum(len(t) for t in texts) / len(texts)
    if junk > 0.18:
        return False, "数字/符号占 %.0f%%，更像画面 UI 而不是字幕" % (junk * 100)
    if avg_len > 80:
        return False, "平均长度 %.0f 字，不像字幕" % avg_len
    notes = ["数字占 %.0f%%" % (junk * 100), "平均 %.0f 字" % avg_len]

    noise = _latin_noise_cues(texts)
    if noise / len(texts) > 0.15:
        return False, "%.0f%% 的 cue 含疑似乱码拉丁串，更像 OCR 误读" % (noise * 100 / len(texts))

    cov = asr_coverage(cues, asr)
    if cov is not None:
        mean_cov, support, _n = cov
        if mean_cov < 0.25 or support < 0.35:
            return False, "与 ASR 重合度过低（平均 %.0f%%，只有 %.0f%% 条对上），不像口播字幕" % (
                mean_cov * 100, support * 100)
        notes.append("ASR 重合 %.0f%%" % (mean_cov * 100))
    return True, "，".join(notes)


CITE_TITLE = re.compile(r"《([^《》]{2,30})》")
CITE_YEAR = re.compile(r"[（(](\d{4})")
CITE_CLEAN = re.compile(r"^[（(]\d{4}[^）)]*[）)]\s*[·・:：]?\s*")


def extract_citations(cues):
    """Pull the on-screen 文献卡片 out of the long cues.

    Creators of essay-style videos burn a card on screen for each source:
    《书名》（年份）· 核心概念. OCR swallows those cards together with the
    subtitle, which is why the cue is oversized - but the payload is exactly
    the bibliography a discussion session wants.
    """
    hits = []
    seen = set()
    for c in cues:
        t = c["text"]
        if "《" not in t:
            continue
        for m in CITE_TITLE.finditer(t):
            title = m.group(1).strip()
            if not title or title in seen:
                continue
            seen.add(title)
            tail = t[m.end():m.end() + 20]
            ym = CITE_YEAR.search(tail) or CITE_YEAR.search(t)
            year = ym.group(1) if ym else ""
            concept = CITE_CLEAN.sub("", tail).strip(" ·，。、）)")[:40]
            hits.append({"time": fmt(c["start"]), "title": title,
                         "year": year, "concept": concept})
    return hits


PY_DERIVED = ("transcript-corrected.txt", "transcript-subtitle.txt",
              "term-map.json", "05-diff.md", "citations.md")


def write_gate(d, ok, reason, cues=None):
    """Record the verdict for downstream readers (lib/douyin.js pickTranscript,
    index_videos.py pick_text). Missing gate file == unverified OCR."""
    data = {"ok": bool(ok), "reason": reason}
    if cues is not None:
        data["cues"] = len(cues)
    try:
        with open(os.path.join(d, "ocr-gate.json"), "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=1)
    except Exception as e:
        print("写 ocr-gate.json 失败：%s" % e)


def remove_stale(d):
    """When OCR is rejected, derived files from an earlier good run are stale.
    Raw OCR files (subtitle_ocr.* / subs_frames) stay for debugging."""
    removed = []
    for name in PY_DERIVED:
        p = os.path.join(d, name)
        if os.path.exists(p):
            try:
                os.remove(p)
                removed.append(name)
            except Exception:
                pass
    if removed:
        print("已清理上一次残留：%s" % ", ".join(removed))
    return removed


def main():
    d = sys.argv[1]
    asr_path = os.path.join(d, "transcript.txt")
    sub_path = os.path.join(d, "subtitle_ocr.txt")
    if not os.path.exists(asr_path):
        raise SystemExit("missing " + asr_path)
    if not os.path.exists(sub_path):
        raise SystemExit("missing " + sub_path + " (run ocr_subtitle.py first)")

    asr = parse_asr(asr_path)
    cues = parse_subs(sub_path)
    print("ASR paragraphs : %d" % len(asr))
    print("subtitle cues  : %d" % len(cues))

    ok, why = looks_like_subtitle(cues, asr=asr)
    print("subtitle check : %s — %s" % ("PASS" if ok else "REJECT", why))
    if not ok:
        print("")
        print("跳过校正：OCR 读到的不是字幕。直接使用 ASR 结果。")
        remove_stale(d)
        write_gate(d, False, why, cues)
        return

    total_chars = sum(len(s["text"]) for s in asr)
    if total_chars < 40:
        print("")
        print("跳过校正：ASR 几乎没有内容（%d 字），这条视频可能没有口播。" % total_chars)
        remove_stale(d)
        write_gate(d, False, "ASR 几乎没有内容（%d 字）" % total_chars, cues)
        return

    pairs, samples = collect_pairs(asr, cues)
    term_map = build_term_map(pairs, min_count=2)
    print("candidate pairs: %d   kept in term map: %d" % (len(pairs), len(term_map)))

    # rebuild the transcript
    lines = ["# transcript (ASR corrected by burned-in subtitles)"]
    total_hits = 0
    per_line_hits = []
    for seg in asr:
        new, hits = apply_map(seg["text"], term_map)
        total_hits += len(hits)
        if hits:
            per_line_hits.append({"t": fmt(seg["start"]), "before": seg["text"], "after": new, "hits": hits})
        lines.append("[%s] %s" % (fmt(seg["start"]), new))

    with open(os.path.join(d, "transcript-corrected.txt"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")

    # Also emit the subtitles on their own. On talking-head videos they are the
    # creator's own wording and often more accurate than anything ASR produces.
    # Oversized cues get flagged: normal subtitles run 10-20 chars, so a cue of
    # 50+ is almost always a graphics card / lower-third that OCR swallowed
    # together with the subtitle. Flag rather than delete - those lines often
    # carry the only on-screen citation (book title, year).
    sub_lines = ["# 字幕原文（作者烧录，未经 ASR）",
                 "# 行尾带 ⚠ 的表示该条过长，通常混入了画面上的文献卡片或图形文字"]
    n_flag = 0
    for c in cues:
        t = c["text"]
        mark = ""
        if len(t) > 50:
            mark = "  ⚠[%d字·疑似画面文字]" % len(t)
            n_flag += 1
        sub_lines.append("[%s - %s] %s%s" % (fmt(c["start"]), fmt(c["end"]), t, mark))
    with open(os.path.join(d, "transcript-subtitle.txt"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(sub_lines) + "\n")
    if n_flag:
        print("已标记 %d 条超长 cue（通常含画面卡片）" % n_flag)

    cites = extract_citations(cues)
    if cites:
        md = ["# 视频中出现的文献引用", "",
              "从画面卡片 OCR 提取，作者自己标注的出处。讨论时可直接引用核对。", "",
              "| 时间 | 文献 | 年份 | 核心概念 |", "|---|---|---|---|"]
        for c in cites:
            md.append("| %s | 《%s》 | %s | %s |" % (
                c["time"], c["title"], c["year"] or "—", c["concept"] or "—"))
        with open(os.path.join(d, "citations.md"), "w", encoding="utf-8") as fh:
            fh.write("\n".join(md) + "\n")
        print("提取到 %d 条文献引用 -> citations.md" % len(cites))

    with open(os.path.join(d, "term-map.json"), "w", encoding="utf-8") as fh:
        json.dump({"terms": term_map, "samples": samples[:120]}, fh, ensure_ascii=False, indent=1)

    # diff report
    md = ["# 05 — 字幕校正记录\n",
          "来源：作者的烧录字幕（`subtitle_ocr.txt`）比对 whisper 转写，按时间对齐后学习术语映射。\n",
          "- ASR 段落：%d" % len(asr),
          "- 字幕条：%d" % len(cues),
          "- 学到的术语：%d 条" % len(term_map),
          "- 实际替换：%d 处\n" % total_hits,
          "## 术语映射表\n",
          "| ASR 听成 | 实际 | 出现次数 |",
          "|---|---|---|"]
    for a, info in sorted(term_map.items(), key=lambda kv: -kv[1]["count"]):
        md.append("| %s | **%s** | %d |" % (a, info["to"], info["count"]))

    md.append("\n## 逐段校正（前 60 条）\n")
    for h in per_line_hits[:60]:
        md.append("### [%s]" % h["t"])
        md.append("- 原：%s" % h["before"])
        md.append("- 改：%s" % h["after"])
        md.append("")

    with open(os.path.join(d, "05-diff.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(md))

    write_gate(d, True, why, cues)

    print("replacements   : %d" % total_hits)
    print("outputs        : transcript-corrected.txt / term-map.json / 05-diff.md")
    print("")
    print("term map (top 20):")
    for a, info in sorted(term_map.items(), key=lambda kv: -kv[1]["count"])[:20]:
        print("   %-8s -> %-8s  x%d" % (a, info["to"], info["count"]))


if __name__ == "__main__":
    main()
