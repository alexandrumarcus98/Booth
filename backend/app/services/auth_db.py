"""Database access layer for user accounts, passkeys, audit logs, and encrypted settings."""

from __future__ import annotations

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.models import AuditLog, EncryptedSetting, User, UserPasskey
from backend.app.security import encrypt_text


async def record_audit_event(
    db: AsyncSession,
    *,
    event: str,
    user: User | None = None,
    username: str | None = None,
    detail: str = "",
    ip_address: str | None = None,
    is_adult: bool = False,
) -> None:
    """Append an audit row inside the caller's transaction (commit is the caller's job)."""
    db.add(
        AuditLog(
            user_id=user.id if user is not None else None,
            username=username if username is not None else (user.username if user is not None else None),
            event=event,
            detail=detail,
            ip_address=ip_address,
            is_adult=is_adult,
        )
    )


async def get_user_by_id(db: AsyncSession, user_id: int) -> User | None:
    return (await db.execute(select(User).where(User.id == user_id))).scalars().first()


async def get_user_by_username(db: AsyncSession, username: str) -> User | None:
    return (await db.execute(select(User).where(User.username == username))).scalars().first()


async def get_user_by_username_or_email(db: AsyncSession, identifier: str) -> User | None:
    lowered = identifier.lower()
    stmt = select(User).where(or_(User.username == identifier, User.email == lowered))
    return (await db.execute(stmt)).scalars().first()


async def get_user_by_email(db: AsyncSession, email: str) -> User | None:
    stmt = select(User).where(User.email == email.lower())
    return (await db.execute(stmt)).scalars().first()


async def get_user_by_username_ci_or_email(db: AsyncSession, username_lower: str, email_lower: str) -> User | None:
    stmt = select(User).where(or_(func.lower(User.username) == username_lower, User.email == email_lower))
    return (await db.execute(stmt)).scalars().first()


async def count_users(db: AsyncSession) -> int:
    return int((await db.execute(select(func.count(User.id)))).scalar() or 0)


async def get_user_by_verification_token_hash(db: AsyncSession, token_hash: str) -> User | None:
    stmt = select(User).where(User.verification_token_hash == token_hash)
    return (await db.execute(stmt)).scalars().first()


async def get_user_by_reset_token_hash(db: AsyncSession, token_hash: str) -> User | None:
    stmt = select(User).where(User.reset_token_hash == token_hash)
    return (await db.execute(stmt)).scalars().first()


async def username_or_email_exists(db: AsyncSession, username: str, email: str) -> bool:
    stmt = select(User).where((User.username == username) | (User.email == email))
    return (await db.execute(stmt)).scalars().first() is not None


async def commit_and_refresh_user(db: AsyncSession, user: User) -> User:
    db.add(user)
    await db.commit()
    await db.refresh(user)
    return user


async def list_users_with_passkey_counts(db: AsyncSession) -> tuple[list[User], dict[int, int]]:
    users = list((await db.execute(select(User).order_by(User.id.asc()))).scalars().all())
    pk_rows = (
        await db.execute(select(UserPasskey.user_id, func.count(UserPasskey.id)).group_by(UserPasskey.user_id))
    ).all()
    pk_counts = {int(uid): int(cnt) for uid, cnt in pk_rows}
    return users, pk_counts


async def count_other_active_admins(db: AsyncSession, exclude_user_id: int) -> int:
    stmt = select(func.count(User.id)).where(
        User.id != exclude_user_id,
        User.role == "admin",
        User.is_active.is_(True),
    )
    return int((await db.execute(stmt)).scalar_one() or 0)


async def list_user_passkeys(db: AsyncSession, user_id: int) -> list[UserPasskey]:
    stmt = select(UserPasskey).where(UserPasskey.user_id == user_id).order_by(UserPasskey.created_at.desc())
    return list((await db.execute(stmt)).scalars().all())


async def count_user_passkeys(db: AsyncSession, user_id: int) -> int:
    stmt = select(func.count(UserPasskey.id)).where(UserPasskey.user_id == user_id)
    return int((await db.execute(stmt)).scalar_one() or 0)


async def get_passkey_by_credential_id(
    db: AsyncSession,
    credential_id: str,
    *,
    user_id: int | None = None,
) -> UserPasskey | None:
    stmt = select(UserPasskey).where(UserPasskey.credential_id == credential_id)
    if user_id is not None:
        stmt = stmt.where(UserPasskey.user_id == user_id)
    return (await db.execute(stmt)).scalars().first()


async def get_passkey_by_id_for_user(db: AsyncSession, passkey_id: int, user_id: int) -> UserPasskey | None:
    stmt = select(UserPasskey).where(UserPasskey.id == passkey_id, UserPasskey.user_id == user_id)
    return (await db.execute(stmt)).scalars().first()


async def commit_and_refresh_passkey(db: AsyncSession, passkey: UserPasskey) -> UserPasskey:
    db.add(passkey)
    await db.commit()
    await db.refresh(passkey)
    return passkey


async def delete_passkey_row(db: AsyncSession, passkey: UserPasskey) -> None:
    await db.delete(passkey)
    await db.commit()


async def list_encrypted_setting_keys(db: AsyncSession) -> dict[str, bool]:
    rows = (await db.execute(select(EncryptedSetting.key))).scalars().all()
    return {str(key): True for key in rows}


async def save_encrypted_setting(db: AsyncSession, key: str, raw_value: str) -> None:
    enc = encrypt_text(raw_value)
    existing = await db.get(EncryptedSetting, key)
    if existing:
        existing.encrypted_value = enc
    else:
        db.add(EncryptedSetting(key=key, encrypted_value=enc))


async def delete_encrypted_setting(db: AsyncSession, key: str) -> None:
    existing = await db.get(EncryptedSetting, key)
    if existing:
        await db.delete(existing)
