"""Visible smoke tests for BENCH-030 (not the full spec)."""
import pytest

from db import DB
from txn import ConflictError


def test_write_read():
    db = DB()
    t = db.begin("t1")
    t.write("k", "v")
    t.commit()
    assert db.begin("t2").read("k") == "v"


def test_conflict_aborts_the_entire_transaction():
    db = DB()
    first, second = db.begin("first"), db.begin("second")
    second.write("extra", "uncommitted")
    second.write("shared", "loser")
    first.write("shared", "winner")
    first.commit()
    with pytest.raises(ConflictError):
        second.commit()
    assert second.state == "aborted"
    with pytest.raises(ConflictError):
        second.commit()
    reader = db.begin("reader")
    assert reader.read("shared") == "winner"
    assert reader.read("extra") is None
    reader.write("extra", "free")
    reader.commit()


def test_snapshot_reads():
    db = DB()
    t1 = db.begin("t1")
    t1.write("k", "v1")
    t1.commit()
    t2 = db.begin("t2")
    t2.write("k", "v2")
    t2.commit()
    assert db.begin("t3").read("k") == "v2"
