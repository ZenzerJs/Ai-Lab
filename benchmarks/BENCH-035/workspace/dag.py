from typing import Dict, List
from exceptions import CycleError


def detect_cycle(graph: Dict[str, List[str]]) -> None:
    # Bug: only checks direct 2-node cycles, misses 3+ node cycles
    for node, deps in graph.items():
        for d in deps:
            if d == node or node in graph.get(d, []):
                raise CycleError(f"Cycle detected involving {node}")
