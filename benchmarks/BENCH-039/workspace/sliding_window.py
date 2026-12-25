from collections import deque


class SlidingWindowLimiter:
    def __init__(self, limit: int, window_seconds: float) -> None:
        self.limit = limit
        self.window = float(window_seconds)
        self._ts: deque[float] = deque()

    def allow(self, now: float) -> bool:
        # Bug: strict < keeps entries right at the expired boundary
        while self._ts and now - self._ts[0] > self.window:
            self._ts.popleft()
        if len(self._ts) >= self.limit:
            return False
        self._ts.append(now)
        return True
