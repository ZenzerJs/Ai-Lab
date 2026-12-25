from dataclasses import dataclass
from typing import List
from models import TaskSpec


@dataclass
class DeadLetterEntry:
    task_id: str
    error: str
    attempts: int
    failed_at: float
    deps: tuple


class DeadLetterQueue:
    def __init__(self) -> None:
        self.entries: List[DeadLetterEntry] = []

    def push(self, task: TaskSpec, error: str, failed_at: float) -> None:
        self.entries.append(
            DeadLetterEntry(
                task_id=task.task_id,
                error=error,
                attempts=task.attempts,
                failed_at=failed_at,
                deps=tuple(task.deps),
            )
        )
