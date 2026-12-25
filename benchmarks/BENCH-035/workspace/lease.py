from dataclasses import dataclass
from typing import Dict, List


@dataclass
class Lease:
    task_id: str
    worker_id: str
    expires_at: float


class LeaseTable:
    def __init__(self, ttl: float = 30.0) -> None:
        self.ttl = float(ttl)
        self._leases: Dict[str, Lease] = {}

    def grant(self, task_id: str, worker_id: str, now: float) -> Lease:
        lease = Lease(task_id=task_id, worker_id=worker_id, expires_at=now + self.ttl)
        self._leases[task_id] = lease
        return lease

    def release(self, task_id: str, worker_id: str) -> None:
        lease = self._leases.get(task_id)
        if lease and lease.worker_id == worker_id:
            del self._leases[task_id]

    def is_leased(self, task_id: str) -> bool:
        return task_id in self._leases

    def reap_expired(self, now: float) -> List[str]:
        # Bug: strict > misses exact expires_at boundary and forgets to delete expired leases
        return [tid for tid, lease in self._leases.items() if now > lease.expires_at]
