from typing import Dict, List
from exceptions import CycleError


def detect_cycle(graph: Dict[str, List[str]]) -> None:
    color: Dict[str, int] = {}

    def dfs(node: str) -> None:
        state = color.get(node, 0)
        if state == 1:
            raise CycleError(f"Cycle detected involving {node}")
        if state == 2:
            return
        color[node] = 1
        for dep in graph.get(node, []):
            dfs(dep)
        color[node] = 2

    for n in graph:
        if color.get(n, 0) == 0:
            dfs(n)
