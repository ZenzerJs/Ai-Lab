from dataclasses import dataclass


@dataclass
class RunnerConfig:
    batch_size: int = 2
    dry_run: bool = False
