"""Unit tests for the OCR subtitle quality gate (correct_transcript.py).

Run with:  python -m unittest test/test_ocr_gate.py
"""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "douyin"))
import correct_transcript as ct  # noqa: E402


def cue(i, text):
    return {"start": i * 2, "end": i * 2 + 2, "text": text}


class TermMapTest(unittest.TestCase):
    def test_dictionary_veto_blocks_ocr_misread_but_keeps_real_fix(self):
        from collections import Counter
        pairs = Counter({
            ("入伍", "人伍"): 3,     # OCR misread of 入伍
            ("证审", "政审"): 2,     # ASR mishear, OCR has the right word
            ("GDP", "gdp"): 2,       # case-only difference, both non-words in jieba
        })
        term_map = ct.build_term_map(pairs, min_count=2)
        self.assertNotIn("入伍", term_map)
        self.assertEqual(term_map["证审"]["to"], "政审")
        self.assertEqual(term_map["GDP"]["to"], "gdp")


class OcrGateTest(unittest.TestCase):
    def test_clean_subtitles_matching_asr_pass(self):
        cues = [cue(i, "今天我们讲一下第%d个问题" % i) for i in range(6)]
        asr = [{"start": i * 2, "end": i * 2 + 2, "text": "今天我们讲一下第%d个问题。" % i}
               for i in range(6)]
        ok, why = ct.looks_like_subtitle(cues, asr=asr)
        self.assertTrue(ok, why)

    def test_gibberish_latin_fails(self):
        cues = [cue(i, "PHKWJQXV 途美" if i % 2 else "BDFGHJKLM 途美") for i in range(6)]
        asr = [{"start": 0, "end": 20, "text": "完全无关的语音内容在这里出现"}]
        ok, _why = ct.looks_like_subtitle(cues, asr=asr)
        self.assertFalse(ok)

    def test_low_asr_coverage_fails(self):
        asr_text = ("今天我们讲一下征兵从学校走还是从户籍地走，"
                    "大家一定要分清楚两者的区别，优待金和兵役安置都不一样。")
        cues = [cue(i, "魁梧斑斓") for i in range(6)]
        asr = [{"start": i * 2, "end": i * 2 + 2, "text": asr_text} for i in range(6)]
        ok, _why = ct.looks_like_subtitle(cues, asr=asr)
        self.assertFalse(ok)

    def test_watermark_repeats_fail_even_without_latin_noise(self):
        asr_text = ("今天我们讲一下征兵从学校走还是从户籍地走，"
                    "大家一定要分清楚两者的区别，优待金和兵役安置都不一样。")
        cues = [cue(i, "途美") for i in range(6)]
        asr = [{"start": i * 2, "end": i * 2 + 2, "text": asr_text} for i in range(6)]
        ok, _why = ct.looks_like_subtitle(cues, asr=asr)
        self.assertFalse(ok)

    def test_gate_file_and_stale_cleanup(self):
        with tempfile.TemporaryDirectory() as d:
            for name in ("transcript-corrected.txt", "transcript-subtitle.txt",
                         "term-map.json", "05-diff.md", "citations.md", "subtitle_ocr.txt"):
                with open(os.path.join(d, name), "w", encoding="utf-8") as fh:
                    fh.write("x")
            ct.write_gate(d, False, "测试拒绝", cues=[cue(0, "途美")])
            ct.remove_stale(d)
            with open(os.path.join(d, "ocr-gate.json"), encoding="utf-8") as fh:
                gate = json.load(fh)
            self.assertFalse(gate["ok"])
            self.assertEqual(gate["cues"], 1)
            for name in ("transcript-corrected.txt", "transcript-subtitle.txt",
                         "term-map.json", "05-diff.md", "citations.md"):
                self.assertFalse(os.path.exists(os.path.join(d, name)), name)
            # raw OCR output stays for debugging
            self.assertTrue(os.path.exists(os.path.join(d, "subtitle_ocr.txt")))


if __name__ == "__main__":
    unittest.main()
