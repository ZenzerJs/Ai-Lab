from typing import Callable, List


def run_backfill(state, job_id: str, rows: List[int], batch_size: int, handler: Callable[[int], None]) -> int:
    start = int(state.cursors.get(job_id, 0))
    processed = 0
    for idx in range(start, len(rows), max(1, batch_size)):
        chunk = rows[idx: idx + max(1, batch_size)]
        for row in chunk:
            handler(row)
            processed += 1
        state.cursors[job_id] = idx + len(chunk)
    return processed
