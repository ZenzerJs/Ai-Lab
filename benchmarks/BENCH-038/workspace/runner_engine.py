from typing import Callable, List
from backfill import run_backfill
from checksum import compute_checksum, verify_checksums
from dryrun import execute_apply
from lock import MigrationLock
from models import Migration
from planner import order_migrations
from rollback import plan_rollback
from state import SchemaState


class MigrationRunner:
    def __init__(self, state: SchemaState) -> None:
        self.state = state
        self.lock = MigrationLock()

    def apply_all(self, migrations: List[Migration], dry_run: bool = False) -> List[str]:
        self.lock.acquire()
        try:
            ordered = order_migrations(migrations)
            verify_checksums(ordered, self.state.checksums)
            applied_now = []
            for m in ordered:
                if m.mig_id in self.state.applied:
                    continue
                execute_apply(m, self.state, dry_run=dry_run)
                if not dry_run:
                    self.state.applied.append(m.mig_id)
                    self.state.checksums[m.mig_id] = compute_checksum(m.sql)
                applied_now.append(m.mig_id)
            return applied_now
        finally:
            self.lock.release()

    def rollback_last(self, migrations: List[Migration], count: int) -> List[str]:
        by_id = {m.mig_id: m for m in migrations}
        targets = plan_rollback(self.state.applied, count)
        for mid in targets:
            by_id[mid].rollback_fn(self.state.data)
            self.state.applied.remove(mid)
            self.state.checksums.pop(mid, None)
        return targets

    def backfill(self, job_id: str, rows: List[int], batch_size: int, handler: Callable[[int], None]) -> int:
        return run_backfill(self.state, job_id, rows, batch_size, handler)
