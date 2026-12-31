import pytest

from bucket import TokenBucket
from chain import RuleChain
from clock import ManualClock
from limiter import RateLimiter
from models import ConfigError, Decision, Quota, Rule


def test_invalid_rate_configuration():
    for rate in (None, True, float("inf")):
        with pytest.raises(ConfigError):
            Quota("burst", 2, 5, kind="bucket", refill_per_second=rate)
        with pytest.raises(ConfigError):
            TokenBucket(2, rate, ManualClock())
    with pytest.raises(ConfigError):
        Quota("q", 1, "60")


def test_invalid_count_and_insufficient_tokens_are_distinct():
    bucket = TokenBucket(2, 1.0, ManualClock())
    for count in (0, -1):
        with pytest.raises(ConfigError):
            bucket.try_consume(count)
    assert bucket.try_consume(3) is False
    assert bucket.try_consume(2) is True


def test_quota_iterable_must_be_nonempty():
    for quotas in ([], iter(())):
        with pytest.raises(ValueError):
            RateLimiter(quotas, ManualClock())
    limiter = RateLimiter(iter([Quota("q", 1, 10)]), ManualClock())
    assert limiter.allow("s") is Decision.ALLOW
    assert limiter.allow("s") is Decision.DENY


def test_limiter_smoke():
    lim = RateLimiter([Quota("q", 2, 60.0)], ManualClock())
    assert lim.allow("a") is Decision.ALLOW
    assert lim.allow("a") is Decision.ALLOW
    assert lim.allow("a") is Decision.DENY


def test_chain_smoke():
    chain = RuleChain([Rule("*", "allow"), Rule("api:*", "deny")])
    assert chain.decide("api:x") is Decision.DENY
