import sys

def fail(name, err):
    print("REASON: cache_consistency_violation")
    print(f"{name}: {err}")
    sys.exit(1)

try:
    from lru import LRUMap
    from manager import CacheManager
    from policy import CachePolicy
    from ttl import is_expired

    # 1. LRU touch-on-read
    m = LRUMap(2)
    m.put("a", 1)
    m.put("b", 2)
    assert m.get("a") == 1
    m.put("c", 3)
    assert m.get("b") is None and m.get("a") == 1 and m.get("c") == 3

    # 2. TTL exact boundary
    assert is_expired(10.0, 9.99) is False
    assert is_expired(10.0, 10.0) is True
    assert is_expired(None, 999.0) is False

    # 3. L1 + L2 tag invalidation
    cm = CacheManager(CachePolicy(l1_capacity=2, l2_capacity=10))
    cm.set("ns", "k1", "v1", now=0.0, ttl=100.0, tags=("t1", "t2"))
    assert cm.invalidate_tag("t1") == 1
    assert cm.get("ns", "k1", now=1.0) is None
    assert cm.tags.has_key("ns:k1") is False

    # 4. SingleFlight lock release on loader failure
    try:
        cm.get_or_load("ns", "err", now=0.0, loader=lambda: (_ for _ in ()).throw(ValueError("boom")))
        fail("singleflight", "expected ValueError")
    except ValueError:
        pass
    assert cm.get_or_load("ns", "err", now=0.0, loader=lambda: "ok") == "ok"

    # 5. Namespace clear cleans tag index
    cm.set("alpha", "x", 1, now=0.0, tags=("shared",))
    cm.set("beta", "y", 2, now=0.0, tags=("shared",))
    assert cm.namespaces.clear("alpha") == 1
    assert cm.tags.has_key("alpha:x") is False
    assert cm.tags.has_key("beta:y") is True
except Exception as exc:
    fail("check", exc)
print("OK")
