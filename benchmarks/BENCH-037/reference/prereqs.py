from typing import Callable, Dict, Set
from errors import FlagCycleError
from models import FlagRule


def check_prereqs(flag_name: str, rules: Dict[str, FlagRule], user_id: str, eval_fn: Callable) -> bool:
    visiting: Set[str] = set()
    visited: Set[str] = set()

    def dfs(name: str) -> None:
        if name in visiting:
            raise FlagCycleError(f"Prerequisite cycle at {name}")
        if name in visited or name not in rules:
            return
        visiting.add(name)
        for p in rules[name].prereqs:
            dfs(p)
        visiting.remove(name)
        visited.add(name)

    dfs(flag_name)
    rule = rules[flag_name]
    for p in rule.prereqs:
        if not eval_fn(p, user_id):
            return False
    return True
