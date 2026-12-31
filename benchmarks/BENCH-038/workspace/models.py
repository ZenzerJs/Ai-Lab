from dataclasses import dataclass
from typing import Callable, Tuple


@dataclass
class Migration:
    mig_id: str
    sql: str
    depends_on: Tuple[str, ...] = ()
    apply_fn: Callable[[dict], None] = lambda db: None
    rollback_fn: Callable[[dict], None] = lambda db: None
