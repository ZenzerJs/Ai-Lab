from manager import CacheManager


def test_basic_set_get():
    c = CacheManager()
    c.set("app", "k1", {"ok": True}, now=0.0, ttl=10.0, tags=("users",))
    assert c.get("app", "k1", now=5.0) == {"ok": True}
