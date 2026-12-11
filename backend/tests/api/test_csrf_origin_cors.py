import asyncio

import httpx
import pytest
from fastapi import FastAPI

from app.core.config import get_settings
from app.core.security import Argon2PasswordService, CsrfService


async def _register_and_get_csrf(
    client: httpx.AsyncClient,
    *,
    email: str,
    origin: str = "http://localhost:5173",
) -> str:
    csrf_resp = await client.get("/api/v1/auth/csrf")
    assert csrf_resp.status_code == 200
    preauth_token = csrf_resp.json()["csrf_token"]

    reg_resp = await client.post(
        "/api/v1/auth/register",
        headers={"Origin": origin, "X-CSRF-Token": preauth_token},
        json={
            "email": email,
            "password": "strong-passphrase-1234",
            "display_name": "CSRF Test User",
        },
    )
    assert reg_resp.status_code == 201

    session_csrf = await client.get("/api/v1/auth/csrf")
    assert session_csrf.status_code == 200
    return str(session_csrf.json()["csrf_token"])


async def test_csrf_bootstrap_idempotent_multi_tab_and_near_expiry_rotation(
    app: FastAPI,
    db_client: httpx.AsyncClient,
) -> None:
    now = 1_700_000_000.0
    app.state.csrf_service = CsrfService(secret="s" * 32, ttl_seconds=3600, clock=lambda: now)

    # 1. Anonymous bootstrap issues host-only cookies + Cache-Control: no-store / Pragma: no-cache
    r1 = await db_client.get("/api/v1/auth/csrf")
    assert r1.status_code == 200
    assert r1.headers.get("cache-control") == "no-store"
    assert r1.headers.get("pragma") == "no-cache"
    tok1 = r1.json()["csrf_token"]
    set_cookies_1 = [c.lower() for c in r1.headers.get_list("set-cookie")]
    assert any(
        c.startswith("tuneflow_preauth_nonce=") and "httponly" in c and "samesite=lax" in c
        for c in set_cookies_1
    )
    assert any(
        c.startswith("tuneflow_csrf=") and "httponly" in c and "samesite=lax" in c
        for c in set_cookies_1
    )
    assert all("domain=" not in c for c in set_cookies_1)

    # 2. Second tab sharing cookies calls GET /auth/csrf -> reuses exact token without overwriting
    r2 = await db_client.get("/api/v1/auth/csrf")
    assert r2.status_code == 200
    assert r2.json()["csrf_token"] == tok1
    assert r2.headers.get_list("set-cookie") == []

    # Tab 1 can still submit login with tok1 cleanly!
    reg = await db_client.post(
        "/api/v1/auth/register",
        headers={"Origin": "http://localhost:5173", "X-CSRF-Token": tok1},
        json={
            "email": "multitab@example.com",
            "password": "multi-tab-password-123",
            "display_name": "Multi Tab",
        },
    )
    assert reg.status_code == 201

    # 3. Authenticated bootstrap reuses rotated session CSRF token without clobbering
    auth_r1 = await db_client.get("/api/v1/auth/csrf")
    assert auth_r1.status_code == 200
    auth_tok1 = auth_r1.json()["csrf_token"]
    assert auth_tok1 != tok1
    assert auth_r1.headers.get_list("set-cookie") == []

    auth_r2 = await db_client.get("/api/v1/auth/csrf")
    assert auth_r2.status_code == 200
    assert auth_r2.json()["csrf_token"] == auth_tok1
    assert auth_r2.headers.get_list("set-cookie") == []

    # 4. Advance clock within <= 60s of expiry -> rotates cleanly
    now = 1_700_003_550.0
    rotated = await db_client.get("/api/v1/auth/csrf")
    assert rotated.status_code == 200
    rotated_tok = rotated.json()["csrf_token"]
    assert rotated_tok != auth_tok1
    assert any(
        c.lower().startswith("tuneflow_csrf=") for c in rotated.headers.get_list("set-cookie")
    )


async def test_simultaneous_first_time_bootstrap_race_and_one_time_recovery(
    db_client: httpx.AsyncClient,
) -> None:
    # Two tabs bootstrap simultaneously before any cookies exist in jar.
    r_tab1, r_tab2 = await asyncio.gather(
        db_client.get("/api/v1/auth/csrf"),
        db_client.get("/api/v1/auth/csrf"),
    )
    assert r_tab1.status_code == 200
    assert r_tab2.status_code == 200
    jar_csrf = db_client.cookies.get("tuneflow_csrf")
    assert jar_csrf is not None

    # Identify whichever tab lost the cookie jar race (if distinct, stale header is rejected 403)
    tok1 = r_tab1.json()["csrf_token"]
    tok2 = r_tab2.json()["csrf_token"]
    assert tok1 != tok2
    stale_tok = tok1 if jar_csrf != tok1 else tok2

    rejected = await db_client.post(
        "/api/v1/auth/login",
        headers={"Origin": "http://localhost:5173", "X-CSRF-Token": stale_tok},
        json={"email": "nobody@example.com", "password": "wrong-password-123"},
    )
    assert rejected.status_code == 403
    assert rejected.json()["error"]["code"] == "csrf_invalid"

    # One-time recovery: client calls GET /auth/csrf -> idempotently gets winning jar_csrf
    recovered = await db_client.get("/api/v1/auth/csrf")
    assert recovered.status_code == 200
    assert recovered.json()["csrf_token"] == jar_csrf
    assert recovered.headers.get_list("set-cookie") == []

    retry = await db_client.post(
        "/api/v1/auth/login",
        headers={"Origin": "http://localhost:5173", "X-CSRF-Token": recovered.json()["csrf_token"]},
        json={"email": "nobody@example.com", "password": "wrong-password-123"},
    )
    assert retry.status_code == 401


async def test_csrf_rejection_cases_transitions_and_cross_session_isolation(
    app: FastAPI,
    db_client: httpx.AsyncClient,
) -> None:
    now = 1_700_000_000.0
    app.state.csrf_service = CsrfService(secret="s" * 32, ttl_seconds=3600, clock=lambda: now)

    # Capture anonymous pre-auth token
    pre_resp = await db_client.get("/api/v1/auth/csrf")
    preauth_tok = pre_resp.json()["csrf_token"]
    preauth_nonce = db_client.cookies.get("tuneflow_preauth_nonce")
    assert preauth_nonce is not None

    # Missing header / missing cookie / mismatch / tampered sig -> 403 csrf_invalid
    assert (
        await db_client.post(
            "/api/v1/auth/login",
            headers={"Origin": "http://localhost:5173"},
            json={"email": "a@example.com", "password": "password-12345"},
        )
    ).status_code == 403

    assert (
        await db_client.post(
            "/api/v1/auth/login",
            headers={"Origin": "http://localhost:5173", "X-CSRF-Token": "wrong-token"},
            json={"email": "a@example.com", "password": "password-12345"},
        )
    ).status_code == 403

    # Tampered signature matching header == cookie -> still 403
    tampered = ".".join([*preauth_tok.split(".")[:-1], "f" * 64])
    db_client.cookies.clear()
    db_client.cookies.set("tuneflow_preauth_nonce", preauth_nonce, domain="testserver.local")
    db_client.cookies.set("tuneflow_csrf", tampered, domain="testserver.local")
    tampered_resp = await db_client.post(
        "/api/v1/auth/login",
        headers={"Origin": "http://localhost:5173", "X-CSRF-Token": tampered},
        json={"email": "a@example.com", "password": "password-12345"},
    )
    assert tampered_resp.status_code == 403

    # Missing preauth_nonce cookie -> 403
    db_client.cookies.clear()
    db_client.cookies.set("tuneflow_csrf", preauth_tok, domain="testserver.local")
    assert (
        await db_client.post(
            "/api/v1/auth/login",
            headers={"Origin": "http://localhost:5173", "X-CSRF-Token": preauth_tok},
            json={"email": "a@example.com", "password": "password-12345"},
        )
    ).status_code == 403

    # Restore valid preauth pair & register User A
    db_client.cookies.clear()
    db_client.cookies.set("tuneflow_preauth_nonce", preauth_nonce, domain="testserver.local")
    db_client.cookies.set("tuneflow_csrf", preauth_tok, domain="testserver.local")
    reg_a = await db_client.post(
        "/api/v1/auth/register",
        headers={"Origin": "http://localhost:5173", "X-CSRF-Token": preauth_tok},
        json={
            "email": "usera@example.com",
            "password": "strong-passphrase-1234",
            "display_name": "User A",
        },
    )
    assert reg_a.status_code == 201
    user_a_session = reg_a.cookies.get("tuneflow_session")
    assert user_a_session is not None

    # Pre-auth token is invalidated after registration rotation -> 403
    assert (
        await db_client.patch(
            "/api/v1/users/me",
            headers={"Origin": "http://localhost:5173", "X-CSRF-Token": preauth_tok},
            json={"display_name": "Should Fail"},
        )
    ).status_code == 403

    user_a_csrf = (await db_client.get("/api/v1/auth/csrf")).json()["csrf_token"]

    # Register User B in clean cookie state
    db_client.cookies.clear()
    user_b_csrf = await _register_and_get_csrf(db_client, email="userb@example.com")
    user_b_session = db_client.cookies.get("tuneflow_session")
    assert user_b_session is not None

    # Cross-session CSRF attack: User A's CSRF cookie/header paired with User B's session -> 403
    db_client.cookies.clear()
    db_client.cookies.set("tuneflow_session", user_b_session, domain="testserver.local")
    db_client.cookies.set("tuneflow_csrf", user_a_csrf, domain="testserver.local")
    cross_resp = await db_client.patch(
        "/api/v1/users/me",
        headers={"Origin": "http://localhost:5173", "X-CSRF-Token": user_a_csrf},
        json={"display_name": "Cross Session Hack"},
    )
    assert cross_resp.status_code == 403
    assert cross_resp.json()["error"]["code"] == "csrf_invalid"

    # Re-login rotates session AND invalidates old session CSRF token
    db_client.cookies.clear()
    db_client.cookies.set("tuneflow_session", user_b_session, domain="testserver.local")
    db_client.cookies.set("tuneflow_csrf", user_b_csrf, domain="testserver.local")
    relogin = await db_client.post(
        "/api/v1/auth/login",
        headers={"Origin": "http://localhost:5173", "X-CSRF-Token": user_b_csrf},
        json={"email": "userb@example.com", "password": "strong-passphrase-1234"},
    )
    assert relogin.status_code == 200
    assert (
        await db_client.patch(
            "/api/v1/users/me",
            headers={"Origin": "http://localhost:5173", "X-CSRF-Token": user_b_csrf},
            json={"display_name": "Stale Pre-Rotation"},
        )
    ).status_code == 403

    # Expired CSRF token rejected (403)
    fresh_b_csrf = (await db_client.get("/api/v1/auth/csrf")).json()["csrf_token"]
    now = 1_700_004_000.0
    assert (
        await db_client.patch(
            "/api/v1/users/me",
            headers={"Origin": "http://localhost:5173", "X-CSRF-Token": fresh_b_csrf},
            json={"display_name": "Expired Token"},
        )
    ).status_code == 403

    # Refresh & logout -> old session CSRF rejected on subsequent calls
    now = 1_700_004_010.0
    fresh_b_csrf = (await db_client.get("/api/v1/auth/csrf")).json()["csrf_token"]
    assert (
        await db_client.post(
            "/api/v1/auth/logout",
            headers={"Origin": "http://localhost:5173", "X-CSRF-Token": fresh_b_csrf},
        )
    ).status_code == 204
    db_client.cookies.set("tuneflow_csrf", fresh_b_csrf)
    assert (
        await db_client.patch(
            "/api/v1/users/me",
            headers={"Origin": "http://localhost:5173", "X-CSRF-Token": fresh_b_csrf},
            json={"display_name": "After Logout"},
        )
    ).status_code == 403


async def test_duplicate_security_cookies_rejected_before_dict_parsing(
    db_client: httpx.AsyncClient,
) -> None:
    csrf_tok = await _register_and_get_csrf(db_client, email="dupcookie@example.com")
    sess_tok = db_client.cookies.get("tuneflow_session")
    assert sess_tok is not None

    # Duplicate tuneflow_csrf -> 403 on PATCH /users/me and GET /auth/csrf
    dup_csrf_patch = await db_client.patch(
        "/api/v1/users/me",
        headers={
            "Origin": "http://localhost:5173",
            "X-CSRF-Token": csrf_tok,
            "Cookie": f"tuneflow_session={sess_tok}; tuneflow_csrf={csrf_tok}; tuneflow_csrf=evil",
        },
        json={"display_name": "Duplicate"},
    )
    assert dup_csrf_patch.status_code == 403
    assert dup_csrf_patch.json()["error"]["code"] == "csrf_invalid"

    dup_csrf_get = await db_client.get(
        "/api/v1/auth/csrf",
        headers={"Cookie": f"tuneflow_csrf={csrf_tok}; tuneflow_csrf=other"},
    )
    assert dup_csrf_get.status_code == 403

    # Duplicate tuneflow_preauth_nonce -> 403
    dup_nonce = await db_client.post(
        "/api/v1/auth/login",
        headers={
            "Origin": "http://localhost:5173",
            "X-CSRF-Token": csrf_tok,
            "Cookie": (
                f"tuneflow_preauth_nonce=n1; tuneflow_preauth_nonce=n2; tuneflow_csrf={csrf_tok}"
            ),
        },
        json={"email": "dupcookie@example.com", "password": "strong-passphrase-1234"},
    )
    assert dup_nonce.status_code == 403

    # Duplicate tuneflow_session -> 401 on /auth/me and 403 on require_csrf
    dup_sess_me = await db_client.get(
        "/api/v1/auth/me",
        headers={"Cookie": f"tuneflow_session={sess_tok}; tuneflow_session=shadowed"},
    )
    assert dup_sess_me.status_code == 401

    dup_sess_patch = await db_client.patch(
        "/api/v1/users/me",
        headers={
            "Origin": "http://localhost:5173",
            "X-CSRF-Token": csrf_tok,
            "Cookie": (
                f"tuneflow_session={sess_tok}; tuneflow_session=shadow; tuneflow_csrf={csrf_tok}"
            ),
        },
        json={"display_name": "Shadow"},
    )
    assert dup_sess_patch.status_code == 403


async def test_origin_referer_ordering_never_reaches_argon2_on_rejections(
    app: FastAPI,
    db_client: httpx.AsyncClient,
) -> None:
    argon2_calls = 0

    class CountingPasswordService(Argon2PasswordService):
        def _hash_sync(self, password: str) -> str:
            nonlocal argon2_calls
            argon2_calls += 1
            return super()._hash_sync(password)

        def _dummy_verify_sync(self, password: str) -> bool:
            nonlocal argon2_calls
            argon2_calls += 1
            return False

    app.state.password_service = CountingPasswordService()
    csrf_tok = (await db_client.get("/api/v1/auth/csrf")).json()["csrf_token"]

    # 1. Invalid Origin rejects with 403 BEFORE schema (422) and BEFORE CSRF and Argon2id
    bad_origin = await db_client.post(
        "/api/v1/auth/register",
        headers={
            "Origin": "https://evil.example.com",
            "Referer": "http://localhost:5173/register",  # must NOT fallback when Origin is invalid
        },
        content=b"{bad",
    )
    assert bad_origin.status_code == 403
    assert bad_origin.json()["error"]["code"] == "origin_not_allowed"

    # 2. Origin: null and empty Origin rejected even with valid CSRF
    for origin_val in ["null", "", "http://localhost:5173/extra"]:
        resp = await db_client.post(
            "/api/v1/auth/login",
            headers={"Origin": origin_val, "X-CSRF-Token": csrf_tok},
            json={"email": "a@example.com", "password": "password-12345"},
        )
        assert resp.status_code == 403
        assert resp.json()["error"]["code"] == "origin_not_allowed"

    # 3. Missing Origin falls back strictly to Referer
    bad_ref = await db_client.post(
        "/api/v1/auth/login",
        headers={"Referer": "https://evil.example.com/phish", "X-CSRF-Token": csrf_tok},
        json={"email": "a@example.com", "password": "password-12345"},
    )
    assert bad_ref.status_code == 403
    assert bad_ref.json()["error"]["code"] == "origin_not_allowed"

    # 4. Missing CSRF rejects with 403 BEFORE schema (422) and BEFORE Argon2id
    bad_csrf = await db_client.post(
        "/api/v1/auth/register",
        headers={"Origin": "http://localhost:5173"},
        content=b"{bad",
    )
    assert bad_csrf.status_code == 403
    assert bad_csrf.json()["error"]["code"] == "csrf_invalid"
    assert argon2_calls == 0

    # 5. Valid Referer (when Origin absent) + valid CSRF proceeds cleanly to AuthService
    good_ref = await db_client.post(
        "/api/v1/auth/login",
        headers={"Referer": "http://localhost:5173/login", "X-CSRF-Token": csrf_tok},
        json={"email": "missing@example.com", "password": "password-12345"},
    )
    assert good_ref.status_code == 401
    assert argon2_calls == 1


async def test_cors_preflight_exact_origin_and_exposed_retry_after(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("FRONTEND_ORIGIN", "http://app.localhost:5173")
    get_settings.cache_clear()

    try:
        from app.main import create_app

        cors_app = create_app()
        transport = httpx.ASGITransport(app=cors_app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://api.localhost:8000"
        ) as c:
            # Allowed separate-subdomain origin preflight succeeds without CSRF dependencies
            ok_pre = await c.options(
                "/api/v1/auth/login",
                headers={
                    "Origin": "http://app.localhost:5173",
                    "Access-Control-Request-Method": "POST",
                    "Access-Control-Request-Headers": "Content-Type, X-CSRF-Token",
                },
            )
            assert ok_pre.status_code == 200
            assert ok_pre.headers.get("access-control-allow-origin") == "http://app.localhost:5173"
            assert ok_pre.headers.get("access-control-allow-credentials") == "true"
            assert "x-csrf-token" in ok_pre.headers.get("access-control-allow-headers", "").lower()

            # Exposed headers on actual cross-origin request include Retry-After
            csrf_get = await c.get(
                "/api/v1/auth/csrf",
                headers={"Origin": "http://app.localhost:5173"},
            )
            assert csrf_get.status_code == 200
            exposed = csrf_get.headers.get("access-control-expose-headers", "").lower()
            assert "retry-after" in exposed
            assert "content-range" in exposed

            # Untrusted origin gets NO Access-Control-Allow-Origin
            bad_pre = await c.options(
                "/api/v1/auth/login",
                headers={
                    "Origin": "https://evil.example.com",
                    "Access-Control-Request-Method": "POST",
                },
            )
            assert "access-control-allow-origin" not in bad_pre.headers
    finally:
        get_settings.cache_clear()
