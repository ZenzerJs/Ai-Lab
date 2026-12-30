from typing import Any, Callable, Iterable, Optional
from invalidator import TagInvalidator
from keys import scoped_key
from l1_store import L1Cache
from l2_store import L2Cache
from metrics import CacheMetrics
from models import CacheEntry
from namespace import NamespaceController
from policy import CachePolicy
from singleflight import SingleFlight
from ttl import is_expired


class CacheManager:
    def __init__(self, policy: Optional[CachePolicy] = None) -> None:
        self.policy = policy or CachePolicy()
        self.l1 = L1Cache(self.policy.l1_capacity)
        self.l2 = L2Cache(self.policy.l2_capacity)
        self.tags = TagInvalidator()
        self.flight = SingleFlight()
        self.metrics = CacheMetrics()
        self.namespaces = NamespaceController(self.l1, self.l2, self.tags)

    def set(self, ns: str, key: str, value: Any, now: float, ttl: Optional[float] = None, tags: Iterable[str] = ()) -> None:
        fk = scoped_key(ns, key)
        eff_ttl = self.policy.default_ttl if ttl is None else ttl
        exp = None if eff_ttl is None else now + eff_ttl
        tag_tuple = tuple(sorted(set(tags)))
        entry = CacheEntry(fk, value, exp, tag_tuple)
        self.l1.set(entry)
        self.l2.set(entry)
        self.tags.index(fk, tag_tuple)

    def get(self, ns: str, key: str, now: float) -> Optional[Any]:
        fk = scoped_key(ns, key)
        e1 = self.l1.get(fk)
        if e1 is not None:
            if is_expired(e1.expires_at, now):
                self.l1.delete(fk)
            else:
                self.metrics.l1_hits += 1
                return e1.value
        e2 = self.l2.get(fk)
        if e2 is not None:
            if is_expired(e2.expires_at, now):
                self.l2.delete(fk)
                self.tags.remove_key(fk)
            else:
                self.metrics.l2_hits += 1
                self.l1.set(e2)
                return e2.value
        self.metrics.misses += 1
        return None

    def get_or_load(self, ns: str, key: str, now: float, loader: Callable[[], Any], ttl: Optional[float] = None, tags: Iterable[str] = ()) -> Any:
        val = self.get(ns, key, now)
        if val is not None:
            return val
        fk = scoped_key(ns, key)
        loaded = self.flight.run(fk, loader)
        self.set(ns, key, loaded, now, ttl=ttl, tags=tags)
        return loaded

    def invalidate_tag(self, tag: str) -> int:
        return self.tags.invalidate(tag, self.l1, self.l2, self.metrics)
