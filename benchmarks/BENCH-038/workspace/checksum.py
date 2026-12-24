import hashlib
from typing import Dict, List
from models import Migration


def compute_checksum(sql: str) -> str:
    return hashlib.sha256(sql.encode("utf-8")).hexdigest()


def verify_checksums(migrations: List[Migration], recorded: Dict[str, str]) -> None:
    # Bug: never compares computed checksum against recorded checksum
    return None
