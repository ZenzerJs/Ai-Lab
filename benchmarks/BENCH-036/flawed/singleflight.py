from typing import Any, Callable, Set


class SingleFlight:
    def __init__(self) -> None:
        self.in_flight: Set[str] = set()

    def run(self, key: str, fn: Callable[[], Any]) -> Any:
        if key in self.in_flight:
            raise RuntimeError(f"concurrent load stuck for {key}")
        self.in_flight.add(key)
        try:
            return fn()
        finally:
            self.in_flight.discard(key)
