"""Small OCR regression evaluation (step 4).

Scores OCR run directories (output of douyin/ocr_subtitle.py +
correct_transcript.py) against the hand-checked fixtures in
test/fixtures/ocr/manifest.json.

Usage:
    python test/ocr_eval.py --runs DIR [--manifest PATH] [--json OUT]

DIR must contain one subdirectory per video id (yang, qmz, ai, fancy, yiming,
or `final-<id>`), each holding subtitle_ocr.txt / subtitle_ocr.json and
transcript.txt (the ASR file). Metrics per video + overall:
  - cues / frames with text / elapsed seconds (if recorded)
  - ASR overlap: mean CJK char coverage, support ratio, via correct_transcript
  - gibberish-latin cue count (should be 0)
  - gate verdict (ocr-gate.json, or recomputed with looks_like_subtitle)
  - sampled CER: fixture expected text vs OCR frame text within +-2s of the
    fixture timestamp (best candidate); aggregate CER =
    sum(best edit distance) / sum(reference length)
Pass criteria (chosen 2026-12-19): every gate ok, junk cues 0, aggregate
CER <= 5%, every video's mean ASR coverage >= 85%.
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "douyin"))
import correct_transcript as ct  # noqa: E402

CER_LIMIT = 0.05
ASR_LIMIT = 0.85
WINDOW = 2.0


def norm(s):
    return ct.normalise(s or "").lower()


def levenshtein(a, b):
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1,
                           prev[j - 1] + (0 if ca == cb else 1)))
        prev = cur
    return prev[-1]


def find_run_dir(runs_dir, video):
    for name in (video, "final-" + video, "run-" + video):
        p = os.path.join(runs_dir, name)
        if os.path.isdir(p):
            return p
    return None


def evaluate_run(run_dir):
    jpath = os.path.join(run_dir, "subtitle_ocr.json")
    tpath = os.path.join(run_dir, "subtitle_ocr.txt")
    with open(jpath, encoding="utf-8") as fh:
        j = json.load(fh)
    frames = j.get("frames", [])
    cues = ct.parse_subs(tpath) if os.path.exists(tpath) else []
    asr_path = os.path.join(run_dir, "transcript.txt")
    asr = ct.parse_asr(asr_path) if os.path.exists(asr_path) else []
    texts = [c["text"] for c in cues if c["text"].strip()]
    noise = ct._latin_noise_cues(texts)
    short = sum(1 for t in texts if len(norm(t)) < 2)
    cov = ct.asr_coverage(cues, asr)
    gate_path = os.path.join(run_dir, "ocr-gate.json")
    gate_ok, gate_reason = None, ""
    if os.path.exists(gate_path):
        with open(gate_path, encoding="utf-8") as fh:
            g = json.load(fh)
        gate_ok, gate_reason = bool(g.get("ok")), str(g.get("reason") or "")
    else:
        gate_ok, gate_reason = ct.looks_like_subtitle(cues, asr=asr)
    return {
        "frames": frames,
        "cues": len(texts),
        "frames_with_text": sum(1 for f in frames if f.get("text", "").strip()),
        "elapsed_s": j.get("elapsed_s"),
        "band": j.get("band"),
        "asr_mean": cov[0] if cov else None,
        "asr_support": cov[1] if cov else None,
        "noise_cues": noise,
        "short_cues": short,
        "gate_ok": gate_ok,
        "gate_reason": gate_reason,
    }


def score_fixture(items, runs):
    results = []
    total_err = 0
    total_ref = 0
    for it in items:
        run = runs.get(it["video"])
        ref = norm(it["expected"])
        best = None
        best_text = None
        if run is not None:
            cands = [norm(f.get("text", "")) for f in run["frames"]
                     if abs(float(f.get("time", -999)) - it["time"]) <= WINDOW
                     and f.get("text", "").strip()]
            for c in cands:
                d = levenshtein(ref, c)
                if best is None or d < best:
                    best, best_text = d, c
        if best is None:
            best = len(ref)
        total_err += best
        total_ref += len(ref)
        results.append({
            "id": it["id"], "video": it["video"], "time": it["time"],
            "expected": it["expected"], "matched": best_text,
            "errors": best, "ref_len": len(ref),
            "cer": round(best / max(len(ref), 1), 3),
        })
    return results, total_err, total_ref


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", required=True)
    ap.add_argument("--manifest", default=os.path.join(HERE, "fixtures", "ocr", "manifest.json"))
    ap.add_argument("--json", default=None, help="write full result JSON here")
    a = ap.parse_args()

    with open(a.manifest, encoding="utf-8") as fh:
        manifest = json.load(fh)
    items = manifest.get("items", [])
    video_ids = sorted({it["video"] for it in items})
    runs = {}
    print("== per-video ==")
    for vid in video_ids:
        rd = find_run_dir(a.runs, vid)
        if rd is None:
            print("%-8s MISSING run dir under %s" % (vid, a.runs))
            continue
        r = evaluate_run(rd)
        runs[vid] = r
        mean = "%.0f%%" % (r["asr_mean"] * 100) if r["asr_mean"] is not None else "n/a"
        elapsed = "%.0fs" % r["elapsed_s"] if r["elapsed_s"] is not None else "n/a"
        band = r["band"] or {}
        band_s = "%.2f-%.2f" % (band.get("y0", 0), band.get("y1", 0)) if band else "n/a"
        print("%-8s cues=%-4d frames=%-4d text=%-4d elapsed=%-6s band=%-9s "
              "asr=%-5s support=%s gate=%s noise=%d short=%d" % (
                  vid, r["cues"], len(r["frames"]), r["frames_with_text"], elapsed, band_s,
                  mean, "%.0f%%" % ((r["asr_support"] or 0) * 100), "PASS" if r["gate_ok"] else "REJECT",
                  r["noise_cues"], r["short_cues"]))

    results, total_err, total_ref = score_fixture(items, runs)
    print("")
    print("== sampled CER ==")
    for r in results:
        print("%-13s ref=%-3d err=%-2d cer=%.1f%%  expected=%s | matched=%s" % (
            r["id"], r["ref_len"], r["errors"], r["cer"] * 100, r["expected"], r["matched"] or "(none)"))
    cer = total_err / max(total_ref, 1)
    print("")
    print("== summary ==")
    print("sampled CER: %d errors / %d chars = %.2f%% (limit %.0f%%)" % (
        total_err, total_ref, cer * 100, CER_LIMIT * 100))
    all_gate = all(r["gate_ok"] for r in runs.values()) and len(runs) == len(video_ids)
    all_junk = all(r["noise_cues"] == 0 and r["short_cues"] == 0 for r in runs.values())
    all_asr = all((r["asr_mean"] is not None and r["asr_mean"] >= ASR_LIMIT) for r in runs.values())
    ok = all_gate and all_junk and all_asr and cer <= CER_LIMIT
    print("gate all PASS: %s | junk 0: %s | ASR >= %.0f%%: %s | CER <= %.0f%%: %s -> %s" % (
        all_gate, all_junk, ASR_LIMIT * 100, all_asr, CER_LIMIT * 100, cer <= CER_LIMIT,
        "PASS" if ok else "FAIL"))
    if a.json:
        with open(a.json, "w", encoding="utf-8") as fh:
            json.dump({
                "runs": {k: {kk: vv for kk, vv in v.items() if kk != "frames"} for k, v in runs.items()},
                "fixtures": results, "cer": cer, "pass": ok,
            }, fh, ensure_ascii=False, indent=1)
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
