from dataclasses import dataclass


@dataclass
class ProviderSpec:
    name: str
    priority: int
    healthy: bool = True
