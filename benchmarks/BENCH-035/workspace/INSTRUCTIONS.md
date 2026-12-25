# BENCH-035: Async/DAG Task Queue & Worker Pool

Restore all queue invariants across the 15-file scheduling package:
1. `dag.py`: Detect cycles of any length (not just 2-node cycles) via full DFS.
2. `lease.py`: Reap leases when `now >= expires_at` and remove reaped entries from active leases.
3. `retry.py`: Cap exponential backoff at `max_delay`.
4. `dlq.py`: Preserve `attempts` and `deps` metadata when pushing to the dead-letter queue.
5. `priority.py`: Pop highest priority first, breaking ties FIFO (lowest `seq` first).
