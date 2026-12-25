def bucket_for(flag_name: str, user_id: str) -> int:
    # Bug: uses process-salted Python hash() instead of deterministic SHA-256
    return hash((flag_name, user_id)) % 100
