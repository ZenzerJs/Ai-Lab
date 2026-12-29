class TokenBucket:
    def __init__(self, capacity: float, refill_rate: float, now: float = 0.0) -> None:
        self.capacity = float(capacity)
        self.rate = float(refill_rate)
        self.tokens = float(capacity)
        self.last = float(now)

    def consume(self, amount: float, now: float) -> bool:
        elapsed = max(0.0, now - self.last)
        self.last = float(now)
        # Bug: forgets to cap tokens at capacity
        self.tokens += elapsed * self.rate
        if self.tokens < amount:
            return False
        self.tokens -= amount
        return True
