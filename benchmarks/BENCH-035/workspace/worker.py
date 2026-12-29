from typing import Callable, Dict
from models import TaskSpec
from scheduler import TaskScheduler


class WorkerPool:
    def __init__(self, scheduler: TaskScheduler) -> None:
        self.scheduler = scheduler

    def run_once(self, worker_id: str, handler: Callable[[TaskSpec], None], now: float) -> bool:
        task = self.scheduler.claim(worker_id, now)
        if task is None:
            return False
        try:
            handler(task)
        except Exception as exc:
            self.scheduler.fail(task.task_id, worker_id, str(exc), now)
        else:
            self.scheduler.ack(task.task_id, worker_id)
        return True
