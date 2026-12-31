import hashlib
from typing import Dict, List
from errors import ChecksumMismatchError
from models import Migration


def compute_checksum(sql: str) -> str:
    return hashlib.sha256(sql.encode("utf-8")).hexdigest()


def verify_checksums(migrations: List[Migration], recorded: Dict[str, str]) -> None:
    for m in migrations:
        if m.mig_id in recorded:
            actual = compute_checksum(m.sql)
            if actual != recorded[m.mig_id]:
                raise ChecksumMismatchError(f"Checksum drift for {m.mig_id}")
