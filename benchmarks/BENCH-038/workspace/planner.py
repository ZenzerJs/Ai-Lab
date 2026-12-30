from typing import List
from models import Migration


def order_migrations(migrations: List[Migration]) -> List[Migration]:
    # Bug: sorts alphabetically by mig_id instead of topological dependency order
    return sorted(migrations, key=lambda m: m.mig_id)
