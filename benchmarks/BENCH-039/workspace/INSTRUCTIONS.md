# BENCH-039: Multi-Stage Provider Rate-Limiter & Circuit-Breaker Gateway

Plan and repair this 16-file provider gateway:
1. `sliding_window.py`: Expire timestamps where `now - ts >= window`.
2. `token_bucket.py`: Cap refilled tokens at `capacity`.
3. `breaker.py`: Transition `open -> half_open` once `now - opened_at >= recovery_timeout`, and re-open on failure in `half_open`.
4. `retry_after.py`: Parse fractional seconds, clamp negatives to `0.0`, return `None` on invalid input.
5. `fallback.py`: Prefer lowest `priority` integer among healthy providers whose circuit breaker allows traffic.
