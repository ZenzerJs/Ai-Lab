# BENCH-022: Multi-Window Rate Limiter and Quota Rule Chain

Repair only models.py, clock.py, windows.py, bucket.py, limiter.py, and
chain.py. Python stdlib only; no network, sleeps, or paid services.

## API and invariants

- models.Decision enum: allow / deny. Invalid Quota, Rule or TokenBucket
  configuration raises models.ConfigError. Window lengths and required
  refill rates must be positive finite ints or floats, excluding bool.
- models.Quota(name, limit, window_seconds, kind, refill_per_second):
  limit is a positive int excluding bool. The kind is "fixed" (default),
  "sliding" or "bucket". Only bucket quotas require refill_per_second.
- models.Rule(pattern, action): require a nonempty string pattern.
  "*" matches everything and "p:*" matches a prefix. Other patterns
  match exactly. Coerce string actions to Decision.
- clock.ManualClock: callable clock driven by .advance(seconds). Zero
  leaves the time unchanged. Negative steps raise ValueError.
- windows.FixedWindow: counts per [start, start+window) bucket; an event
  exactly at a boundary belongs to the next window; count() only sees
  the current window (old buckets never inflate it).
- windows.SlidingLog: counts events strictly inside (now-window, now];
  an event exactly at the cutoff is excluded.
- bucket.TokenBucket(capacity, refill_per_second, clock): lazy refill
  computed from the injected clock, capped at capacity. Capacity is a
  positive int (excluding bool). The tokens property shows the current
  balance after applying any refill.
  try_consume(n) raises ConfigError for n < 1. A valid request returns
  True and consumes n tokens if available, otherwise False. Failed or
  invalid requests never consume tokens.
- limiter.RateLimiter(quotas, clock): require a nonempty iterable of
  quotas. Raise ValueError at construction if empty. Enforce each quota
  per subject. allow() is atomic. A denial consumes nothing on any
  quota. remaining(name, subject) reports headroom and raises KeyError
  for an unknown name.
- chain.RuleChain(rules, default): import Rule from models. DENY outranks
  ALLOW regardless of rule order. With no matches use the configured
  default (ALLOW if omitted). Accept a Decision or its string value and
  raise ValueError for an invalid default. explain() returns the decision
  and a list of matching patterns in declaration order as a pair.

Visible tests are smoke coverage, not the complete specification.
