from dataclasses import dataclass


@dataclass
class GatewayMetrics:
    allowed: int = 0
    throttled: int = 0
    fallback_hits: int = 0
    breaker_rejects: int = 0
