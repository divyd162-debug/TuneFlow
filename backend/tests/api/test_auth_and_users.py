import asyncio
from datetime import UTC, datetime, timedelta

import argon2
import httpx
import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import Argon2PasswordService, hash_session_token
from app.models.session import Session
from app.models.user import User
from scripts.create_admin import provision_admin


def _cookie_headers(resp: httpx.Response) -> list[str]:
    return resp.headers.get_list("set-cookie")


async def _csrf_headers(
    client: httpx.AsyncClient,
    *,
    origin: str = "http://localhost:5173",
) -> dict[str, str]:
    csrf_resp = await client.get("/api/v1/auth/csrf")
    assert csrf_resp.status_code == 200
    token = csrf_resp.json()["csrf_token"]
    return {"Origin": origin, "X-CSRF-Token": token}


async def test_register_normalizes_email_hashes_argon2id_and_preserves_password_whitespace(
    db_client: httpx.AsyncClient,
    db_session: AsyncSession,
) -> None:
    raw_password = "  correct horse battery  "
    reg_headers = await _csrf_headers(db_client)
    resp = await db_client.post(
        "/api/v1/auth/register",
        headers=reg_headers,
        json={
            "email": "  Listener.One@Example.COM ",
            "password": raw_password,
            "display_name": "  Listener One  ",
        },
    )
    assert resp.status_code == 201
    body = resp.json()
    assert body["email"] == "listener.one@example.com"
    assert body["display_name"] == "Listener One"
    assert body["role"] == "listener"
    assert "password_hash" not in body
    assert "token_hash" not in body

    cookies = [c.lower() for c in _cookie_headers(resp)]
    session_cookies = [c for c in cookies if c.startswith("tuneflow_session=")]
    assert len(session_cookies) == 1
    cookie_header = session_cookies[0]
    assert "httponly" in cookie_header
    assert "samesite=lax" in cookie_header
    assert "path=/" in cookie_header
    assert "domain=" not in cookie_header
    assert any(c.startswith("tuneflow_preauth_nonce=") and "max-age=0" in c for c in cookies)
    assert any(c.startswith("tuneflow_csrf=") and "httponly" in c for c in cookies)

    raw_token = resp.cookies.get("tuneflow_session")
    assert raw_token is not None
    assert len(raw_token) >= 43

    user = await db_session.scalar(select(User).where(User.email == "listener.one@example.com"))
    assert user is not None
    assert user.password_hash.startswith("$argon2id$")
    assert raw_password not in user.password_hash

    db_sess = await db_session.scalar(select(Session).where(Session.user_id == user.id))
    assert db_sess is not None
    assert db_sess.token_hash == hash_session_token(raw_token)
    assert db_sess.token_hash != raw_token

    # Verify whitespace was preserved verbatim: trimmed password fails, exact spaces succeed
    bad_login = await db_client.post(
        "/api/v1/auth/login",
        headers=await _csrf_headers(db_client),
        json={"email": "listener.one@example.com", "password": raw_password.strip()},
    )
    assert bad_login.status_code == 401

    good_login = await db_client.post(
        "/api/v1/auth/login",
        headers=await _csrf_headers(db_client),
        json={"email": "LISTENER.ONE@example.com", "password": raw_password},
    )
    assert good_login.status_code == 200


async def test_register_rejects_client_supplied_role_and_bad_passwords(
    db_client: httpx.AsyncClient,
) -> None:
    headers = await _csrf_headers(db_client)
    role_resp = await db_client.post(
        "/api/v1/auth/register",
        headers=headers,
        json={
            "email": "attacker@example.com",
            "password": "strong-passphrase-1234",
            "display_name": "Attacker",
            "role": "admin",
        },
    )
    assert role_resp.status_code == 422
    assert role_resp.json()["error"]["code"] == "validation_error"

    short_pw = await db_client.post(
        "/api/v1/auth/register",
        headers=headers,
        json={"email": "short@example.com", "password": "too-short", "display_name": "Short"},
    )
    assert short_pw.status_code == 422

    blank_pw = await db_client.post(
        "/api/v1/auth/register",
        headers=headers,
        json={"email": "blank@example.com", "password": " " * 16, "display_name": "Blank"},
    )
    assert blank_pw.status_code == 422

    too_long_pw = await db_client.post(
        "/api/v1/auth/register",
        headers=headers,
        json={"email": "long@example.com", "password": "x" * 129, "display_name": "Long"},
    )
    assert too_long_pw.status_code == 422
    assert "x" * 129 not in too_long_pw.text


async def test_register_duplicate_and_concurrent_duplicate_return_409(
    db_client: httpx.AsyncClient,
    app: object,
    db_engine: object,
) -> None:
    from fastapi import FastAPI
    from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker

    assert isinstance(app, FastAPI)
    assert isinstance(db_engine, AsyncEngine)

    first = await db_client.post(
        "/api/v1/auth/register",
        headers=await _csrf_headers(db_client),
        json={
            "email": "dup@example.com",
            "password": "correct horse battery staple",
            "display_name": "First",
        },
    )
    assert first.status_code == 201

    second = await db_client.post(
        "/api/v1/auth/register",
        headers=await _csrf_headers(db_client),
        json={
            "email": "DUP@Example.COM",
            "password": "another strong passphrase",
            "display_name": "Second",
        },
    )
    assert second.status_code == 409
    assert second.json()["error"]["code"] == "email_already_exists"

    # Concurrent duplicate registration across two independent sessions/clients
    from app.core.database import get_db_session
    from app.main import create_app

    session_factory = async_sessionmaker(
        bind=db_engine, class_=AsyncSession, expire_on_commit=False
    )

    async def _concurrent_register() -> int:
        local_app = create_app()

        async def _override():
            async with session_factory() as s:
                yield s

        local_app.dependency_overrides[get_db_session] = _override
        transport = httpx.ASGITransport(app=local_app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as c:
            headers = await _csrf_headers(c)
            r = await c.post(
                "/api/v1/auth/register",
                headers=headers,
                json={
                    "email": "race@example.com",
                    "password": "race-condition-password-123",
                    "display_name": "Racer",
                },
            )
            return r.status_code

    statuses = await asyncio.gather(_concurrent_register(), _concurrent_register())
    assert sorted(statuses) == [201, 409]


async def test_login_generic_errors_session_rotation_and_multi_device_preservation(
    db_client: httpx.AsyncClient,
    db_session: AsyncSession,
) -> None:
    reg = await db_client.post(
        "/api/v1/auth/register",
        headers=await _csrf_headers(db_client),
        json={
            "email": "multi@example.com",
            "password": "multi-device-passphrase-1",
            "display_name": "Multi Device",
        },
    )
    assert reg.status_code == 201
    device1_token = reg.cookies.get("tuneflow_session")
    assert device1_token is not None

    # Generic 401 errors are identical for unknown email and wrong password
    unknown_resp = await db_client.post(
        "/api/v1/auth/login",
        headers=await _csrf_headers(db_client),
        json={"email": "nobody@example.com", "password": "wrong-password-123"},
    )
    wrong_pw_resp = await db_client.post(
        "/api/v1/auth/login",
        headers=await _csrf_headers(db_client),
        json={"email": "multi@example.com", "password": "wrong-password-123"},
    )
    assert unknown_resp.status_code == 401
    assert wrong_pw_resp.status_code == 401
    assert unknown_resp.json()["error"]["code"] == "invalid_credentials"
    assert unknown_resp.json()["error"]["message"] == wrong_pw_resp.json()["error"]["message"]

    # Device 2 logs in (no existing session cookie on device 2)
    db_client.cookies.clear()
    login2 = await db_client.post(
        "/api/v1/auth/login",
        headers=await _csrf_headers(db_client),
        json={"email": "multi@example.com", "password": "multi-device-passphrase-1"},
    )
    assert login2.status_code == 200
    device2_token = login2.cookies.get("tuneflow_session")
    assert device2_token is not None
    assert device2_token != device1_token

    # Device 1 re-logs in -> rotates ONLY device 1's session, leaving device 2 active!
    db_client.cookies.clear()
    db_client.cookies.set("tuneflow_session", device1_token)
    login1_rotated = await db_client.post(
        "/api/v1/auth/login",
        headers=await _csrf_headers(db_client),
        json={"email": "multi@example.com", "password": "multi-device-passphrase-1"},
    )
    assert login1_rotated.status_code == 200
    device1_new_token = login1_rotated.cookies.get("tuneflow_session")
    assert device1_new_token is not None
    assert device1_new_token != device1_token

    # Old device 1 token is revoked (401)
    db_client.cookies.clear()
    db_client.cookies.set("tuneflow_session", device1_token)
    assert (await db_client.get("/api/v1/auth/me")).status_code == 401

    # New device 1 token and device 2 token are both active (200)
    db_client.cookies.clear()
    db_client.cookies.set("tuneflow_session", device1_new_token)
    assert (await db_client.get("/api/v1/auth/me")).status_code == 200
    db_client.cookies.clear()
    db_client.cookies.set("tuneflow_session", device2_token)
    assert (await db_client.get("/api/v1/auth/me")).status_code == 200

    # Logging out on device 1 revokes device 1 while preserving device 2
    db_client.cookies.clear()
    db_client.cookies.set("tuneflow_session", device1_new_token)
    logout_headers = await _csrf_headers(db_client)
    assert (await db_client.post("/api/v1/auth/logout", headers=logout_headers)).status_code == 204
    db_client.cookies.clear()
    db_client.cookies.set("tuneflow_session", device1_new_token)
    assert (await db_client.get("/api/v1/auth/me")).status_code == 401
    db_client.cookies.clear()
    db_client.cookies.set("tuneflow_session", device2_token)
    assert (await db_client.get("/api/v1/auth/me")).status_code == 200


async def test_auth_never_logs_raw_passwords_or_session_tokens(
    db_client: httpx.AsyncClient,
    caplog: pytest.LogCaptureFixture,
) -> None:
    secret_pw = "  ultra-secret-password-99  "
    caplog.set_level("DEBUG")
    reg = await db_client.post(
        "/api/v1/auth/register",
        headers=await _csrf_headers(db_client),
        json={
            "email": "nolog@example.com",
            "password": secret_pw,
            "display_name": "No Log",
        },
    )
    assert reg.status_code == 201
    raw_token = reg.cookies.get("tuneflow_session")
    assert raw_token is not None

    await db_client.post(
        "/api/v1/auth/login",
        headers=await _csrf_headers(db_client),
        json={"email": "nolog@example.com", "password": secret_pw},
    )
    await db_client.post(
        "/api/v1/auth/login",
        headers=await _csrf_headers(db_client),
        json={"email": "nolog@example.com", "password": "wrong-" + secret_pw},
    )
    await db_client.post("/api/v1/auth/logout", headers=await _csrf_headers(db_client))

    combined_logs = "\n".join(rec.getMessage() for rec in caplog.records)
    assert secret_pw not in combined_logs
    assert secret_pw.strip() not in combined_logs
    assert raw_token not in combined_logs


async def test_session_expiry_revocation_inactive_user_and_throttled_last_seen(
    db_client: httpx.AsyncClient,
    db_session: AsyncSession,
) -> None:
    # Missing session -> 401
    assert (await db_client.get("/api/v1/auth/me")).status_code == 401

    reg = await db_client.post(
        "/api/v1/auth/register",
        headers=await _csrf_headers(db_client),
        json={
            "email": "lifecycle@example.com",
            "password": "lifecycle-passphrase-123",
            "display_name": "Lifecycle",
        },
    )
    assert reg.status_code == 201
    token = reg.cookies.get("tuneflow_session")
    assert token is not None

    me_resp = await db_client.get("/api/v1/auth/me")
    assert me_resp.status_code == 200
    assert me_resp.headers.get("cache-control") == "no-store"

    # Throttled last_seen_at: immediate second request does NOT advance last_seen_at
    sess = await db_session.scalar(
        select(Session).where(Session.token_hash == hash_session_token(token))
    )
    assert sess is not None
    session_id = sess.id
    user_id = sess.user_id
    initial_last_seen = sess.last_seen_at

    await db_client.get("/api/v1/auth/me")
    await db_session.refresh(sess)
    assert sess.last_seen_at == initial_last_seen

    # Backdate last_seen_at beyond 300s throttle -> next request updates it
    stale_seen = datetime.now(UTC) - timedelta(seconds=360)
    await db_session.execute(
        update(Session).where(Session.id == session_id).values(last_seen_at=stale_seen)
    )
    await db_session.commit()
    assert (await db_client.get("/api/v1/auth/me")).status_code == 200
    await db_session.refresh(sess)
    assert sess.last_seen_at > stale_seen

    # Inactive user rejected with 401 on both /auth/me and /auth/login
    await db_session.execute(update(User).where(User.id == user_id).values(is_active=False))
    await db_session.commit()
    assert (await db_client.get("/api/v1/auth/me")).status_code == 401
    inactive_login = await db_client.post(
        "/api/v1/auth/login",
        headers=await _csrf_headers(db_client),
        json={"email": "lifecycle@example.com", "password": "lifecycle-passphrase-123"},
    )
    assert inactive_login.status_code == 401

    # Reactivate user, then expire session -> 401
    await db_session.execute(update(User).where(User.id == user_id).values(is_active=True))
    await db_session.execute(
        update(Session)
        .where(Session.id == session_id)
        .values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
    )
    await db_session.commit()
    assert (await db_client.get("/api/v1/auth/me")).status_code == 401


async def test_logout_revokes_session_clears_cookie_and_is_idempotent(
    db_client: httpx.AsyncClient,
    db_session: AsyncSession,
) -> None:
    reg = await db_client.post(
        "/api/v1/auth/register",
        headers=await _csrf_headers(db_client),
        json={
            "email": "logout@example.com",
            "password": "logout-passphrase-1234",
            "display_name": "Logout User",
        },
    )
    token = reg.cookies.get("tuneflow_session")
    assert token is not None

    logout_resp = await db_client.post(
        "/api/v1/auth/logout",
        headers=await _csrf_headers(db_client),
    )
    assert logout_resp.status_code == 204
    cleared_cookies = [c.lower() for c in _cookie_headers(logout_resp)]
    assert any(c.startswith("tuneflow_session=") and "max-age=0" in c for c in cleared_cookies)
    assert any(c.startswith("tuneflow_csrf=") and "max-age=0" in c for c in cleared_cookies)
    assert any(
        c.startswith("tuneflow_preauth_nonce=") and "max-age=0" in c for c in cleared_cookies
    )

    sess = await db_session.scalar(
        select(Session).where(Session.token_hash == hash_session_token(token))
    )
    assert sess is not None
    assert sess.revoked_at is not None

    # Subsequent /auth/me with old token fails (401)
    db_client.cookies.set("tuneflow_session", token)
    assert (await db_client.get("/api/v1/auth/me")).status_code == 401

    # Repeated logout with refreshed pre-auth CSRF token is safe and returns 204
    db_client.cookies.clear()
    repeat = await db_client.post(
        "/api/v1/auth/logout",
        headers=await _csrf_headers(db_client),
    )
    assert repeat.status_code == 204


async def test_users_me_get_and_patch_allowlist(
    db_client: httpx.AsyncClient,
) -> None:
    assert (await db_client.get("/api/v1/users/me")).status_code == 401

    await db_client.post(
        "/api/v1/auth/register",
        headers=await _csrf_headers(db_client),
        json={
            "email": "profile@example.com",
            "password": "profile-passphrase-1234",
            "display_name": "Original Name",
        },
    )

    profile_resp = await db_client.get("/api/v1/users/me")
    assert profile_resp.status_code == 200
    assert profile_resp.headers.get("cache-control") == "no-store"
    assert profile_resp.json()["display_name"] == "Original Name"
    assert "password_hash" not in profile_resp.json()

    # Forbidden fields rejected (422)
    patch_headers = await _csrf_headers(db_client)
    for bad_payload in [
        {"display_name": "New", "role": "admin"},
        {"display_name": "New", "is_active": False},
        {"display_name": "New", "email": "hacked@example.com"},
        {"display_name": "   "},
    ]:
        bad_patch = await db_client.patch(
            "/api/v1/users/me",
            headers=patch_headers,
            json=bad_payload,
        )
        assert bad_patch.status_code == 422

    good_patch = await db_client.patch(
        "/api/v1/users/me",
        headers=patch_headers,
        json={"display_name": "  Updated Listener  "},
    )
    assert good_patch.status_code == 200
    assert good_patch.json()["display_name"] == "Updated Listener"
    assert good_patch.json()["role"] == "listener"


async def test_login_transparent_argon2_rehash_and_create_admin_cli(
    db_client: httpx.AsyncClient,
    db_session: AsyncSession,
) -> None:
    # Seed user with older time_cost=2 hash via provision_admin
    weak_svc = Argon2PasswordService(
        hasher=argon2.PasswordHasher(
            time_cost=2,
            memory_cost=65536,
            parallelism=4,
            type=argon2.Type.ID,
        )
    )
    action, user_id = await provision_admin(
        db_session,
        raw_email="  Admin.User@Example.COM ",
        display_name="Site Admin",
        password="  admin passphrase 1234  ",
        promote_existing=False,
        password_service=weak_svc,
    )
    assert action == "created"

    user = await db_session.scalar(select(User).where(User.email == "admin.user@example.com"))
    assert user is not None
    assert str(user.id) == user_id
    assert user.role == "admin"
    assert ",t=2," in user.password_hash

    # Logging in upgrades password_hash to t=3 transparently
    login_resp = await db_client.post(
        "/api/v1/auth/login",
        headers=await _csrf_headers(db_client),
        json={"email": "admin.user@example.com", "password": "  admin passphrase 1234  "},
    )
    assert login_resp.status_code == 200
    assert login_resp.json()["role"] == "admin"

    await db_session.refresh(user)
    assert ",t=3," in user.password_hash

    # Duplicate provision_admin without --promote-existing fails safely
    with pytest.raises(RuntimeError, match="already exists"):
        await provision_admin(
            db_session,
            raw_email="admin.user@example.com",
            display_name="Admin",
            password="  admin passphrase 1234  ",
            promote_existing=False,
        )

    # Promote an existing listener account cleanly
    await db_client.post(
        "/api/v1/auth/register",
        headers=await _csrf_headers(db_client),
        json={
            "email": "promoteme@example.com",
            "password": "promote-passphrase-123",
            "display_name": "Promote Me",
        },
    )
    promo_action, _ = await provision_admin(
        db_session,
        raw_email="promoteme@example.com",
        display_name="Promote Me",
        password=None,
        promote_existing=True,
    )
    assert promo_action == "promoted"


async def test_validation_skips_argon2_and_saturation_returns_503_with_retry_after(
    app: object,
    db_client: httpx.AsyncClient,
) -> None:
    import threading

    from fastapi import FastAPI

    assert isinstance(app, FastAPI)

    argon2_calls = 0

    class SpyBlockingService(Argon2PasswordService):
        def __init__(self) -> None:
            super().__init__(
                max_concurrency=1,
                acquire_timeout_seconds=0.05,
                execution_timeout_seconds=2.0,
            )
            self.started = threading.Event()
            self.release = threading.Event()

        def _dummy_verify_sync(self, password: str) -> bool:
            nonlocal argon2_calls
            argon2_calls += 1
            self.started.set()
            self.release.wait(timeout=2.0)
            return False

        def _hash_sync(self, password: str) -> str:
            nonlocal argon2_calls
            argon2_calls += 1
            return super()._hash_sync(password)

    spy = SpyBlockingService()
    app.state.password_service = spy

    # Invalid request fails Pydantic validation BEFORE invoking Argon2id
    bad_reg = await db_client.post(
        "/api/v1/auth/register",
        headers=await _csrf_headers(db_client),
        json={"email": "not-an-email", "password": "short", "display_name": "Bad"},
    )
    assert bad_reg.status_code == 422
    assert argon2_calls == 0

    # Concurrent saturation over HTTP returns 503 + Retry-After
    sat_headers = await _csrf_headers(db_client)
    first_task = asyncio.create_task(
        db_client.post(
            "/api/v1/auth/login",
            headers=sat_headers,
            json={"email": "unknown@example.com", "password": "some-password-123"},
        )
    )
    assert await asyncio.to_thread(spy.started.wait, 1.0) is True

    saturated_resp = await db_client.post(
        "/api/v1/auth/login",
        headers=sat_headers,
        json={"email": "unknown2@example.com", "password": "some-password-123"},
    )
    assert saturated_resp.status_code == 503
    assert saturated_resp.json()["error"]["code"] == "auth_service_busy"
    assert int(saturated_resp.headers["Retry-After"]) >= 1

    spy.release.set()
    first_resp = await first_task
    assert first_resp.status_code == 401
