from typing import Callable, List


def run_backfill(state, job_id: str, rows: List[int], batch_size: int, handler: Callable[[int], None]) -> int:
    # Bug: ignores saved cursor and replays from index 0
    processed = 0
    for r in rows:
        handler(r)
        processed += 1
    state.cursors[job_id] = processed
    return processed
