from dataclasses import dataclass


@dataclass
class CacheMetrics:
    l1_hits: int = 0
    l2_hits: int = 0
    misses: int = 0
    invalidations: int = 0
