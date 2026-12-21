from datetime import UTC, datetime, timedelta
from typing import Annotated

import httpx
import pytest
from fastapi import APIRouter, Depends, FastAPI
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.rate_limit import compute_limiter_bucket_budgets
from app.core.security import Argon2PasswordService
from app.models.session import Session
from app.models.user import User
from app.modules.auth.dependencies import require_admin
from app.modules.auth.repository import AuthRepository
from scripts.create_admin import provision_admin


async def _csrf_headers(
    client: httpx.AsyncClient,
    *,
    origin: str = "http://localhost:5173",
    extra_headers: dict[str, str] | None = None,
) -> dict[str, str]:
    resp = await client.get("/api/v1/auth/csrf", headers=extra_headers)
    assert resp.status_code == 200
    headers = {"Origin": origin, "X-CSRF-Token": str(resp.json()["csrf_token"])}
    if extra_headers:
        headers.update(extra_headers)
    return headers


async def test_rate_limits_execute_before_session_db_and_argon2_spies(
    app: FastAPI,
    db_client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    now = 1_000.0
    app.state.rate_limit_clock = lambda: now

    session_db_calls = 0
    user_db_calls = 0
    argon2_calls = 0

    orig_get_session = AuthRepository.get_session_with_user_by_token_hash
    orig_get_user = AuthRepository.get_user_by_email

    async def spy_get_session(self: AuthRepository, token_hash: str) -> Session | None:
        nonlocal session_db_calls
        session_db_calls += 1
        return await orig_get_session(self, token_hash)

    async def spy_get_user(self: AuthRepository, normalized_email: str) -> User | None:
        nonlocal user_db_calls
        user_db_calls += 1
        return await orig_get_user(self, normalized_email)

    class SpyArgon2(Argon2PasswordService):
        def _hash_sync(self, password: str) -> str:
            nonlocal argon2_calls
            argon2_calls += 1
            return super()._hash_sync(password)

        def _verify_sync(self, password_hash: str, password: str) -> bool:
            nonlocal argon2_calls
            argon2_calls += 1
            return super()._verify_sync(password_hash, password)

    monkeypatch.setattr(AuthRepository, "get_session_with_user_by_token_hash", spy_get_session)
    monkeypatch.setattr(AuthRepository, "get_user_by_email", spy_get_user)
    app.state.password_service = SpyArgon2()

    caplog.set_level("INFO")

    # 1. Login IP limit (10/60s): first 10 attempts (distributing emails across account limit)
    csrf_resp = await db_client.get("/api/v1/auth/csrf")
    pre_tok = str(csrf_resp.json()["csrf_token"])
    for idx in range(10):
        r = await db_client.post(
            "/api/v1/auth/login",
            headers={
                "Origin": "http://localhost:5173",
                "X-CSRF-Token": pre_tok,
                "X-Forwarded-For": "198.51.100.10",
            },
            json={"email": f"u{idx}@example.com", "password": "wrong-password-123"},
        )
        assert r.status_code == 401

    # 11th request from same IP WITH a bogus session cookie + missing/invalid CSRF must hit
    # login_ip rate limit BEFORE session DB lookup, CSRF check, user DB lookup, or Argon2id!
    session_calls_before = session_db_calls
    user_calls_before = user_db_calls
    argon2_calls_before = argon2_calls

    db_client.cookies.set(
        "tuneflow_session", "bogus-session-token-for-spy", domain="testserver.local"
    )
    limited_ip = await db_client.post(
        "/api/v1/auth/login",
        headers={
            "Origin": "http://localhost:5173",
            "X-CSRF-Token": "invalid-csrf",
            "X-Forwarded-For": "198.51.100.10",
        },
        json={"email": "fresh@example.com", "password": "wrong-password-123"},
    )
    assert limited_ip.status_code == 429
    assert int(limited_ip.headers["Retry-After"]) >= 1
    assert session_db_calls == session_calls_before
    assert user_db_calls == user_calls_before
    assert argon2_calls == argon2_calls_before

    # Advance clock +61s -> login_ip recovers cleanly
    now += 61.0
    db_client.cookies.delete("tuneflow_session", domain="testserver.local")
    recovered = await db_client.post(
        "/api/v1/auth/login",
        headers={
            "Origin": "http://localhost:5173",
            "X-CSRF-Token": pre_tok,
            "X-Forwarded-For": "198.51.100.10",
        },
        json={"email": "u0@example.com", "password": "wrong-password-123"},
    )
    assert recovered.status_code == 401

    # 2. Account-HMAC limit (5/900s): normalize target email across case/spaces on fresh IP
    for email_variant in [
        "Victim@Example.COM",
        "  victim@example.com ",
        "VICTIM@example.com",
        "victim@EXAMPLE.com",
        "Victim@example.COM",
    ]:
        r = await db_client.post(
            "/api/v1/auth/login",
            headers={
                "Origin": "http://localhost:5173",
                "X-CSRF-Token": pre_tok,
                "X-Forwarded-For": "198.51.100.20",
            },
            json={"email": email_variant, "password": "wrong-password-123"},
        )
        assert r.status_code == 401

    user_calls_before = user_db_calls
    argon2_calls_before = argon2_calls
    acct_limited = await db_client.post(
        "/api/v1/auth/login",
        headers={
            "Origin": "http://localhost:5173",
            "X-CSRF-Token": pre_tok,
            "X-Forwarded-For": "198.51.100.20",
        },
        json={"email": "victim@example.com", "password": "wrong-password-123"},
    )
    assert acct_limited.status_code == 429
    assert int(acct_limited.headers["Retry-After"]) >= 1
    assert user_db_calls == user_calls_before
    assert argon2_calls == argon2_calls_before

    # Ensure plaintext email never appears in limiter keys or logs
    assert all(
        "victim@example.com" not in k for k in app.state.auth_rate_limiters.login_acct._buckets
    )
    combined_logs = "\n".join(rec.getMessage() for rec in caplog.records)
    assert "victim@example.com" not in combined_logs

    # Other email on same IP 198.51.100.20 is NOT locked out
    other_acct = await db_client.post(
        "/api/v1/auth/login",
        headers={
            "Origin": "http://localhost:5173",
            "X-CSRF-Token": pre_tok,
            "X-Forwarded-For": "198.51.100.20",
        },
        json={"email": "other@example.com", "password": "wrong-password-123"},
    )
    assert other_acct.status_code == 401

    # 3. Registration IP limit (5/900s) + IPv6 /64 grouping vs distinct /64 + XFF spoofing
    for i in range(5):
        reg_resp = await db_client.post(
            "/api/v1/auth/register",
            headers={
                "Origin": "http://localhost:5173",
                "X-CSRF-Token": pre_tok,
                "X-Forwarded-For": f"2001:db8:abcd:1::{i + 1}",
            },
            json={
                "email": f"v6user{i}@example.com",
                "password": "strong-passphrase-1234",
                "display_name": f"V6 {i}",
            },
        )
        assert reg_resp.status_code == 201
        db_client.cookies.clear()
        csrf_new = await db_client.get(
            "/api/v1/auth/csrf", headers={"X-Forwarded-For": "198.51.100.250"}
        )
        pre_tok = str(csrf_new.json()["csrf_token"])

    # 6th from SAME IPv6 /64 triggers 429 BEFORE user DB lookup or Argon2id
    user_calls_before = user_db_calls
    argon2_calls_before = argon2_calls
    reg_v6_limited = await db_client.post(
        "/api/v1/auth/register",
        headers={
            "Origin": "http://localhost:5173",
            "X-CSRF-Token": pre_tok,
            "X-Forwarded-For": "2001:db8:abcd:1:9999::1",
        },
        json={
            "email": "v6blocked@example.com",
            "password": "strong-passphrase-1234",
            "display_name": "Blocked",
        },
    )
    assert reg_v6_limited.status_code == 429
    assert user_db_calls == user_calls_before
    assert argon2_calls == argon2_calls_before

    # Distinct IPv6 /64 succeeds
    reg_v6_other = await db_client.post(
        "/api/v1/auth/register",
        headers={
            "Origin": "http://localhost:5173",
            "X-CSRF-Token": pre_tok,
            "X-Forwarded-For": "2001:db8:abcd:2::1",
        },
        json={
            "email": "v6allowed@example.com",
            "password": "strong-passphrase-1234",
            "display_name": "Allowed",
        },
    )
    assert reg_v6_other.status_code == 201

    # 4. CSRF bootstrap IP limit (60/60s) executes before session lookup
    db_client.cookies.clear()
    for _ in range(60):
        assert (
            await db_client.get("/api/v1/auth/csrf", headers={"X-Forwarded-For": "203.0.113.88"})
        ).status_code == 200

    session_calls_before = session_db_calls
    db_client.cookies.set("tuneflow_session", "should-not-hit-db", domain="testserver.local")
    csrf_limited = await db_client.get(
        "/api/v1/auth/csrf", headers={"X-Forwarded-For": "203.0.113.88"}
    )
    assert csrf_limited.status_code == 429
    assert int(csrf_limited.headers["Retry-After"]) >= 1
    assert session_db_calls == session_calls_before

    # 5. Logout IP limit (10/60s) executes before session lookup
    db_client.cookies.clear()
    logout_headers = await _csrf_headers(
        db_client, extra_headers={"X-Forwarded-For": "203.0.113.77"}
    )
    for _ in range(10):
        assert (
            await db_client.post("/api/v1/auth/logout", headers=logout_headers)
        ).status_code == 204
        logout_headers = await _csrf_headers(
            db_client, extra_headers={"X-Forwarded-For": "203.0.113.77"}
        )

    session_calls_before = session_db_calls
    db_client.cookies.set("tuneflow_session", "should-not-hit-db", domain="testserver.local")
    logout_limited = await db_client.post("/api/v1/auth/logout", headers=logout_headers)
    assert logout_limited.status_code == 429
    assert session_db_calls == session_calls_before


async def test_spoofed_xff_ignored_from_untrusted_peer(
    app: FastAPI,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AUTH_CSRF_IP_RATE_LIMIT", "3")
    get_settings.cache_clear()
    try:
        from app.main import create_app

        fresh_app = create_app()
        # Untrusted peer 198.51.100.55 is NOT in TRUSTED_PROXY_IPS (127.0.0.1, ::1)
        transport = httpx.ASGITransport(app=fresh_app, client=("198.51.100.55", 54321))
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as c:
            for idx in range(3):
                r = await c.get(
                    "/api/v1/auth/csrf",
                    headers={"X-Forwarded-For": f"203.0.113.{idx + 1}"},
                )
                assert r.status_code == 200

            blocked = await c.get(
                "/api/v1/auth/csrf",
                headers={"X-Forwarded-For": "203.0.113.99"},
            )
            assert blocked.status_code == 429
    finally:
        get_settings.cache_clear()


async def test_rate_limiter_capacity_and_storage_failure_fail_closed_with_503(
    monkeypatch: pytest.MonkeyPatch,
    db_client: httpx.AsyncClient,
    app: FastAPI,
) -> None:
    # 1. Unexpected limiter exception fails closed with 503
    from app.modules.auth.dependencies import get_auth_rate_limiters

    limiters = get_auth_rate_limiters(
        type("Req", (), {"app": app})()  # type: ignore[arg-type]
    )

    async def broken_check(_key: str) -> object:
        raise RuntimeError("simulated bucket store error")

    monkeypatch.setattr(limiters.csrf_ip, "check", broken_check)
    err_resp = await db_client.get("/api/v1/auth/csrf")
    assert err_resp.status_code == 503
    assert err_resp.json()["error"]["code"] == "auth_service_busy"
    assert int(err_resp.headers["Retry-After"]) >= 1
    monkeypatch.undo()

    # 2. Capacity exhaustion at max_buckets returns 503 for unseen IPs while preserving active IPs
    monkeypatch.setenv("RATE_LIMIT_MAX_TOTAL_BUCKETS", "60")
    monkeypatch.setenv("AUTH_CSRF_IP_RATE_LIMIT", "2")
    get_settings.cache_clear()
    try:
        from app.main import create_app

        cap_app = create_app()
        csrf_budget = compute_limiter_bucket_budgets(60)["csrf_ip"]
        transport = httpx.ASGITransport(app=cap_app, client=("127.0.0.1", 54321))
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as c:
            # Abuse 203.0.113.1 to trigger active 429
            assert (
                await c.get("/api/v1/auth/csrf", headers={"X-Forwarded-For": "203.0.113.1"})
            ).status_code == 200
            assert (
                await c.get("/api/v1/auth/csrf", headers={"X-Forwarded-For": "203.0.113.1"})
            ).status_code == 200
            for i in range(2, csrf_budget + 1):
                assert (
                    await c.get("/api/v1/auth/csrf", headers={"X-Forwarded-For": f"203.0.113.{i}"})
                ).status_code == 200

            # Next unseen IP beyond csrf_budget fails closed with 503
            busy_resp = await c.get(
                "/api/v1/auth/csrf", headers={"X-Forwarded-For": "203.0.113.200"}
            )
            assert busy_resp.status_code == 503
            assert int(busy_resp.headers["Retry-After"]) >= 1

            # Active abused IP 203.0.113.1 still gets 429 (was NOT evicted!)
            still_limited = await c.get(
                "/api/v1/auth/csrf", headers={"X-Forwarded-For": "203.0.113.1"}
            )
            assert still_limited.status_code == 429
    finally:
        get_settings.cache_clear()


async def test_require_admin_rbac_with_dynamic_test_route(
    app: FastAPI,
    db_client: httpx.AsyncClient,
    db_session: AsyncSession,
) -> None:
    # Mount a test-only route using require_admin (zero fake admin endpoints in prod app/)
    probe_router = APIRouter()

    @probe_router.get("/__test__/admin-only")
    async def admin_probe(
        admin_user: Annotated[User, Depends(require_admin)],
    ) -> dict[str, str]:
        return {"admin_email": admin_user.email}

    app.include_router(probe_router)

    # 1. Anonymous -> 401
    anon = await db_client.get("/__test__/admin-only")
    assert anon.status_code == 401
    assert anon.json()["error"]["code"] == "unauthenticated"

    # 2. Invalid / expired / revoked session -> 401
    db_client.cookies.set("tuneflow_session", "invalid-token", domain="testserver.local")
    assert (await db_client.get("/__test__/admin-only")).status_code == 401

    # 3. Active listener -> 403 forbidden
    db_client.cookies.clear()
    reg_headers = await _csrf_headers(db_client, extra_headers={"X-Forwarded-For": "198.51.100.31"})
    reg = await db_client.post(
        "/api/v1/auth/register",
        headers=reg_headers,
        json={
            "email": "listener-rbac@example.com",
            "password": "listener-passphrase-123",
            "display_name": "Listener RBAC",
        },
    )
    assert reg.status_code == 201
    listener_resp = await db_client.get("/__test__/admin-only")
    assert listener_resp.status_code == 403
    assert listener_resp.json()["error"]["code"] == "forbidden"

    # 4. Provision active admin via CLI service and sign in -> 200
    action, admin_id = await provision_admin(
        db_session,
        raw_email="rbac-admin@example.com",
        display_name="RBAC Admin",
        password="admin-passphrase-1234",
        promote_existing=False,
    )
    assert action == "created"

    db_client.cookies.clear()
    login_headers = await _csrf_headers(
        db_client, extra_headers={"X-Forwarded-For": "198.51.100.32"}
    )
    login_resp = await db_client.post(
        "/api/v1/auth/login",
        headers=login_headers,
        json={"email": "rbac-admin@example.com", "password": "admin-passphrase-1234"},
    )
    assert login_resp.status_code == 200
    admin_tok = login_resp.cookies.get("tuneflow_session")
    assert admin_tok is not None

    ok_admin = await db_client.get("/__test__/admin-only")
    assert ok_admin.status_code == 200
    assert ok_admin.json() == {"admin_email": "rbac-admin@example.com"}

    # 5. Deactivate admin -> immediately 401 unauthenticated
    await db_session.execute(
        update(User).where(User.id == admin_id).values(is_active=False)  # type: ignore[arg-type]
    )
    await db_session.commit()
    assert (await db_client.get("/__test__/admin-only")).status_code == 401

    # 6. Reactivate admin, then expire session -> 401
    await db_session.execute(
        update(User).where(User.id == admin_id).values(is_active=True)  # type: ignore[arg-type]
    )
    await db_session.execute(
        update(Session)
        .where(Session.user_id == admin_id)  # type: ignore[arg-type]
        .values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
    )
    await db_session.commit()
    assert (await db_client.get("/__test__/admin-only")).status_code == 401
