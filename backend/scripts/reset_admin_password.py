"""Set a new admin password from the server, for when it is lost or has leaked.

Run it in the app container, which prompts for the password:

    docker exec -it media-search python backend/scripts/reset_admin_password.py
"""

from __future__ import annotations

import asyncio
import getpass
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.app.config import settings  # noqa: E402
from backend.app.database import AsyncSessionLocal  # noqa: E402
from backend.app.security import hash_secret  # noqa: E402
from backend.app.services import auth_db  # noqa: E402
from backend.app.services.audit import audit_detail, audit_event  # noqa: E402


async def reset_admin_password(new_password: str) -> str:
    """Replace the admin's password, sign out every device, and return the username."""
    if len(new_password) < 8:
        raise ValueError("Password must be at least 8 characters long.")

    async with AsyncSessionLocal() as db:
        user = await auth_db.get_user_by_username(db, settings.ADMIN_USERNAME)
        if user is None:
            raise LookupError(f"No account named '{settings.ADMIN_USERNAME}'. Start the app once to create it.")
        user.password_hash = hash_secret(new_password)
        user.token_version = int(user.token_version or 1) + 1
        user.reset_token_hash = None
        user.reset_expires_at = None
        await db.commit()

    await audit_event("password_reset", username=user.username, user_id=user.id, detail=audit_detail(method="cli"))
    return user.username


def main() -> int:
    new_password = getpass.getpass("New admin password: ")
    if getpass.getpass("Repeat it: ") != new_password:
        print("The passwords don't match. Nothing was changed.", file=sys.stderr)
        return 1
    try:
        username = asyncio.run(reset_admin_password(new_password))
    except (ValueError, LookupError) as exc:
        print(f"{exc} Nothing was changed.", file=sys.stderr)
        return 1
    print(f"Password changed for '{username}'. All its sessions are signed out.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
