"""Offline controls for the pinned-PR source corroboration tool."""
from contextlib import closing
import hashlib
import json
import sqlite3
from types import SimpleNamespace

import pytest

import verify_neon_source_receipt as verifier


def _example(tmp_path):
    evidence = b'{"type":"init"}\n'
    (tmp_path / "trace.ndjson").write_bytes(evidence)
    row = dict.fromkeys(verifier.ROW_FIELDS, None)
    row.update({
        "notes": json.dumps({"slot_id": "example"}),
        "evidence_ref": "trace.ndjson",
        "evidence_hash": hashlib.sha256(evidence).hexdigest(),
        "model": verifier.NEON_MODEL,
        "source_kind": "live",
        "verification_status": "passed",
        "cost_usd": 0.25,
        "evaluator_hash": "example-evaluator-hash",
    })
    return row


def _connection(rows):
    conn = sqlite3.connect(":memory:")
    columns = verifier.QUERY_FIELDS
    conn.execute("CREATE TABLE runs (" + ",".join(columns) + ")")
    conn.executemany(
        "INSERT INTO runs VALUES (" + ",".join("?" for _ in columns) + ")",
        [[row[key] for key in columns] for row in rows],
    )
    return conn


def test_matching_rows_and_evidence(tmp_path):
    row = _example(tmp_path)
    with closing(_connection([row])) as conn:
        result = verifier.compare_source(conn, {"example": row}, tmp_path)
    assert result["neon_rows_and_hashes_match"]
    assert result["source_evidence_hash_comparison"] == {"as_committed": 1}


@pytest.mark.parametrize(
    "mutation, counter, expected",
    [
        ({"evidence_hash": "bad"}, "source_evidence_hash_comparison", {"mismatch": 1}),
        ({"evidence_hash": None}, "source_evidence_hash_comparison", {"no_original_hash": 1}),
        ({"verification_status": "failed"}, "slot_field_discrepancies", {"verification_status": 1}),
        ({"evaluator_hash": "bad"}, "slot_field_discrepancies", {"evaluator_hash": 1}),
        ({"cost_usd": 0}, "slot_field_discrepancies", {"cost_usd": 1}),
        ({"evidence_ref": "missing.ndjson"}, "slot_field_discrepancies", {"evidence_ref": 1}),
        ({"notes": "null"}, "missing_expected_slots", 1),
    ],
)
def test_missing_or_wrong_source_fields_fail(tmp_path, mutation, counter, expected):
    row = _example(tmp_path)
    with closing(_connection([{**row, **mutation}])) as conn:
        result = verifier.compare_source(conn, {"example": row}, tmp_path)
    assert not result["neon_rows_and_hashes_match"]
    assert result[counter] == expected


def test_duplicate_and_extra_neon_slots_fail(tmp_path):
    row = _example(tmp_path)
    extra = {**row, "notes": json.dumps({"slot_id": "hidden-extra-id"})}
    with closing(_connection([row, row, extra])) as conn:
        result = verifier.compare_source(conn, {"example": row}, tmp_path)
    assert not result["neon_rows_and_hashes_match"]
    assert result["duplicate_expected_slots"] == result["extra_neon_rows"] == 1
    assert "hidden-extra-id" not in json.dumps(result)


def test_crlf_conversion_is_explicit_but_not_original_bytes(tmp_path):
    row = _example(tmp_path)
    modified = {**row, "evidence_hash": hashlib.sha256(
        (tmp_path / "trace.ndjson").read_bytes().replace(b"\n", b"\r\n")
    ).hexdigest()}
    with closing(_connection([modified])) as conn:
        result = verifier.compare_source(conn, {"example": row}, tmp_path)
    assert result["neon_rows_and_hashes_match"]
    assert result["source_evidence_hash_comparison"] == {"crlf_equivalent": 1}


def test_receipt_does_not_create_missing_source_or_change_existing_db(tmp_path):
    original, backup = tmp_path / "original.db", tmp_path / "backup.db"
    with pytest.raises(FileNotFoundError):
        verifier.backup_readonly(original, backup)
    assert not original.exists()
    with closing(sqlite3.connect(original)) as src:
        src.execute("CREATE TABLE sample (value TEXT)")
        src.execute("INSERT INTO sample VALUES ('private')")
        src.commit()
    original_bytes = original.read_bytes()
    verifier.backup_readonly(original, backup)
    assert original.read_bytes() == original_bytes
    with closing(sqlite3.connect(backup)) as copy:
        assert copy.execute("SELECT value FROM sample").fetchone() == ("private",)


def test_wal_content_included(tmp_path):
    original, backup = tmp_path / "original.db", tmp_path / "backup.db"
    with closing(sqlite3.connect(original)) as src:
        assert src.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)
        src.execute("CREATE TABLE sample (value TEXT)")
        src.execute("INSERT INTO sample VALUES ('committed-in-wal')")
        src.commit()
        verifier.backup_readonly(original, backup)
    with closing(sqlite3.connect(backup)) as copy:
        assert copy.execute("SELECT value FROM sample").fetchone() == ("committed-in-wal",)


def test_export_comparison_excludes_only_volatile_fields():
    published = {"runs": [], "generated_at": "old", "build_identity": "old", "campaign": {}}
    fresh = {**published, "generated_at": "new", "build_identity": "new"}
    assert verifier.compare_exports(published, fresh)["nonvolatile_export_matches"]
    fresh["campaign"] = {"value": 1}
    fresh["sensitive-unexpected-key"] = "private"
    result = verifier.compare_exports(published, fresh)
    assert not result["nonvolatile_export_matches"]
    assert result["different_known_nonvolatile_sections"] == ["campaign"]
    assert result["unknown_changed_section_count"] == 1
    assert "sensitive-unexpected-key" not in json.dumps(result)


def test_wrong_head_rejected(monkeypatch, tmp_path):
    monkeypatch.setattr(
        verifier.subprocess, "run", lambda *args, **kwargs: SimpleNamespace(stdout="wrong")
    )
    with pytest.raises(ValueError, match="revision"):
        verifier.load_pinned_snapshot(tmp_path)


def test_wrong_snapshot_rejected(monkeypatch, tmp_path):
    monkeypatch.setattr(
        verifier.subprocess, "run",
        lambda *args, **kwargs: SimpleNamespace(stdout=verifier.PINNED_HEAD),
    )
    path = tmp_path / "dashboard/public/data.json"
    path.parent.mkdir(parents=True)
    path.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="snapshot"):
        verifier.load_pinned_snapshot(tmp_path)


def test_cli_errors_do_not_expose_database_contents(monkeypatch, capsys):
    def fail(*args, **kwargs):
        raise sqlite3.OperationalError("secret path and database contents")
    monkeypatch.setattr(verifier, "run_receipt", fail)
    assert verifier.main(["checkout", "source.db", "--control"]) == 2
    capture = capsys.readouterr()
    assert "secret" not in capture.out + capture.err
    assert json.loads(capture.out)["all_offline_comparisons_match"] is False


@pytest.mark.parametrize("code", [0, 1])
def test_exit_status_propagates_comparison_result(monkeypatch, capsys, code):
    monkeypatch.setattr(
        verifier, "run_receipt", lambda *args, **kwargs: ({"test_match": code == 0}, code)
    )
    assert verifier.main(["checkout", "source.db", "--control"]) == code
    assert json.loads(capsys.readouterr().out) == {"test_match": code == 0}
