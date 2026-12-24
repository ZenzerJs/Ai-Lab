class RetryPolicy:
    def __init__(self, base_delay: float = 1.0, max_delay: float = 10.0) -> None:
        self.base_delay = float(base_delay)
        self.max_delay = float(max_delay)

    def should_retry(self, attempts: int, max_retries: int) -> bool:
        return attempts <= max_retries

    def compute_delay(self, attempts: int) -> float:
        raw = self.base_delay * (2 ** max(0, attempts - 1))
        return min(self.max_delay, raw)
