from typing import Dict, List, Optional, Set
from clock import ManualClock
from dag import detect_cycle
from dlq import DeadLetterQueue
from lease import LeaseTable
from metrics import QueueMetrics
from models import TaskSpec
from priority import PriorityReadyQueue
from retry import RetryPolicy
from validator import validate_task


class TaskScheduler:
    def __init__(self, lease_ttl: float = 30.0, retry_policy: Optional[RetryPolicy] = None) -> None:
        self.tasks: Dict[str, TaskSpec] = {}
        self.completed: Set[str] = set()
        self.ready = PriorityReadyQueue()
        self.leases = LeaseTable(ttl=lease_ttl)
        self.retry_policy = retry_policy or RetryPolicy()
        self.dlq = DeadLetterQueue()
        self.metrics = QueueMetrics()
        self._seq = 0
        self._retry_at: Dict[str, float] = {}

    def submit(self, spec: TaskSpec) -> None:
        validate_task(spec)
        self._seq += 1
        spec.seq = self._seq
        self.tasks[spec.task_id] = spec
        graph = {tid: list(t.deps) for tid, t in self.tasks.items()}
        detect_cycle(graph)
        self.metrics.enqueued += 1
        if all(d in self.completed for d in spec.deps):
            self.ready.push(spec)

    def requeue_expired(self, now: float) -> List[str]:
        expired = self.leases.reap_expired(now)
        for tid in expired:
            task = self.tasks.get(tid)
            if task and tid not in self.completed:
                self.ready.push(task)
                self.metrics.requeued_expired += 1
        return expired

    def claim(self, worker_id: str, now: float) -> Optional[TaskSpec]:
        self.requeue_expired(now)
        for tid, ready_at in list(self._retry_at.items()):
            if now >= ready_at and tid not in self.completed:
                del self._retry_at[tid]
                self.ready.push(self.tasks[tid])
        task = self.ready.pop()
        if task is None:
            return None
        task.attempts += 1
        self.leases.grant(task.task_id, worker_id, now)
        return task

    def ack(self, task_id: str, worker_id: str) -> None:
        self.leases.release(task_id, worker_id)
        self.completed.add(task_id)
        self.metrics.completed += 1
        for tid, spec in self.tasks.items():
            if tid in self.completed or self.leases.is_leased(tid) or tid in self._retry_at:
                continue
            if all(d in self.completed for d in spec.deps) and not self.ready.contains(tid):
                self.ready.push(spec)

    def fail(self, task_id: str, worker_id: str, error: str, now: float) -> None:
        self.leases.release(task_id, worker_id)
        task = self.tasks[task_id]
        task.last_error = error
        if self.retry_policy.should_retry(task.attempts, task.max_retries):
            delay = self.retry_policy.compute_delay(task.attempts)
            self._retry_at[task_id] = now + delay
            self.metrics.retried += 1
        else:
            self.dlq.push(task, error, now)
            self.metrics.dead_lettered += 1
