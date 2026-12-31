# BENCH-026: LSM-Style Key-Value Store

Repair only models.py, wal.py, memtable.py, sstable.py, and store.py.
Python stdlib only; no network, sleeps, or paid services.

## API and invariants

- models.Entry(seq, key, value): value is a str or the TOMBSTONE marker.
  Keep the starter frame format. encode_frame returns the JSON body
  (seq, key, val) followed by "|" and the decimal CRC32 of its UTF-8
  bytes, without a newline. decode_frame accepts a final newline and
  raises StorageError for corrupt or malformed frames.
- wal.WAL(path): append() writes+flushes; recover() returns a list of
  entries in order and raises StorageError on corruption. truncate() resets the log.
- memtable.MemTable: sorted-by-key iteration via iter_entries();
  delete() writes a tombstone entry. len() counts only live keys, excluding
  tombstones. get() and iter_entries() still expose the latest entry for
  each key, including tombstones. Writing a new value revives a deleted key.
- sstable.write_segment writes entries strictly ordered by key;
  merge_segments(paths) keeps the highest-seq entry per key and drops
  tombstones when drop_tombstones is set.
- store.KVStore(dir): keep the public mem and wal attributes. Replay
  the WAL into mem on open. put() requires a nonempty str key and a str
  value (StorageError otherwise) and appends to the WAL first.
  get() checks memtable then segments newest-first, honoring tombstones
  (NotFoundError); delete() writes a tombstone; flush() seals the
  memtable to a new segment AND truncates the WAL, even when it contains
  only tombstones. An empty buffer needs no flush. compact() merges all
  segments into seg0000.log, dropping tombstones even for a single
  segment. After reopening, new sequence numbers must exceed all those
  in the recovered WAL and stored segments.

Visible tests are smoke coverage, not the complete specification.
