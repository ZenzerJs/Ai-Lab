from dataclasses import dataclass


@dataclass
class GatewayConfig:
    window_limit: int = 3
    window_seconds: float = 10.0
    bucket_capacity: float = 4.0
    bucket_rate: float = 1.0
