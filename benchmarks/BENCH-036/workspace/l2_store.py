from typing import Optional
from lru import LRUMap
from models import CacheEntry


class L2Cache:
    def __init__(self, capacity: int) -> None:
        self.store = LRUMap(capacity)

    def get(self, key: str) -> Optional[CacheEntry]:
        return self.store.get(key)

    def set(self, entry: CacheEntry) -> None:
        self.store.put(entry.key, entry)

    def delete(self, key: str) -> None:
        self.store.delete(key)

    def clear_prefix(self, prefix: str) -> list:
        removed = []
        for k in list(self.store.keys()):
            if k.startswith(prefix):
                self.store.delete(k)
                removed.append(k)
        return removed
