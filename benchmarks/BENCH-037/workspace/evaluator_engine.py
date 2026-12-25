from typing import Dict
from bucketing import bucket_for
from prereqs import check_prereqs
from models import FlagRule


class FlagEvaluator:
    def __init__(self, rules: Dict[str, FlagRule]) -> None:
        self.rules = rules

    def is_enabled(self, flag_name: str, user_id: str) -> bool:
        rule = self.rules.get(flag_name)
        if rule is None or not rule.enabled:
            return False
        if not check_prereqs(flag_name, self.rules, user_id, self.is_enabled):
            return False
        return bucket_for(flag_name, user_id) < rule.rollout_pct
