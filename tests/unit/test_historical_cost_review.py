"""The archival UI projection must not erase evidence or overwrite its source."""

import json

import pytest

from scripts import prepare_historical_cost_review as review
import build_data


def test_refuses_unpinned_snapshot():
    with pytest.raises(ValueError, match="hash differs"):
        review.prepare(b"{}", b"{}")


def test_active_projection_cannot_be_overwritten_by_db_export(tmp_path, monkeypatch):
    published = tmp_path / "public" / "data.json"
    published.parent.mkdir()
    before = json.dumps({"cost_review": {"policy": review.POLICY}, "runs": []})
    published.write_text(before, encoding="utf-8")
    monkeypatch.setattr(build_data, "OUTPUT_PATH", published)

    def unexpected(**kwargs):
        pytest.fail("Attempted to read source DB before checking publication guard")

    monkeypatch.setattr(build_data, "build_data_payload", unexpected)
    with pytest.raises(ValueError, match="separate output path"):
        build_data.export_data(published)
    assert published.read_text(encoding="utf-8") == before


def test_separate_reconciliation_export_remains_available(tmp_path, monkeypatch):
    published = tmp_path / "data.json"
    published.write_text('{"cost_review":{"policy":"active"}}', encoding="utf-8")
    monkeypatch.setattr(build_data, "OUTPUT_PATH", published)
    monkeypatch.setattr(
        build_data, "build_data_payload", lambda **kw: {"runs": [], "tasks": []}
    )
    candidate = tmp_path / "reconcile.json"
    assert build_data.export_data(candidate) == candidate
    assert json.loads(candidate.read_text()) == {"runs": [], "tasks": []}
    assert json.loads(published.read_text())["cost_review"]["policy"] == "active"


def test_missing_db_explicit_canonical_override_preserves_review(tmp_path, monkeypatch):
    published = tmp_path / "data.json"
    before = '{"cost_review":{"policy":"active"},"runs":[]}'
    published.write_text(before, encoding="utf-8")
    monkeypatch.setattr(build_data, "OUTPUT_PATH", published)
    monkeypatch.setenv("AI_LAB_OUTPUT_PATH", str(published))
    monkeypatch.setenv("AI_LAB_DB_PATH", str(tmp_path / "absent.db"))
    build_data.main()
    assert published.read_text() == before


@pytest.mark.parametrize(
    "content",
    [
        '{"cost_review":{"policy":"active"},"runs":[]}',
        '{"cost_review":{},"runs":[]}',
        '{"cost_review":null,"runs":[]}',
        '{"runs":[{"provisional_cost":{}}]}',
    ],
)
def test_hydrate_review_refuses_before_creating_or_overwriting_db(tmp_path, content):
    from scripts import hydrate_db

    projection = tmp_path / "review.json"
    projection.write_text(content, encoding="utf-8")
    target = tmp_path / "existing.db"
    with pytest.raises(ValueError, match="not a source ledger"):
        hydrate_db.hydrate_db_from_snapshot(projection, target)
    assert not target.exists()
    target.write_bytes(b"untouched")
    sidecars = [tmp_path / f"existing.db{x}" for x in ("-wal", "-journal", "-shm")]
    for sidecar in sidecars:
        sidecar.write_bytes(b"untouched-sidecar")
    with pytest.raises(ValueError, match="not a source ledger"):
        hydrate_db.hydrate_db_from_snapshot(projection, target, overwrite=True)
    assert target.read_bytes() == b"untouched"
    assert all(sidecar.read_bytes() == b"untouched-sidecar" for sidecar in sidecars)
