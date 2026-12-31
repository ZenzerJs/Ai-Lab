import sys

def fail(name, err):
    print("REASON: gateway_policy_violation")
    print(f"{name}: {err}")
    sys.exit(1)

try:
    from breaker import CircuitBreaker
    from fallback import select_fallback
    from models import ProviderSpec
    from retry_after import parse_retry_after
    from sliding_window import SlidingWindowLimiter
    from token_bucket import TokenBucket

    # 1. Sliding window exact expiry boundary
    sw = SlidingWindowLimiter(limit=2, window_seconds=10.0)
    assert sw.allow(0.0) is True
    assert sw.allow(5.0) is True
    assert sw.allow(9.9) is False
    assert sw.allow(10.0) is True

    # 2. Token bucket burst cap
    tb = TokenBucket(capacity=3.0, refill_rate=2.0, now=0.0)
    assert tb.consume(1.0, 100.0) is True
    assert tb.tokens == 2.0

    # 3. Circuit breaker half-open recovery
    cb = CircuitBreaker(failure_threshold=2, recovery_timeout=10.0)
    cb.record_failure(0.0)
    cb.record_failure(1.0)
    assert cb.allow(5.0) is False
    assert cb.allow(11.0) is True
    assert cb.state == "half_open"
    cb.record_success()
    assert cb.state == "closed"

    # 4. Retry-After fractional & invalid handling
    assert parse_retry_after("1.5") == 1.5
    assert parse_retry_after("-3") == 0.0
    assert parse_retry_after("bad-header") is None

    # 5. Fallback selects lowest priority number (primary) first
    p1 = ProviderSpec("primary", priority=1, healthy=True)
    p2 = ProviderSpec("backup", priority=2, healthy=True)
    b1, b2 = CircuitBreaker(), CircuitBreaker()
    assert select_fallback([p2, p1], {"primary": b1, "backup": b2}, 0.0).name == "primary"
    b1.record_failure(0.0)
    b1.record_failure(0.0)
    assert select_fallback([p2, p1], {"primary": b1, "backup": b2}, 1.0).name == "backup"
except Exception as exc:
    fail("check", exc)
print("OK")
