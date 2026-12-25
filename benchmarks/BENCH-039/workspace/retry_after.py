from typing import Optional


def parse_retry_after(value: Optional[str], now: float = 0.0) -> Optional[float]:
    if not value:
        return None
    # Bug: truncates fractional seconds and rejects invalid cleanly only as 0
    return float(int(float(value)))
