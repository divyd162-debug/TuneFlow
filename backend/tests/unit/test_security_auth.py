import asyncio
import threading
import time
import uuid

import argon2
import pytest

from app.core.config import Settings
from app.core.errors import AppError
from app.core.security import (
    Argon2PasswordService,
    CsrfService,
    generate_session_token,
    hash_session_token,
    normalize_email,
    normalize_origin,
)
from app.models.user import User
from app.modules.auth.dependencies import require_admin


def _fast_hasher() -> argon2.PasswordHasher:
    return argon2.PasswordHasher(
        time_cost=1,
        memory_cost=19456,
        parallelism=1,
        hash_len=32,
        salt_len=16,
        type=argon2.Type.ID,
    )


def test_session_token_entropy_and_sha256_hash() -> None:
    t1 = generate_session_token()
    t2 = generate_session_token()
    assert t1 != t2
    # 32 random bytes base64url-encoded without padding is 43 characters (256 bits)
    assert len(t1) >= 43
    h1 = hash_session_token(t1)
    assert len(h1) == 64
    assert h1 != t1
    assert hash_session_token(t1) == h1


def test_normalize_email_strips_and_lowercases() -> None:
    assert normalize_email("  Alice.Bob+1@Example.COM \t") == "alice.bob+1@example.com"


async def test_argon2_hash_verify_preserves_whitespace_and_case_verbatim() -> None:
    svc = Argon2PasswordService(hasher=_fast_hasher())
    secret_with_spaces = "  Correct Horse  Battery\tStaple  "
    hashed = await svc.hash_password(secret_with_spaces)
    assert hashed.startswith("$argon2id$")

    assert await svc.verify_password(hashed, secret_with_spaces) is True
    assert await svc.verify_password(hashed, secret_with_spaces.strip()) is False
    assert await svc.verify_password(hashed, secret_with_spaces.lower()) is False
    assert await svc.verify_password(hashed, "wrong-password-123") is False
    assert await svc.verify_password("not-a-valid-argon2-hash", secret_with_spaces) is False


async def test_argon2_check_needs_rehash_detects_parameter_upgrade() -> None:
    old_svc = Argon2PasswordService(
        hasher=argon2.PasswordHasher(
            time_cost=2,
            memory_cost=19456,
            parallelism=1,
            type=argon2.Type.ID,
        )
    )
    new_svc = Argon2PasswordService(
        hasher=argon2.PasswordHasher(
            time_cost=3,
            memory_cost=19456,
            parallelism=1,
            type=argon2.Type.ID,
        )
    )
    old_hash = await old_svc.hash_password("strong-passphrase-here")
    assert new_svc.check_needs_rehash(old_hash) is True
    new_hash = await new_svc.hash_password("strong-passphrase-here")
    assert new_svc.check_needs_rehash(new_hash) is False


async def test_argon2_saturation_returns_503_with_retry_after() -> None:
    started = threading.Event()
    release = threading.Event()

    class BlockingHasher:
        def hash(self, password: str) -> str:
            started.set()
            release.wait(timeout=2.0)
            return "$argon2id$fake"

        def verify(self, password_hash: str, password: str) -> bool:
            return True

        def check_needs_rehash(self, password_hash: str) -> bool:
            return False

    svc = Argon2PasswordService(
        max_concurrency=1,
        acquire_timeout_seconds=0.05,
        execution_timeout_seconds=2.0,
        hasher=BlockingHasher(),  # type: ignore[arg-type]
    )

    t1 = asyncio.create_task(svc.hash_password("first-caller-password"))
    assert await asyncio.to_thread(started.wait, 1.0) is True

    with pytest.raises(AppError) as exc_info:
        await svc.hash_password("second-caller-password")

    assert exc_info.value.status_code == 503
    assert exc_info.value.code == "auth_service_busy"
    assert exc_info.value.headers == {"Retry-After": "1"}

    release.set()
    assert await t1 == "$argon2id$fake"


async def test_argon2_cancelled_request_keeps_permit_reserved_until_thread_completes() -> None:
    started = threading.Event()
    release = threading.Event()
    calls = 0

    class BlockingThenFastHasher:
        def hash(self, password: str) -> str:
            nonlocal calls
            calls += 1
            if calls == 1:
                started.set()
                release.wait(timeout=2.0)
                return "$argon2id$first"
            return "$argon2id$subsequent"

        def verify(self, password_hash: str, password: str) -> bool:
            return True

        def check_needs_rehash(self, password_hash: str) -> bool:
            return False

    svc = Argon2PasswordService(
        max_concurrency=1,
        acquire_timeout_seconds=0.05,
        execution_timeout_seconds=2.0,
        hasher=BlockingThenFastHasher(),  # type: ignore[arg-type]
    )

    # Start task1 and wait until the worker thread has actually entered BlockingThenFastHasher.hash
    task1 = asyncio.create_task(svc.hash_password("password-one-1234"))
    assert await asyncio.to_thread(started.wait, 1.0) is True
    assert svc.active_workers == 1

    # Cancel the awaiting coroutine while the underlying thread continues running
    task1.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task1
    assert svc.active_workers == 1

    # While thread 1 is still running, a competing caller MUST NOT bypass max_concurrency=1
    with pytest.raises(AppError) as exc_info:
        await svc.hash_password("password-two-1234")
    assert exc_info.value.status_code == 503
    assert exc_info.value.code == "auth_service_busy"
    assert svc.active_workers == 1

    # Let thread 1 exit cleanly; the permit must now be released for caller 3
    release.set()
    await asyncio.sleep(0.05)
    assert svc.active_workers == 0
    assert await svc.hash_password("password-three-1234") == "$argon2id$subsequent"
    assert svc.active_workers == 0


async def test_argon2_execution_timeout_keeps_permit_reserved_until_thread_completes() -> None:
    started = threading.Event()
    release = threading.Event()
    calls = 0

    class SlowHasher:
        def hash(self, password: str) -> str:
            nonlocal calls
            calls += 1
            if calls == 1:
                started.set()
                release.wait(timeout=2.0)
                return "$argon2id$slow"
            return "$argon2id$fast"

        def verify(self, password_hash: str, password: str) -> bool:
            return True

        def check_needs_rehash(self, password_hash: str) -> bool:
            return False

    svc = Argon2PasswordService(
        max_concurrency=1,
        acquire_timeout_seconds=0.04,
        execution_timeout_seconds=0.04,
        hasher=SlowHasher(),  # type: ignore[arg-type]
    )

    with pytest.raises(AppError) as exc_timeout:
        await svc.hash_password("slow-password-1234")
    assert exc_timeout.value.status_code == 503
    assert started.is_set()
    assert svc.active_workers == 1

    # Thread 1 is still executing; slot must remain occupied
    with pytest.raises(AppError) as exc_busy:
        await svc.hash_password("competing-password-1234")
    assert exc_busy.value.status_code == 503
    assert svc.active_workers == 1

    release.set()
    await asyncio.sleep(0.05)
    assert svc.active_workers == 0
    assert await svc.hash_password("recovered-password-1234") == "$argon2id$fast"
    assert svc.active_workers == 0


async def test_argon2_executor_shutdown_and_worker_exception_release_permit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    svc = Argon2PasswordService(
        max_concurrency=1,
        acquire_timeout_seconds=0.05,
        execution_timeout_seconds=1.0,
        hasher=_fast_hasher(),
    )
    loop = asyncio.get_running_loop()

    # 1. Executor shutdown / scheduling RuntimeError -> 503 and permit restored
    def _fail_schedule(*_args: object, **_kwargs: object) -> object:
        raise RuntimeError("cannot schedule new futures after shutdown")

    monkeypatch.setattr(loop, "run_in_executor", _fail_schedule)
    with pytest.raises(AppError) as exc_info:
        await svc.hash_password("shutdown-password-1234")
    assert exc_info.value.status_code == 503
    assert exc_info.value.code == "auth_service_busy"
    assert svc.active_workers == 0

    # Restore real executor and confirm permit was NOT leaked
    monkeypatch.undo()
    hashed = await svc.hash_password("recovered-after-shutdown-123")
    assert hashed.startswith("$argon2id$")
    assert svc.active_workers == 0

    # 2. Worker exception releases permit cleanly
    class FailingHasher:
        def hash(self, password: str) -> str:
            raise OSError("simulated argon2 failure")

        def verify(self, password_hash: str, password: str) -> bool:
            return True

        def check_needs_rehash(self, password_hash: str) -> bool:
            return False

    err_svc = Argon2PasswordService(
        max_concurrency=1,
        acquire_timeout_seconds=0.05,
        execution_timeout_seconds=1.0,
        hasher=FailingHasher(),  # type: ignore[arg-type]
    )
    with pytest.raises(OSError, match="simulated argon2 failure"):
        await err_svc.hash_password("failing-password-1234")
    assert err_svc.active_workers == 0
    sem = err_svc._get_semaphore(loop)
    assert sem.locked() is False


async def test_argon2_runs_off_event_loop() -> None:
    main_thread = threading.get_ident()
    worker_threads: list[int] = []

    class ThreadCheckHasher:
        def hash(self, password: str) -> str:
            worker_threads.append(threading.get_ident())
            time.sleep(0.01)
            return "$argon2id$ok"

        def verify(self, password_hash: str, password: str) -> bool:
            return True

        def check_needs_rehash(self, password_hash: str) -> bool:
            return False

    svc = Argon2PasswordService(hasher=ThreadCheckHasher())  # type: ignore[arg-type]
    result = await svc.hash_password("off-loop-password-123")
    assert result == "$argon2id$ok"
    assert len(worker_threads) == 1
    assert worker_threads[0] != main_thread


def test_settings_production_cookie_and_argon2_validation() -> None:
    valid_secret = "a" * 32
    valid_csrf = "b" * 32
    valid_rl_secret = "c" * 32

    with pytest.raises(ValueError, match="SESSION_COOKIE_SECURE"):
        Settings(
            app_env="production",
            media_signing_secret=valid_secret,
            csrf_secret=valid_csrf,
            rate_limit_key_secret=valid_rl_secret,
            frontend_origin="https://app.tuneflow.app",
            session_cookie_secure=False,
        )

    with pytest.raises(ValueError, match="https:// in production"):
        Settings(
            app_env="production",
            media_signing_secret=valid_secret,
            csrf_secret=valid_csrf,
            rate_limit_key_secret=valid_rl_secret,
            frontend_origin="http://app.tuneflow.app",
        )

    for bad_origin in [
        "*",
        "null",
        "https://app.tuneflow.app/",
        "https://app.tuneflow.app/path",
        "ftp://app.tuneflow.app",
    ]:
        with pytest.raises(ValueError, match="FRONTEND_ORIGIN"):
            Settings(frontend_origin=bad_origin)

    with pytest.raises(ValueError, match="CSRF_SECRET"):
        Settings(
            app_env="production",
            media_signing_secret=valid_secret,
            csrf_secret="replace_with_random_32_byte_hex_secret",
            rate_limit_key_secret=valid_rl_secret,
            frontend_origin="https://app.tuneflow.app",
        )

    with pytest.raises(ValueError, match="RATE_LIMIT_KEY_SECRET"):
        Settings(
            app_env="production",
            media_signing_secret=valid_secret,
            csrf_secret=valid_csrf,
            rate_limit_key_secret="short",
            frontend_origin="https://app.tuneflow.app",
        )

    with pytest.raises(ValueError, match="RATE_LIMIT_KEY_SECRET must differ"):
        Settings(
            app_env="production",
            media_signing_secret=valid_secret,
            csrf_secret=valid_csrf,
            rate_limit_key_secret=valid_csrf,
            frontend_origin="https://app.tuneflow.app",
        )

    with pytest.raises(ValueError, match="RATE_LIMIT_MAX_TOTAL_BUCKETS"):
        Settings(rate_limit_max_total_buckets=10)

    with pytest.raises(ValueError, match="distinct"):
        Settings(csrf_cookie_name="tuneflow_session")

    with pytest.raises(ValueError, match="ARGON2_MEMORY_COST"):
        Settings(argon2_memory_cost=1024)

    prod_default_settings = Settings(
        app_env="production",
        media_signing_secret=valid_secret,
        csrf_secret=valid_csrf,
        rate_limit_key_secret=valid_rl_secret,
        frontend_origin="HTTPS://APP.TuneFlow.app",
    )
    assert prod_default_settings.session_cookie_secure is True
    assert prod_default_settings.frontend_origin == "https://app.tuneflow.app"

    prod_settings = Settings(
        app_env="production",
        media_signing_secret=valid_secret,
        csrf_secret=valid_csrf,
        rate_limit_key_secret=valid_rl_secret,
        frontend_origin="https://app.tuneflow.app",
        session_cookie_secure=True,
    )
    assert prod_settings.session_cookie_secure is True


async def test_require_admin_dependency_unit() -> None:
    listener = User(
        id=uuid.uuid4(),
        email="listener@example.com",
        password_hash="hash",
        display_name="Listener",
        role="listener",
        is_active=True,
    )
    admin = User(
        id=uuid.uuid4(),
        email="admin@example.com",
        password_hash="hash",
        display_name="Admin",
        role="admin",
        is_active=True,
    )

    with pytest.raises(AppError) as exc_info:
        await require_admin(listener)
    assert exc_info.value.status_code == 403
    assert exc_info.value.code == "forbidden"

    assert await require_admin(admin) is admin


def test_normalize_origin_rules() -> None:
    assert normalize_origin("https://APP.TuneFlow.app") == "https://app.tuneflow.app"
    assert normalize_origin("http://app.localhost:5173") == "http://app.localhost:5173"
    assert normalize_origin("null") == "null"
    assert normalize_origin("NULL") == "null"
    assert normalize_origin("") == "null"
    assert normalize_origin("https://app.tuneflow.app/path") == "invalid"
    assert normalize_origin("https://user:pass@app.tuneflow.app") == "invalid"
    assert normalize_origin("ftp://app.tuneflow.app") == "invalid"
    assert (
        normalize_origin("https://app.tuneflow.app/login?next=/account", allow_path=True)
        == "https://app.tuneflow.app"
    )


def test_csrf_service_signing_expiry_and_context_binding() -> None:
    now = 1_700_000_000.0
    csrf = CsrfService(secret="s" * 32, ttl_seconds=3600, clock=lambda: now)

    nonce = csrf.generate_preauth_nonce()
    assert csrf.is_valid_preauth_nonce(nonce) is True
    assert csrf.is_valid_preauth_nonce("short") is False

    preauth_tok = csrf.mint_preauth_token(nonce)
    sess_tok = csrf.mint_session_token("sess-1")
    assert csrf.verify_token(preauth_tok, expected_ctx_type="p", context_id=nonce) is True
    assert csrf.verify_token(sess_tok, expected_ctx_type="s", context_id="sess-1") is True

    # Context / cross-session / tampering checks
    assert csrf.verify_token(preauth_tok, expected_ctx_type="s", context_id="sess-1") is False
    assert csrf.verify_token(sess_tok, expected_ctx_type="p", context_id=nonce) is False
    assert csrf.verify_token(sess_tok, expected_ctx_type="s", context_id="sess-2") is False

    parts = sess_tok.split(".")
    tampered_sig = ".".join([*parts[:-1], "0" * 64])
    assert csrf.verify_token(tampered_sig, expected_ctx_type="s", context_id="sess-1") is False

    # Near-expiry buffer and deterministic expiration without sleeps
    now = 1_700_003_550.0
    assert (
        csrf.verify_token(
            sess_tok, expected_ctx_type="s", context_id="sess-1", min_remaining_seconds=60
        )
        is False
    )
    assert csrf.verify_token(sess_tok, expected_ctx_type="s", context_id="sess-1") is True

    now = 1_700_003_600.0
    assert csrf.verify_token(sess_tok, expected_ctx_type="s", context_id="sess-1") is False
