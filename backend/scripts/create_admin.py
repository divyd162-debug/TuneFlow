"""Secure operator CLI for provisioning or promoting an initial admin account.

Usage:
    python -m scripts.create_admin --email admin@example.com --display-name "Site Admin"
    python -m scripts.create_admin --email existing@example.com --promote-existing
"""

import argparse
import asyncio
import getpass
import sys
from collections.abc import Callable

from pydantic import TypeAdapter, ValidationError
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import async_session_factory, engine
from app.core.security import (
    MAX_PASSWORD_LENGTH,
    MIN_PASSWORD_LENGTH,
    Argon2PasswordService,
)
from app.modules.auth.repository import AuthRepository
from app.modules.auth.schemas import NormalizedEmail

_EMAIL_ADAPTER = TypeAdapter(NormalizedEmail)


def validate_admin_password(password: str) -> str:
    """Validate password length and non-whitespace policy without trimming or normalizing."""
    if len(password) < MIN_PASSWORD_LENGTH or len(password) > MAX_PASSWORD_LENGTH:
        raise ValueError(
            f"Password must be between {MIN_PASSWORD_LENGTH} and {MAX_PASSWORD_LENGTH} characters"
        )
    if not password.strip():
        raise ValueError("Password must not consist solely of whitespace")
    return password


async def provision_admin(
    session: AsyncSession,
    *,
    raw_email: str,
    display_name: str,
    password: str | None,
    promote_existing: bool,
    password_service: Argon2PasswordService | None = None,
) -> tuple[str, str]:
    """Create a new admin user or promote an existing user; returns (action, user_id)."""
    try:
        normalized_email = _EMAIL_ADAPTER.validate_python(raw_email)
    except ValidationError as exc:
        raise ValueError(f"Invalid email address: {exc.errors()[0]['msg']}") from exc

    repo = AuthRepository(session)
    existing = await repo.get_user_by_email(normalized_email)

    if existing is not None:
        if not promote_existing:
            raise RuntimeError(
                f"User {existing.id} already exists for this email. "
                "Re-run with --promote-existing to grant admin role."
            )
        if existing.role == "admin":
            return ("already_admin", str(existing.id))
        from app.models.user import User

        await session.execute(
            update(User).where(User.id == existing.id).values(role="admin", is_active=True)
        )
        await session.commit()
        return ("promoted", str(existing.id))

    clean_display_name = display_name.strip()
    if not clean_display_name or len(clean_display_name) > 100:
        raise ValueError("Display name must be between 1 and 100 non-whitespace characters")

    if password is None:
        raise ValueError("Password is required when creating a new admin account")
    validated_password = validate_admin_password(password)

    settings = get_settings()
    pw_service = password_service or Argon2PasswordService(
        time_cost=settings.argon2_time_cost,
        memory_cost=settings.argon2_memory_cost,
        parallelism=settings.argon2_parallelism,
        max_concurrency=settings.argon2_max_concurrency,
        acquire_timeout_seconds=settings.argon2_acquire_timeout_seconds,
        execution_timeout_seconds=settings.argon2_execution_timeout_seconds,
    )
    password_hash = await pw_service.hash_password(validated_password)
    created = await repo.create_user(
        email=normalized_email,
        password_hash=password_hash,
        display_name=clean_display_name,
        role="admin",
    )
    await session.commit()
    return ("created", str(created.id))


async def _run_cli(
    args: argparse.Namespace,
    prompt_fn: Callable[[str], str] = getpass.getpass,
) -> int:
    password: str | None = None
    if not args.promote_existing:
        first = prompt_fn("Admin password: ")
        second = prompt_fn("Confirm admin password: ")
        if first != second:
            print("Error: Passwords do not match.", file=sys.stderr)
            return 1
        password = first

    try:
        async with async_session_factory() as session:
            action, user_id = await provision_admin(
                session,
                raw_email=args.email,
                display_name=args.display_name,
                password=password,
                promote_existing=args.promote_existing,
            )
    except (ValueError, RuntimeError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    finally:
        await engine.dispose()

    print(f"Admin provisioning result: {action} (user_id={user_id})")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Provision or promote a TuneFlow administrator account securely."
    )
    parser.add_argument("--email", required=True, help="Administrator email address")
    parser.add_argument(
        "--display-name",
        default="TuneFlow Admin",
        help="Administrator display name (required for new accounts)",
    )
    parser.add_argument(
        "--promote-existing",
        action="store_true",
        help="Promote an existing user with the matching email to admin without resetting password",
    )
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    return asyncio.run(_run_cli(args))


if __name__ == "__main__":
    raise SystemExit(main())
