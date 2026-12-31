from typing import Dict, Iterable, Set


class TagInvalidator:
    def __init__(self) -> None:
        self._tag_to_keys: Dict[str, Set[str]] = {}
        self._key_to_tags: Dict[str, Set[str]] = {}

    def index(self, key: str, tags: Iterable[str]) -> None:
        self.remove_key(key)
        tag_set = set(tags)
        self._key_to_tags[key] = tag_set
        for t in tag_set:
            self._tag_to_keys.setdefault(t, set()).add(key)

    def remove_key(self, key: str) -> None:
        for t in self._key_to_tags.pop(key, ()):
            s = self._tag_to_keys.get(t)
            if s:
                s.discard(key)
                if not s:
                    del self._tag_to_keys[t]

    def invalidate(self, tag: str, l1, l2, metrics) -> int:
        keys = list(self._tag_to_keys.pop(tag, ()))
        for k in keys:
            # Bug: deletes from L1 only, leaving stale L2 entries
            l1.delete(k)
            metrics.invalidations += 1
        return len(keys)

    def has_key(self, key: str) -> bool:
        return key in self._key_to_tags
