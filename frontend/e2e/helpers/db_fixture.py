"""Isolated PostgreSQL E2E test fixture helper invoked by Playwright over stdin/stdout."""

import asyncio
import json
import os
import sys
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from argon2 import PasswordHasher, Type
from sqlalchemy import create_engine, text

REPO_ROOT = Path(__file__).resolve().parents[3]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

DEFAULT_DB_URL = "postgresql+psycopg://tuneflow:tuneflow_dev@localhost:5433/tuneflow_test"


def _get_sync_db_url() -> str:
    raw = os.environ.get("E2E_DATABASE_URL") or os.environ.get("DATABASE_URL") or DEFAULT_DB_URL
    if raw.startswith("postgresql://"):
        raw = raw.replace("postgresql://", "postgresql+psycopg://", 1)
    return raw


def _hash_password(password: str) -> str:
    hasher = PasswordHasher(
        time_cost=3,
        memory_cost=65536,
        parallelism=4,
        hash_len=32,
        salt_len=16,
        type=Type.ID,
    )
    return hasher.hash(password)


def _seed_user(payload: dict[str, Any]) -> dict[str, Any]:
    email = str(payload["email"]).strip().lower()
    password = str(payload["password"])
    display_name = str(payload["display_name"]).strip()
    role = str(payload.get("role", "listener"))
    if role not in {"listener", "admin"}:
        raise ValueError(f"Unsupported role: {role}")
    is_active = bool(payload.get("is_active", True))
    password_hash = _hash_password(password)
    now = datetime.now(UTC)

    engine = create_engine(_get_sync_db_url())
    try:
        with engine.begin() as conn:
            existing = conn.execute(
                text("SELECT id FROM users WHERE email = :email"),
                {"email": email},
            ).scalar_one_or_none()

            if existing is None:
                user_id = str(uuid.uuid4())
                conn.execute(
                    text(
                        """
                        INSERT INTO users (
                            id, email, password_hash, display_name, role,
                            is_active, created_at, updated_at
                        ) VALUES (
                            :id, :email, :password_hash, :display_name, :role,
                            :is_active, :created_at, :updated_at
                        )
                        """
                    ),
                    {
                        "id": user_id,
                        "email": email,
                        "password_hash": password_hash,
                        "display_name": display_name,
                        "role": role,
                        "is_active": is_active,
                        "created_at": now,
                        "updated_at": now,
                    },
                )
            else:
                user_id = str(existing)
                conn.execute(
                    text(
                        """
                        UPDATE users
                        SET password_hash = :password_hash,
                            display_name = :display_name,
                            role = :role,
                            is_active = :is_active,
                            updated_at = :updated_at
                        WHERE id = :id
                        """
                    ),
                    {
                        "id": user_id,
                        "password_hash": password_hash,
                        "display_name": display_name,
                        "role": role,
                        "is_active": is_active,
                        "updated_at": now,
                    },
                )
    finally:
        engine.dispose()

    return {"id": user_id, "email": email, "role": role, "is_active": is_active}


def _revoke_sessions(payload: dict[str, Any]) -> dict[str, Any]:
    email = str(payload["email"]).strip().lower()
    now = datetime.now(UTC)
    engine = create_engine(_get_sync_db_url())
    try:
        with engine.begin() as conn:
            result = conn.execute(
                text(
                    """
                    UPDATE sessions
                    SET revoked_at = :now
                    WHERE revoked_at IS NULL
                      AND user_id = (SELECT id FROM users WHERE email = :email)
                    """
                ),
                {"now": now, "email": email},
            )
            return {"revoked_count": int(result.rowcount or 0)}
    finally:
        engine.dispose()


def _get_user_record(payload: dict[str, Any]) -> dict[str, Any]:
    email = str(payload["email"]).strip().lower()
    engine = create_engine(_get_sync_db_url())
    try:
        with engine.begin() as conn:
            user_row = conn.execute(
                text(
                    """
                    SELECT id, email, password_hash, display_name, role, is_active
                    FROM users
                    WHERE email = :email
                    """
                ),
                {"email": email},
            ).mappings().first()
            if user_row is None:
                return {"found": False}

            session_rows = conn.execute(
                text(
                    """
                    SELECT id, token_hash, revoked_at, expires_at
                    FROM sessions
                    WHERE user_id = :user_id
                    ORDER BY created_at DESC
                    """
                ),
                {"user_id": user_row["id"]},
            ).mappings().all()

            return {
                "found": True,
                "id": str(user_row["id"]),
                "email": user_row["email"],
                "display_name": user_row["display_name"],
                "role": user_row["role"],
                "is_active": bool(user_row["is_active"]),
                "is_argon2id": str(user_row["password_hash"]).startswith("$argon2id$"),
                "active_session_count": sum(
                    1 for row in session_rows if row["revoked_at"] is None
                ),
                "total_session_count": len(session_rows),
                "token_hash_lengths": [len(str(row["token_hash"])) for row in session_rows],
            }
    finally:
        engine.dispose()


def _verify_rbac_dependency(payload: dict[str, Any]) -> dict[str, Any]:
    """Verify server-side require_admin dependency against real User models loaded from DB."""
    from app.core.errors import AppError
    from app.models.user import User
    from app.modules.auth.dependencies import require_admin

    listener_email = str(payload["listener_email"]).strip().lower()
    admin_email = str(payload["admin_email"]).strip().lower()

    engine = create_engine(_get_sync_db_url())
    try:
        with engine.begin() as conn:
            rows = conn.execute(
                text(
                    """
                    SELECT id, email, password_hash, display_name, role, is_active
                    FROM users
                    WHERE email IN (:listener_email, :admin_email)
                    """
                ),
                {"listener_email": listener_email, "admin_email": admin_email},
            ).mappings().all()
    finally:
        engine.dispose()

    by_email = {row["email"]: row for row in rows}
    listener_row = by_email[listener_email]
    admin_row = by_email[admin_email]

    async def _check() -> dict[str, Any]:
        listener_user = User(
            id=listener_row["id"],
            email=listener_row["email"],
            password_hash=listener_row["password_hash"],
            display_name=listener_row["display_name"],
            role=listener_row["role"],
            is_active=listener_row["is_active"],
        )
        admin_user = User(
            id=admin_row["id"],
            email=admin_row["email"],
            password_hash=admin_row["password_hash"],
            display_name=admin_row["display_name"],
            role=admin_row["role"],
            is_active=admin_row["is_active"],
        )

        listener_status = 200
        try:
            await require_admin(listener_user)
        except AppError as exc:
            listener_status = exc.status_code

        resolved_admin = await require_admin(admin_user)
        return {
            "listener_status": listener_status,
            "admin_role": resolved_admin.role,
        }

    return asyncio.run(_check())


def main() -> int:
    payload = json.loads(sys.stdin.read())
    action = payload.get("action")
    if action == "seed-user":
        result = _seed_user(payload)
    elif action == "revoke-sessions":
        result = _revoke_sessions(payload)
    elif action == "get-user-record":
        result = _get_user_record(payload)
    elif action == "verify-rbac-dependency":
        result = _verify_rbac_dependency(payload)
    else:
        raise ValueError(f"Unknown E2E fixture action: {action}")

    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
