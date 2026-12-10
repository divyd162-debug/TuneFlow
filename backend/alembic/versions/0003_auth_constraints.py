"""auth_constraints

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-10 20:25:00.000000
"""

import re
from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0003"
down_revision: str | Sequence[str] | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen M4.1 canonical email policy (independent of mutable app.* modules):
# - ASCII only, trimmed, lowercase, 3..254 chars total
# - dot-atom local-part (1..64 chars, no leading/trailing/consecutive dots, no quotes)
# - LDH domain (1..253 chars, labels 1..63 chars without leading/trailing hyphens)
# - TLD >= 2 ASCII letters or xn-- punycode; rejects RFC 2606/6761 reserved TLDs
CANONICAL_EMAIL_PG_REGEX = (
    r"^[a-z0-9!#$%&'*+/=?^_`{|}~-]+(\.[a-z0-9!#$%&'*+/=?^_`{|}~-]+)*"
    r"@([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+"
    r"([a-z]{2,63}|xn--[a-z0-9]{1,59})$"
)
CANONICAL_EMAIL_PG_SQL_LITERAL = CANONICAL_EMAIL_PG_REGEX.replace("'", "''")
RESERVED_EMAIL_TLD_PG_REGEX = r"\.(arpa|invalid|local|localhost|onion|test)$"

_CANONICAL_EMAIL_RE = re.compile(CANONICAL_EMAIL_PG_REGEX)
_RESERVED_EMAIL_TLD_RE = re.compile(RESERVED_EMAIL_TLD_PG_REGEX)

EMAIL_NORMALIZED_CHECK = (
    "email = lower(btrim(email)) "
    "AND octet_length(email) = char_length(email) "
    "AND length(email) BETWEEN 3 AND 254 "
    "AND length(split_part(email, '@', 1)) BETWEEN 1 AND 64 "
    "AND length(split_part(email, '@', 2)) BETWEEN 1 AND 253 "
    f"AND email ~ '{CANONICAL_EMAIL_PG_SQL_LITERAL}' "
    f"AND email !~ '{RESERVED_EMAIL_TLD_PG_REGEX}'"
)
DISPLAY_NAME_NONEMPTY_CHECK = "length(btrim(display_name)) > 0 AND display_name !~ '^[[:space:]]*$'"


def _normalize_email_frozen(raw_email: str) -> str:
    return raw_email.strip().lower()


def _validate_canonical_email_frozen(raw_email: object) -> str:
    """Validate and normalize an email using the frozen M4.1 migration policy."""
    if not isinstance(raw_email, str):
        raise ValueError("Email must be a string")

    normalized = _normalize_email_frozen(raw_email)
    if not normalized.isascii():
        raise ValueError("Email must contain ASCII characters only")
    if not 3 <= len(normalized) <= 254:
        raise ValueError("Email length must be between 3 and 254 characters")
    if normalized.count("@") != 1:
        raise ValueError("Email must contain exactly one '@' character")

    local_part, domain_part = normalized.split("@", 1)
    if not 1 <= len(local_part) <= 64:
        raise ValueError("Email local part must be between 1 and 64 characters")
    if not 1 <= len(domain_part) <= 253:
        raise ValueError("Email domain part must be between 1 and 253 characters")
    if _CANONICAL_EMAIL_RE.fullmatch(normalized) is None:
        raise ValueError("Email format is not valid under the canonical email policy")
    if _RESERVED_EMAIL_TLD_RE.search(normalized) is not None:
        raise ValueError("Reserved email domain is not allowed")

    return normalized


def upgrade() -> None:
    bind = op.get_bind()

    # Serialize writes on `users` for the entire migration transaction so no concurrent
    # writer can introduce blank, malformed, or colliding rows between preflight and DDL.
    bind.execute(sa.text("SET LOCAL lock_timeout = '5s'"))
    bind.execute(sa.text("LOCK TABLE users IN SHARE ROW EXCLUSIVE MODE"))

    # Preflight 1: detect blank, non-ASCII, or malformed existing emails using the exact
    # canonical PostgreSQL rules AND verify every candidate row passes the frozen validator.
    invalid_email_rows = (
        bind.execute(
            sa.text(
                """
                SELECT id
                FROM users
                WHERE email IS NULL
                   OR octet_length(btrim(email)) <> char_length(btrim(email))
                   OR length(btrim(email)) NOT BETWEEN 3 AND 254
                   OR length(split_part(lower(btrim(email)), '@', 1)) NOT BETWEEN 1 AND 64
                   OR length(split_part(lower(btrim(email)), '@', 2)) NOT BETWEEN 1 AND 253
                   OR lower(btrim(email)) !~ :email_regex
                   OR lower(btrim(email)) ~ :reserved_tld_regex
                ORDER BY created_at, id
                """
            ),
            {
                "email_regex": CANONICAL_EMAIL_PG_REGEX,
                "reserved_tld_regex": RESERVED_EMAIL_TLD_PG_REGEX,
            },
        )
        .scalars()
        .all()
    )

    if not invalid_email_rows:
        # Defense-in-depth: ensure zero legacy rows pass SQL preflight yet fail frozen validation.
        app_rejected_ids: list[object] = []
        existing_rows = bind.execute(
            sa.text("SELECT id, email FROM users ORDER BY created_at, id")
        ).all()
        for row in existing_rows:
            try:
                _validate_canonical_email_frozen(row.email)
            except ValueError:
                app_rejected_ids.append(row.id)
        invalid_email_rows = app_rejected_ids

    if invalid_email_rows:
        sample_ids = ", ".join(str(uid) for uid in invalid_email_rows[:10])
        raise RuntimeError(
            f"Migration 0003 aborted: found {len(invalid_email_rows)} user row(s) with blank or "
            f"malformed email addresses (user IDs: {sample_ids}). "
            "Repair or remove invalid user rows before running alembic upgrade head."
        )

    # Preflight 2: detect case-insensitive / whitespace collisions after lower(btrim(email)).
    collision_rows = bind.execute(
        sa.text(
            """
            SELECT count(*) AS duplicate_count,
                   array_agg(id ORDER BY created_at, id) AS user_ids
            FROM users
            GROUP BY lower(btrim(email))
            HAVING count(*) > 1
            """
        )
    ).all()
    if collision_rows:
        groups = "; ".join(
            f"{row.duplicate_count} rows ({', '.join(str(uid) for uid in row.user_ids)})"
            for row in collision_rows[:10]
        )
        raise RuntimeError(
            f"Migration 0003 aborted: found {len(collision_rows)} case-insensitive email "
            f"collision group(s) after lower(btrim(email)) [{groups}]. "
            "Resolve duplicate accounts manually before running alembic upgrade head."
        )

    # Preflight 3: detect blank or whitespace-only display names (including tabs/newlines).
    blank_display_rows = (
        bind.execute(
            sa.text(
                """
                SELECT id
                FROM users
                WHERE display_name IS NULL
                   OR length(btrim(display_name)) = 0
                   OR display_name ~ '^[[:space:]]*$'
                ORDER BY created_at, id
                """
            )
        )
        .scalars()
        .all()
    )
    if blank_display_rows:
        sample_ids = ", ".join(str(uid) for uid in blank_display_rows[:10])
        raise RuntimeError(
            f"Migration 0003 aborted: found {len(blank_display_rows)} user row(s) with blank "
            f"display_name (user IDs: {sample_ids}). "
            "Populate non-empty display_name values before running alembic upgrade head."
        )

    # Normalize existing data only after every preflight check succeeds.
    bind.execute(
        sa.text(
            """
            UPDATE users
            SET email = lower(btrim(email)),
                display_name = btrim(display_name)
            WHERE email <> lower(btrim(email))
               OR display_name <> btrim(display_name)
            """
        )
    )

    # Retain existing `uq_users_email` (no redundant unique index) + add canonical CHECKs.
    op.create_check_constraint(
        op.f("ck_users_email_normalized"),
        "users",
        EMAIL_NORMALIZED_CHECK,
    )
    op.create_check_constraint(
        op.f("ck_users_display_name_nonempty"),
        "users",
        DISPLAY_NAME_NONEMPTY_CHECK,
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_users_display_name_nonempty"), "users", type_="check")
    op.drop_constraint(op.f("ck_users_email_normalized"), "users", type_="check")
