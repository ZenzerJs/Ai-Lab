from typing import List


def plan_rollback(applied: List[str], count: int) -> List[str]:
    if count <= 0:
        return []
    return list(reversed(applied[-count:]))
