from typing import Dict
from diff import diff_configs


class AuditLog:
    def __init__(self) -> None:
        self.events = []

    def record(self, before: Dict, after: Dict) -> Dict:
        d = diff_configs(before, after)
        self.events.append(d)
        return d
