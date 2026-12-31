from dataclasses import dataclass


@dataclass
class CachePolicy:
    l1_capacity: int = 16
    l2_capacity: int = 128
    default_ttl: float = 60.0
