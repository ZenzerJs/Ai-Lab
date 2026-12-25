from dataclasses import dataclass


@dataclass
class QueueMetrics:
    enqueued: int = 0
    completed: int = 0
    retried: int = 0
    dead_lettered: int = 0
    requeued_expired: int = 0
