from typing import Dict


class HealthMap:
    def __init__(self) -> None:
        self._state: Dict[str, bool] = {}

    def set(self, name: str, ok: bool) -> None:
        self._state[name] = bool(ok)

    def get(self, name: str) -> bool:
        return self._state.get(name, True)
