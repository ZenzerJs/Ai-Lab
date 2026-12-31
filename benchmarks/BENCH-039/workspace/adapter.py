from typing import Callable


class ProviderAdapter:
    def __init__(self, name: str, fn: Callable[[], str]) -> None:
        self.name = name
        self.fn = fn

    def call(self) -> str:
        return self.fn()
