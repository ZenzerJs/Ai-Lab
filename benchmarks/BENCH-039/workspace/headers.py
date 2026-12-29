def normalize_headers(headers: dict) -> dict:
    return {str(k).lower(): str(v) for k, v in headers.items()}
