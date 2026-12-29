from typing import List


def plan_rollback(applied: List[str], count: int) -> List[str]:
    # Bug: returns forward order instead of reverse LIFO order
    return list(applied[-count:]) if count > 0 else []
