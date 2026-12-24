from typing import Optional


def is_expired(expires_at: Optional[float], now: float) -> bool:
    if expires_at is None:
        return False
    # Bug: strict > misses exact boundary now == expires_at
    return now > expires_at
