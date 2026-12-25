from dataclasses import dataclass
from typing import Any, Dict, List


@dataclass
class QueryPlan:
    source: str
    steps: List[Dict[str, Any]]
