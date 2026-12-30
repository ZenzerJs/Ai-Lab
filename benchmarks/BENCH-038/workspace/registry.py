from typing import Dict
from models import Migration


class MigrationRegistry:
    def __init__(self) -> None:
        self._items: Dict[str, Migration] = {}

    def add(self, m: Migration) -> None:
        self._items[m.mig_id] = m

    def all(self):
        return list(self._items.values())
