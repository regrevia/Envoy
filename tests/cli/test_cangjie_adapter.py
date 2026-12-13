"""Pack -> Cangjie conversion: verbatim text, original places, honest labels."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from envoy_cli import cangjie_adapter, cli, evidence_pack, extensions, storage

MATERIAL = "mat-" + "2" * 24


@pytest.fixture(autouse=True)
def roots(tmp_path, monkeypatch):
    monkeypatch.setenv("ENVOY_LOCAL_DATA_DIR", str(tmp_path / "materials"))
    monkeypatch.setenv("ENVOY_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.delenv(extensions.ENV_FLAG, raising=False)
    storage.reset_root_cache()
    return tmp_path


def _block(block_id: str, text: str, locator: dict, order: int) -> dict:
    return {"id": block_id, "content": {"text": text}, "locator": locator, "order": order}


def _write_material(root, payload: dict) -> None:
    materials = root / "materials"
    materials.mkdir(parents=True, exist_ok=True)
    (materials / f"{MATERIAL}.json").write_text(
        json.dumps({"material_id": MATERIAL, "session_id": "s-1", **payload}), encoding="utf-8"
    )
    (materials / f"{MATERIAL}.expires").write_text("4102444800", encoding="utf-8")


def _pdf_material(root) -> None:
    _write_material(
        root,
        {
            "source_kind": "pdf",
            "source_url": "https://example.com/paper.pdf",
            "source_revision": "rev-7",
            "title_text": "A paper",
            "text": "one\ntwo",
            "page_count": 1,
            "blocks": [
                _block(
                    "blk-pdf-page-0001",
                    "one\ntwo",
                    {"type": "pdf_page", "page_number": 1, "locator_valid": True},
                    1,
                )
            ],
        },
    )


def _asr_video_material(root) -> None:
    _write_material(
        root,
        {
            "source_kind": "video",
            "source_url": "https://example.com/talk",
            "source_revision": "rev-8",
            "title_text": "A talk",
            "text": "hello there",
            "transcript_source": "asr",
            "blocks": [
                _block(
                    "blk-video-asr-0001",
                    "hello there",
                    {
                        "type": "video_time",
                        "source_url": "https://example.com/talk",
                        "start_seconds": 0.0,
                        "end_seconds": 4.0,
                    },
                    1,
                )
            ],
        },
    )


def _export(root, name: str = "pack") -> str:
    result = evidence_pack.write_pack(MATERIAL, root / name)
    return result["pack_dir"]


def test_pdf_segments_keep_their_page_and_count_as_source_text(roots):
    _pdf_material(roots)
    converted = cangjie_adapter.to_cangjie_material(_export(roots))

    assert converted["schema_version"] == cangjie_adapter.SCHEMA
    assert converted["pack_id"]
    assert converted["adapter"]["distilled"] is False
    segment = converted["segments"][0]
    assert segment["origin"] == "source"
    assert segment["text"] == "one\ntwo"
    assert segment["locator"] == {"type": "pdf_page", "page_number": 1, "locator_valid": True}
    assert segment["section_id"]
    assert segment["sha256"]


def test_asr_transcript_is_labelled_inferred_not_source(roots):
    _asr_video_material(roots)
    converted = cangjie_adapter.to_cangjie_material(_export(roots))

    segment = converted["segments"][0]
    assert segment["origin"] == "inferred"
    assert segment["locator_kind"] == "video_time"
    assert segment["locator"]["start_seconds"] == 0.0
    # The words are what was heard, so they are carried; the label says so.
    assert segment["text"] == "hello there"


def test_conversion_records_the_coverage_gap(roots):
    _write_material(
        roots,
        {
            "source_kind": "pdf",
            "source_url": "https://example.com/paper.pdf",
            "source_revision": "rev-7",
            "title_text": "A paper",
            "text": "one\ntwo",
            "page_count": 1,
            "source_coverage_unresolved": ["page 2 was not returned"],
            "blocks": [
                _block(
                    "blk-pdf-page-0001",
                    "one\ntwo",
                    {"type": "pdf_page", "page_number": 1, "locator_valid": True},
                    1,
                )
            ],
        },
    )
    pack_dir = _export(roots)

    # The gap travels with the material; the pack states it rather than hiding it.
    converted = cangjie_adapter.to_cangjie_material(pack_dir)
    assert converted["coverage"]["unresolved"] == ["page 2 was not returned"]


def test_a_hand_edited_coverage_file_is_refused_not_converted(roots):
    _pdf_material(roots)
    pack_dir = _export(roots)
    coverage_path = Path(pack_dir) / "coverage.json"
    coverage = json.loads(coverage_path.read_text(encoding="utf-8"))
    coverage["unresolved"] = ["page 2 was not returned"]
    coverage_path.write_text(json.dumps(coverage), encoding="utf-8")

    # Every file is pinned by the manifest in v2, so an edited coverage file is
    # damage: the converter refuses instead of reporting a gap it was handed.
    with pytest.raises(cangjie_adapter.AdapterError) as error:
        cangjie_adapter.to_cangjie_material(pack_dir)
    assert error.value.code == "pack_invalid"


def test_a_damaged_pack_is_refused_and_nothing_is_written(roots, tmp_path):
    _pdf_material(roots)
    pack_dir = _export(roots)
    target = tmp_path / "out" / "cangjie.json"
    file_path = next((Path(pack_dir) / "evidence").rglob("*.txt"))
    file_path.write_text("tampered", encoding="utf-8")

    with pytest.raises(cangjie_adapter.AdapterError) as caught:
        cangjie_adapter.to_cangjie_material(pack_dir)
    assert caught.value.code == "pack_invalid"
    assert not target.exists()


def test_conversion_leaves_the_pack_byte_identical(roots):
    _pdf_material(roots)
    pack_dir = Path(_export(roots))
    before = {path.relative_to(pack_dir): path.read_bytes() for path in pack_dir.rglob("*") if path.is_file()}

    cangjie_adapter.to_cangjie_material(pack_dir)

    after = {path.relative_to(pack_dir): path.read_bytes() for path in pack_dir.rglob("*") if path.is_file()}
    assert before == after


def test_write_replaces_the_target_atomically(roots, tmp_path):
    _pdf_material(roots)
    converted = cangjie_adapter.to_cangjie_material(_export(roots))
    target = tmp_path / "out" / "cangjie.json"
    target.parent.mkdir()

    written = cangjie_adapter.write(converted, target)
    assert written == target
    assert json.loads(target.read_text(encoding="utf-8"))["schema_version"] == cangjie_adapter.SCHEMA
    leftovers = [path.name for path in target.parent.iterdir() if path.name != target.name]
    assert leftovers == []


def test_cli_conversion_needs_the_capability(roots, capsys, tmp_path):
    _pdf_material(roots)
    pack_dir = _export(roots)
    out = tmp_path / "out" / "cangjie.json"

    code = cli.main(["evidence", "cangjie", "--pack", pack_dir, "--out", str(out)])
    assert code == 1
    assert "extension_disabled" in capsys.readouterr().out
    assert not out.exists()

    extensions.set_enabled(extensions.CANGJIE_ADAPTER, True)
    assert cli.main(["evidence", "cangjie", "--pack", pack_dir, "--out", str(out)]) == 0
    assert out.is_file()
    assert "distilled: no" in capsys.readouterr().out


def _pages(root, revision, pages):
    _write_material(root, {
        "source_kind": "pdf", "source_url": "https://example.com/paper.pdf",
        "source_revision": revision, "title_text": "A paper", "text": "\n".join(pages.values()),
        "blocks": [
            _block(f"blk-pdf-page-{page:04}", text, {"type": "pdf_page", "page_number": page}, page)
            for page, text in pages.items()
        ],
    })
    return _export(root, revision)


def test_incremental_export_matches_by_content_then_locator(roots, capsys):
    from envoy_cli import knowledge_units

    old = _pages(roots, "rev-1", {1: "Stable", 2: "Old words", 3: "Moved", 4: "Absent"})
    segments = cangjie_adapter.to_cangjie_material(old)["segments"]
    ref = segments[1]
    unit = knowledge_units.create_unit({
        "type": "principle", "title": "Recheck me", "summary": "Cites page two",
        "source_refs": [{"material_id": MATERIAL, "source_revision": "rev-1",
                         "evidence_id": ref["evidence_id"], "locator": ref["locator"]}],
    })
    new = _pages(roots, "rev-2", {1: "Stable", 2: "New words", 5: "Moved", 6: "Fresh"})
    extensions.set_enabled(extensions.CANGJIE_ADAPTER, True)
    args = ["evidence", "cangjie", "--pack", new, "--previous-pack", old, "--out"]
    assert cli.main([*args, str(roots / "delta.json")]) == 0
    assert "1 modified" in capsys.readouterr().out
    output = json.loads((roots / "delta.json").read_text())
    changes = output["changes"]
    assert len(output["segments"]) == 4
    assert len(changes["added"]) == len(changes["unchanged"]) == 1
    assert changes["missing"] == [segments[3]["evidence_id"]]
    assert list(changes["moved"]) == [segments[2]["evidence_id"]]
    assert list(changes["modified"]) == [ref["evidence_id"]]
    assert changes["affected_unit_ids"] == [unit["unit_id"]]
    assert knowledge_units.load_unit(unit["unit_id"]) == unit
    assert cli.main([*args, str(roots / "delta.md")]) == 0
    markdown = (roots / "delta.md").read_text()
    assert "New words" in markdown and "Fresh" in markdown and "Stable" not in markdown
    assert "Old words" not in markdown and "page_number" in markdown


def test_incremental_export_rejects_unrelated_or_damaged_baseline(roots):
    old = _pages(roots, "rev-1", {1: "Original"})
    _asr_video_material(roots)
    current = _export(roots, "video")
    with pytest.raises(cangjie_adapter.AdapterError) as err:
        cangjie_adapter.to_cangjie_material(current, previous_pack=old)
    assert err.value.code == "source_mismatch"
    next((Path(old) / "evidence").rglob("*.txt")).write_text("altered")
    with pytest.raises(cangjie_adapter.AdapterError) as err:
        cangjie_adapter.to_cangjie_material(current, previous_pack=old)
    assert err.value.code == "pack_invalid"


def test_incremental_duplicate_passages_and_truncated_prefixes(roots):
    old = _pages(roots, "rev-1", {1: "Same", 2: "Same"})
    new = _pages(roots, "rev-2", {2: "Same", 3: "Same"})
    result = cangjie_adapter.to_cangjie_material(new, previous_pack=old)
    assert len(result["changes"]["unchanged"]) == len(result["changes"]["moved"]) == 1
    before = cangjie_adapter.to_cangjie_material(old)
    before["coverage"]["truncated_evidence_ids"].append(before["segments"][1]["evidence_id"])
    changes = cangjie_adapter._changes(before, cangjie_adapter.to_cangjie_material(old))
    assert len(changes["modified"]) == 1
    assert changes["coverage_changed"]
