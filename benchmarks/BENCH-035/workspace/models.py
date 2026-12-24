from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple


@dataclass
class TaskSpec:
    task_id: str
    payload: Dict[str, object]
    priority: int = 0
    seq: int = 0
    deps: Tuple[str, ...] = ()
    max_retries: int = 3
    attempts: int = 0
    last_error: Optional[str] = None
