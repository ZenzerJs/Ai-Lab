from layers import ConfigCascade
from evaluator_engine import FlagEvaluator
from audit import AuditLog


class ConfigRuntime:
    def __init__(self, layers, rules) -> None:
        self.cascade = ConfigCascade(layers)
        self.flags = FlagEvaluator(rules)
        self.audit = AuditLog()
