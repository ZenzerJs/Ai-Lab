def jittered_delay(base: float, attempt: int) -> float:
    return base * (2 ** max(0, attempt))
