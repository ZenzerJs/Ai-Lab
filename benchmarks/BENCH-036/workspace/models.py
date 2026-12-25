from dataclasses import dataclass, field
from typing import Any, Optional, Tuple


@dataclass
class CacheEntry:
    key: str
    value: Any
    expires_at: Optional[float]
    tags: Tuple[str, ...] = field(default_factory=tuple)
