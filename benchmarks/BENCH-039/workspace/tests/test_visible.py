from token_bucket import TokenBucket


def test_bucket_initial_consume():
    b = TokenBucket(capacity=2.0, refill_rate=1.0, now=0.0)
    assert b.consume(1.0, 0.0) is True
