from typing import Optional


def parse_retry_after(value: Optional[str], now: float = 0.0) -> Optional[float]:
    if value is None or not str(value).strip():
        return None
    try:
        secs = float(str(value).strip())
    except ValueError:
        return None
    return max(0.0, secs)
