import tempfile

import pytest

from memtable import MemTable
from models import Entry, NotFoundError, StorageError, TOMBSTONE, decode_frame, encode_frame
from sstable import read_segment
from store import KVStore


def test_put_get_smoke():
    with tempfile.TemporaryDirectory() as td:
        kv = KVStore(td)
        kv.put("k", "v")
        assert kv.get("k") == "v"
        kv.close()


def test_reopen_smoke():
    with tempfile.TemporaryDirectory() as td:
        kv = KVStore(td)
        kv.put("k", "v")
        kv.close()
        kv2 = KVStore(td)
        assert kv2.get("k") == "v"
        kv2.close()


def test_frame_requires_a_valid_checksum():
    body = encode_frame(Entry(1, "k", "v")).rpartition("|")[0]
    with pytest.raises(StorageError):
        decode_frame(body + "|oops")


def test_compact_one_segment(tmp_path):
    store = KVStore(str(tmp_path))
    try:
        store.put("keep", "a")
        store.put("drop", "b")
        store.delete("drop")
        store.flush()
        store.compact()
        assert [e.key for e in read_segment(str(tmp_path / "seg0000.log"))] == ["keep"]
    finally:
        store.close()


def test_live_count_and_delete_only_flush(tmp_path):
    mem = MemTable()
    mem.put(Entry(1, "k", "value"))
    mem.delete(2, "k")
    assert len(mem) == 0
    assert [e.value for e in mem.iter_entries()] == [TOMBSTONE]
    mem.put(Entry(3, "k", "restored"))
    assert len(mem) == 1

    store = KVStore(str(tmp_path))
    try:
        store.put("k", "value")
        store.flush()
        store.delete("k")
        store.flush()
        assert not store.wal.recover()
    finally:
        store.close()
    store = KVStore(str(tmp_path))
    try:
        with pytest.raises(NotFoundError):
            store.get("k")
    finally:
        store.close()
