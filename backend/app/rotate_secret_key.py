"""Rotate the secret-encryption key.

Decrypt every encrypted column with the old key and re-encrypt with the current key in one
transaction, auditing the count. Run inside the app container:

    python -m app.rotate_secret_key --old <previous-key>
    # or: SIA_OLD_SECRET_KEY=<previous-key> python -m app.rotate_secret_key
"""

from __future__ import annotations

import argparse
import asyncio
import os

from app.core.audit import append_audit
from app.core.secrets import current_key, derive_key, rotate_all
from app.db import SessionLocal


async def _run(old_material: str) -> int:
    old_key = derive_key(old_material)
    new_key = current_key()
    async with SessionLocal() as db:
        count = await rotate_all(db, old_key=old_key, new_key=new_key)
        await append_audit(
            db,
            actor="system",
            action="secrets.rotate",
            entity_type="secrets",
            entity_id=None,
            details={"count": count},
        )
        await db.commit()
    return count


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--old", default=None, help="The previous SIA_SECRET_KEY (or key file value)"
    )
    args = parser.parse_args()
    old = args.old or os.environ.get("SIA_OLD_SECRET_KEY", "").strip()
    if not old:
        parser.error("Provide --old KEY or set SIA_OLD_SECRET_KEY")
    count = asyncio.run(_run(old))
    print(f"Rotated {count} secret value(s) to the new key")


if __name__ == "__main__":
    main()
