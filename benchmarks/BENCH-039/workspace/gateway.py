from typing import List
from breaker import CircuitBreaker
from errors import CircuitOpenError, RateLimitExceeded
from fallback import select_fallback
from metrics import GatewayMetrics
from models import ProviderSpec
from sliding_window import SlidingWindowLimiter
from token_bucket import TokenBucket


class ProviderGateway:
    def __init__(self, specs: List[ProviderSpec], limiter: SlidingWindowLimiter, bucket: TokenBucket) -> None:
        self.specs = specs
        self.limiter = limiter
        self.bucket = bucket
        self.breakers = {s.name: CircuitBreaker() for s in specs}
        self.metrics = GatewayMetrics()

    def route(self, now: float) -> str:
        if not self.limiter.allow(now) or not self.bucket.consume(1.0, now):
            self.metrics.throttled += 1
            raise RateLimitExceeded("throttled")
        candidate = select_fallback(self.specs, self.breakers, now)
        if candidate is None:
            self.metrics.breaker_rejects += 1
            raise CircuitOpenError("no healthy provider")
        self.metrics.allowed += 1
        return candidate.name
