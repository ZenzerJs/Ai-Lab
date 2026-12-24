from models import Migration


def validate_migration(m: Migration) -> None:
    if not m.mig_id:
        raise ValueError("mig_id required")
