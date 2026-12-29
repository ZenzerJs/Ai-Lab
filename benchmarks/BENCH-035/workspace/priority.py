from typing import List, Optional
from models import TaskSpec


class PriorityReadyQueue:
    def __init__(self) -> None:
        self._items: List[TaskSpec] = []

    def push(self, spec: TaskSpec) -> None:
        if not self.contains(spec.task_id):
            self._items.append(spec)

    def contains(self, task_id: str) -> bool:
        return any(item.task_id == task_id for item in self._items)

    def pop(self) -> Optional[TaskSpec]:
        if not self._items:
            return None
        # Bug: breaks ties by reverse seq (LIFO instead of FIFO)
        self._items.sort(key=lambda t: (t.priority, t.seq), reverse=True)
        return self._items.pop(0)
