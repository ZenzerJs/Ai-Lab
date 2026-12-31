from graph import DependencyGraph
import pytest
from models import DependencyError, Task, TaskState
from resources import ResourcePool
from scheduler import Scheduler


def test_schedules_smoke():
    g = DependencyGraph()
    g.add(Task("a"))
    g.add(Task("b", deps=("a",)))
    sched = Scheduler(g, ResourcePool({"cpu": 2}))
    states = sched.run(lambda t: None)
    assert all(s is TaskState.DONE for s in states.values())


def test_priority_order_smoke():
    g = DependencyGraph()
    g.add(Task("low", priority=0))
    g.add(Task("high", priority=9))
    sched = Scheduler(g, ResourcePool({"cpu": 1}))
    sched.run(lambda t: None)
    assert sched.order == ["high", "low"]


def test_newly_ready_work_waits_for_next_round():
    graph = DependencyGraph()
    graph.add(Task("start", priority=3))
    graph.add(Task("wait", priority=1))
    graph.add(Task("urgent", deps=("start",), priority=10))
    scheduler = Scheduler(graph, ResourcePool({"cpu": 1}))
    scheduler.run(lambda task: None)
    assert scheduler.order == ["start", "wait", "urgent"]


def test_missing_dependency_is_not_a_cycle():
    graph = DependencyGraph()
    graph.add(Task("a", deps=("missing",)))
    for check in (graph.validate, graph.topo_order):
        with pytest.raises(DependencyError):
            check()
