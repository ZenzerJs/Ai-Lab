from models import TaskSpec
from scheduler import TaskScheduler


def test_basic_fifo_submit_claim_ack():
    s = TaskScheduler(lease_ttl=10.0)
    s.submit(TaskSpec("a", {"v": 1}, priority=1))
    s.submit(TaskSpec("b", {"v": 2}, priority=5))
    t = s.claim("w1", 0.0)
    assert t is not None and t.task_id == "b"
    s.ack("b", "w1")
    t2 = s.claim("w1", 1.0)
    assert t2 is not None and t2.task_id == "a"
