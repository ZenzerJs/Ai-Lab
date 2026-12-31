# BENCH-024: Priority DAG Scheduler with Bounded Resources

Repair only models.py, graph.py, resources.py, ready.py, and
scheduler.py. Python stdlib only; no network, sleeps, or paid services.

## API and invariants

- models.Task(task_id, deps, priority, resources): validated — nonempty
  str id, int priority (not bool), tuple deps with no duplicates and no
  self-reference, resources as (name, positive int) pairs. States:
  pending/ready/done/failed/skipped. Errors: CycleError, DependencyError,
  ResourceCapacityError, DeadlockError. Invalid Task fields raise ValueError
  (including its subclasses). Reject empty pools and non-positive, boolean
  or non-integer capacities with ResourceCapacityError.
- graph.DependencyGraph: add() rejects duplicates; validate() rejects
  unknown deps and cycles (CycleError names the cycle nodes);
  topo_order() uses Kahn's algorithm over sorted IDs. Both validate()
  and topo_order() raise DependencyError for an unknown dependency
  and CycleError for a real cycle. add() raises DependencyError on
  duplicate IDs.
- resources.ResourcePool(capacities): positive-int capacities;
  check() reports whether a demand can ever fit; try_acquire() is
  all-or-nothing (partial demands acquire NOTHING); release() pairs and
  over-release raises ResourceCapacityError.
- ready.ReadyQueue: pops by (priority desc, task_id asc).
- scheduler.Scheduler(graph, pool) validates the graph at construction.
  Its run(handler) method makes a task READY only with every
  dep DONE. Freeze the set of ready tasks at the start of each round.
  Run that entire batch by descending priority, breaking ties by ascending
  task ID. A task unlocked during a round waits for the next round even
  if it outranks a task still in the current batch. Append attempted IDs
  to scheduler.order. Save handler exceptions in scheduler.results by ID.
  Handler exceptions mark the task
  FAILED and every transitive dependent SKIPPED; resources always
  released; a demand exceeding capacity or an unschedulable remainder
  raises DeadlockError; run() returns {task_id: TaskState}.

Visible tests are smoke coverage, not the complete specification.
