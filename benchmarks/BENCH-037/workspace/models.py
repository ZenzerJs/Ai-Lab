from dataclasses import dataclass, field
from typing import Dict, List, Tuple


@dataclass
class FlagRule:
    name: str
    rollout_pct: int
    prereqs: Tuple[str, ...] = ()
    enabled: bool = True
