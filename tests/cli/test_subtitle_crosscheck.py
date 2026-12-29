"""Tests for cross-checking ASR cues against burned-in subtitle cues."""

from collections import Counter

import pytest

from envoy_cli import subtitle_crosscheck as cc


def _require_jieba():
    pytest.importorskip("jieba")


def test_normalise_strips_punctuation_and_spaces():
    assert cc.normalise("你好，世界！ abc 123") == "你好世界abc123"


def test_build_term_map_keeps_repeated_substitution():
    term_map = cc.build_term_map(Counter({("荒板", "荒坂"): 5, ("刀下", "当下"): 1}))
    assert term_map == {"荒板": {"to": "荒坂", "count": 5}}


def test_build_term_map_drops_single_occurrence():
    assert cc.build_term_map(Counter({("刀下", "当下"): 1})) == {}


def test_build_term_map_never_touches_pronouns():
    got = cc.build_term_map(Counter({("它们", "他们"): 9}))
    assert got == {}, "swapping pronouns silently changes meaning"


def test_build_term_map_drops_shadowed_shorter_source():
    got = cc.build_term_map(Counter({("荒板", "荒坂"): 3, ("板", "坂"): 2}))
    assert "板" not in got
    assert got["荒板"]["to"] == "荒坂"


def test_build_term_map_accepts_plain_dict():
    got = cc.build_term_map({("荒板", "荒坂"): 2})
    assert got["荒板"]["to"] == "荒坂"


def test_apply_term_map_is_longest_key_first():
    term_map = {
        "合规": {"to": "hg", "count": 2},
        "规": {"to": "X", "count": 2},
    }
    out, hits = cc.apply_term_map("资产怎么合规过冬", term_map)
    assert out == "资产怎么hg过冬"
    assert ("合规", "hg") in hits


def test_apply_term_map_reports_no_hits_for_clean_text():
    term_map = {"荒板": {"to": "荒坂", "count": 3}}
    out, hits = cc.apply_term_map("没有需要修改的内容", term_map)
    assert out == "没有需要修改的内容"
    assert hits == []


def test_collect_pairs_finds_recurring_substitution():
    _require_jieba()
    asr = [
        {"start": 0.0, "end": 10.0, "text": "荒板公司很有名"},
        {"start": 10.0, "end": 20.0, "text": "荒板公司又来了"},
    ]
    subs = [
        {"start": 0.0, "end": 10.0, "text": "荒坂公司很有名"},
        {"start": 10.0, "end": 20.0, "text": "荒坂公司又来了"},
    ]
    pairs, samples = cc.collect_pairs(asr, subs)
    assert pairs[("荒板", "荒坂")] == 2
    assert len(samples) == 2


def test_collect_pairs_tolerates_small_time_slack():
    _require_jieba()
    asr = [{"start": 0.0, "end": 5.0, "text": "荒板公司"}]
    subs = [{"start": 5.5, "end": 7.0, "text": "荒坂公司"}]
    # 0.5s past the ASR end is within the alignment slack
    pairs, _samples = cc.collect_pairs(asr, subs)
    assert pairs == Counter({("荒板", "荒坂"): 1})


def test_crosscheck_cues_end_to_end():
    _require_jieba()
    asr = [
        {"start": 0.0, "end": 10.0, "text": "荒板公司很有名"},
        {"start": 10.0, "end": 20.0, "text": "荒板公司又来了"},
        {"start": 20.0, "end": 30.0, "text": "没有可修的句子"},
    ]
    subs = [
        {"start": 0.0, "end": 10.0, "text": "荒坂公司很有名"},
        {"start": 10.0, "end": 20.0, "text": "荒坂公司又来了"},
        {"start": 20.0, "end": 30.0, "text": "没有可修的句子"},
    ]

    result = cc.crosscheck_cues(asr, subs)

    assert result["status"] == "ready"
    assert result["term_map"] == {"荒板": {"to": "荒坂", "count": 2}}
    assert result["replacements"] == 2
    assert [cue["text"] for cue in result["cues"]] == [
        "荒坂公司很有名",
        "荒坂公司又来了",
        "没有可修的句子",
    ]
    # the original cues are not mutated
    assert asr[0]["text"] == "荒板公司很有名"
    assert len(result["diff"]) == 2
    assert result["diff"][0]["before"] == "荒板公司很有名"
    assert result["diff"][0]["after"] == "荒坂公司很有名"


def test_crosscheck_cues_reports_no_change_when_nothing_recurs():
    _require_jieba()
    asr = [{"start": 0.0, "end": 10.0, "text": "刀下这个时间节点"}]
    subs = [{"start": 0.0, "end": 10.0, "text": "当下这个时间节点"}]
    result = cc.crosscheck_cues(asr, subs)
    assert result["status"] == "no_change"
    assert result["replacements"] == 0
    assert result["cues"][0]["text"] == "刀下这个时间节点"


def test_crosscheck_raises_when_jieba_missing(monkeypatch):
    monkeypatch.setitem(__import__("sys").modules, "jieba", None)
    with pytest.raises(cc.CrosscheckUnavailable):
        cc.crosscheck_cues(
            [{"start": 0.0, "end": 1.0, "text": "一句话"}],
            [{"start": 0.0, "end": 1.0, "text": "一句话"}],
        )


def test_replacement_does_not_cascade():
    result, hits = cc.apply_term_map("甲乙", {"甲": {"to": "乙"}, "乙": {"to": "丙"}})
    assert result == "乙丙"
    assert len(hits) == 2
