class CircuitBreaker:
    def __init__(self, failure_threshold: int = 2, recovery_timeout: float = 10.0) -> None:
        self.failure_threshold = failure_threshold
        self.recovery_timeout = recovery_timeout
        self.failures = 0
        self.state = "closed"
        self.opened_at = 0.0

    def allow(self, now: float) -> bool:
        if self.state == "closed":
            return True
        # Bug: never transitions open -> half_open after recovery_timeout
        return False

    def record_failure(self, now: float) -> None:
        self.failures += 1
        if self.failures >= self.failure_threshold:
            self.state = "open"
            self.opened_at = now

    def record_success(self) -> None:
        self.failures = 0
        self.state = "closed"
