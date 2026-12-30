from typing import Dict, List, Set
from errors import MigrationError
from models import Migration


def order_migrations(migrations: List[Migration]) -> List[Migration]:
    by_id: Dict[str, Migration] = {m.mig_id: m for m in migrations}
    visiting: Set[str] = set()
    visited: Set[str] = set()
    out: List[Migration] = []

    def dfs(mid: str) -> None:
        if mid in visiting:
            raise MigrationError(f"Migration cycle at {mid}")
        if mid in visited:
            return
        visiting.add(mid)
        m = by_id[mid]
        for dep in m.depends_on:
            if dep not in by_id:
                raise MigrationError(f"Unknown dependency {dep} for {mid}")
            dfs(dep)
        visiting.remove(mid)
        visited.add(mid)
        out.append(m)

    for m in sorted(migrations, key=lambda x: x.mig_id):
        if m.mig_id not in visited:
            dfs(m.mig_id)
    return out
