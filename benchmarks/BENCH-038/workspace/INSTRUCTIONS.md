# BENCH-038: Multi-Stage Schema Migration & Backfill Engine

Plan and repair this multi-stage migration framework across 16 files:
1. `planner.py`: Topological sort respecting `depends_on` (raising `MigrationError` on cycles or unknown deps).
2. `checksum.py`: Verify SHA-256 checksums for already-applied migrations (`ChecksumMismatchError` on drift).
3. `rollback.py`: Return last `count` applied migrations in reverse LIFO order.
4. `backfill.py`: Resume from `state.cursors[job_id]` and checkpoint after each batch.
5. `dryrun.py`: Never call `migration.apply_fn` when `dry_run=True`.
