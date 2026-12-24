from typing import Callable, Dict
from models import FlagRule


def check_prereqs(flag_name: str, rules: Dict[str, FlagRule], user_id: str, eval_fn: Callable) -> bool:
    # Bug: no cycle detection -> infinite recursion on cyclic prereqs
    rule = rules[flag_name]
    for p in rule.prereqs:
        if not eval_fn(p, user_id):
            return False
    return True
