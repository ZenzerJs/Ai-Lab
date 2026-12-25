from models import TaskSpec


def validate_task(spec: TaskSpec) -> None:
    if not spec.task_id or not spec.task_id.strip():
        raise ValueError("task_id required")
    if spec.max_retries < 0:
        raise ValueError("max_retries must be non-negative")
