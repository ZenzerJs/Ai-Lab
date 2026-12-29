import sys

def fail(name, err):
    print("REASON: queue_invariant_violation")
    print(f"{name}: {err}")
    sys.exit(1)

try:
    from dag import detect_cycle
    from exceptions import CycleError
    from lease import LeaseTable
    from models import TaskSpec
    from priority import PriorityReadyQueue
    from retry import RetryPolicy
    from scheduler import TaskScheduler

    # 1. 3-node cycle detection
    try:
        detect_cycle({"a": ["b"], "b": ["c"], "c": ["a"]})
        fail("cycle_3", "did not raise CycleError")
    except CycleError:
        pass
    detect_cycle({"a": ["b"], "b": ["c"], "c": []})

    # 2. Lease expiry boundary & deletion
    lt = LeaseTable(ttl=10.0)
    lt.grant("x", "w1", 5.0)
    assert lt.reap_expired(14.9) == []
    assert lt.reap_expired(15.0) == ["x"]
    assert lt.is_leased("x") is False

    # 3. Retry backoff cap
    rp = RetryPolicy(base_delay=2.0, max_delay=10.0)
    assert rp.compute_delay(1) == 2.0
    assert rp.compute_delay(2) == 4.0
    assert rp.compute_delay(6) == 10.0

    # 4. Priority FIFO tie-breaking
    pq = PriorityReadyQueue()
    pq.push(TaskSpec("first", {}, priority=5, seq=1))
    pq.push(TaskSpec("second", {}, priority=5, seq=2))
    pq.push(TaskSpec("urgent", {}, priority=10, seq=3))
    assert [pq.pop().task_id for _ in range(3)] == ["urgent", "first", "second"]

    # 5. DLQ metadata preservation end-to-end
    s = TaskScheduler(lease_ttl=5.0, retry_policy=RetryPolicy(base_delay=1.0, max_delay=3.0))
    s.submit(TaskSpec("job", {"k": 1}, deps=("root",), max_retries=0))
    s.tasks["root"] = TaskSpec("root", {})
    s.completed.add("root")
    s.ready.push(s.tasks["job"])
    t = s.claim("w1", 0.0)
    assert t is not None and t.task_id == "job"
    s.fail("job", "w1", "boom", 1.0)
    assert len(s.dlq.entries) == 1
    e = s.dlq.entries[0]
    assert e.attempts == 1 and e.deps == ("root",) and e.error == "boom"
except Exception as exc:
    fail("check", exc)
print("OK")
