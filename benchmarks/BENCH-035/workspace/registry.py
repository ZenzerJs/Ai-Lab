from typing import Dict, List
from models import TaskSpec


class TaskRegistry:
    def __init__(self) -> None:
        self._tasks: Dict[str, TaskSpec] = {}

    def register(self, spec: TaskSpec) -> None:
        self._tasks[spec.task_id] = spec

    def get(self, task_id: str) -> TaskSpec:
        return self._tasks[task_id]

    def all_tasks(self) -> List[TaskSpec]:
        return list(self._tasks.values())
