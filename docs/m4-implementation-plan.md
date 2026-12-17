# TuneFlow — Milestone M4 Implementation Plan: Authentication, Sessions & Security Controls

**Milestone:** M4 — Authentication, Sessions & Security Controls
**Baseline:** Branch `main` @ `15a12e25b500b371a059f2ebbaee4727271231f6`
**Status:** Complete (Executed as `M4.1` & `M4.2.1`–`M4.2.4`; Release Notes: [releases/m4.md](releases/m4.md))
**Architecture Spec:** [m4-architecture.md](m4-architecture.md)
**M4.2 Execution Plan:** [m4.2-implementation-plan.md](m4.2-implementation-plan.md)
**M4.1 Benchmark Report:** [m4.1-benchmark-report.md](m4.1-benchmark-report.md)
**References:**
- [Implementation Roadmap](implementation-roadmap.md)
- [Architecture Decisions (ADRs)](architecture-decisions.md)
- [Risk Register](risk-register.md)
- [Technical Blueprint](TuneFlow_Technical_Blueprint.md)

---

## 1. Repository Inspection Baseline (`7be8c1a8b5407abe1373eb959db4833ecd88a31a`)

Verified directly against the TuneFlow repository:

1. **Git State:**
   - Branch: `main` tracking `origin/main`, clean working tree (`nothing to commit`).
   - Latest commit: `7be8c1a8b5407abe1373eb959db4833ecd88a31a`.
2. **Existing `User` Model (`backend/app/models/user.py`):**
   - Table `users` already exists (created in `0001_initial_catalog.py`) with **all 8 requested fields**:
     - `id`: `UUID(as_uuid=True)`, PK, default `uuid.uuid4`
     - `email`: `String(255)`, `nullable=False`, `unique=True` (`uq_users_email`)
     - `password_hash`: `Text`, `nullable=False`
     - `display_name`: `String(100)`, `nullable=False`
     - `role`: `String(20)`, `nullable=False`, `server_default="listener"`, `CheckConstraint("role IN ('listener', 'admin')", name="role_valid")`
     - `is_active`: `Boolean`, `nullable=False`, `server_default="true"`
     - `created_at`: `DateTime(timezone=True)`, `nullable=False`, `server_default=func.now()`
     - `updated_at`: `DateTime(timezone=True)`, `nullable=False`, `server_default=func.now()`, `onupdate=func.now()`
   - Relationship: `sessions: Mapped[list["Session"]]` (`cascade="all, delete-orphan"`, `lazy="raise"`).
   - **Gap found:** `uq_users_email` is case-sensitive in PostgreSQL, and there is no DB-level `CHECK` constraint enforcing lowercased/trimmed `email` or non-whitespace `display_name`.
3. **Existing `Session` Model (`backend/app/models/session.py`):**
   - Table `sessions` already exists (created in `0001_initial_catalog.py`) with **all 7 requested fields**:
     - `id`: `UUID(as_uuid=True)`, PK, default `uuid.uuid4`
     - `user_id`: `UUID(as_uuid=True)`, `ForeignKey("users.id", ondelete="CASCADE")`, `nullable=False`
     - `token_hash`: `CHAR(64)`, `nullable=False`, `unique=True` (`uq_sessions_token_hash`)
     - `created_at`: `DateTime(timezone=True)`, `nullable=False`, `server_default=func.now()`
     - `expires_at`: `DateTime(timezone=True)`, `nullable=False`
     - `last_seen_at`: `DateTime(timezone=True)`, `nullable=False`, `server_default=func.now()`
     - `revoked_at`: `DateTime(timezone=True)`, `nullable=True`
   - Indexes: `ix_sessions_user_id` (`user_id`), `ix_sessions_expires_at` (`expires_at`), plus unique index from `uq_sessions_token_hash`.
   - Relationship: `user: Mapped["User"]` (`lazy="raise"`).
4. **Migrations (`backend/alembic/versions/`):**
   - `0001_initial_catalog.py` (`revision = "0001"`, `down_revision = None`) creates `users`, `sessions`, and catalog tables.
   - `0002_search_vectors.py` (`revision = "0002"`, `down_revision = "0001"`) adds `search_vector` columns, GIN indexes, and `text_pattern_ops` prefix indexes.
   - `backend/alembic/env.py` imports `app.models` and uses `Base.metadata` (`NAMING_CONVENTION` in `core/database.py`).
5. **Configuration & Dependencies (`backend/app/core/config.py`, `.env.example`, `backend/pyproject.toml`):**
   - `.env.example` already defines `SESSION_COOKIE_NAME=tuneflow_session`, `SESSION_TTL_HOURS=168`, `SESSION_COOKIE_SECURE=false`, `CSRF_SECRET=replace_with_random_32_byte_hex_secret`, and `PASSWORD_HASHER=argon2`.
   - **Gap found:** `backend/app/core/config.py` (`Settings`) does **not** yet declare any of those 5 auth/CSRF fields (nor CSRF cookie name, pre-auth nonce cookie name, auth rate limits, or `last_seen_at` throttle interval).
   - **Gap found:** `backend/pyproject.toml` does **not** yet include `argon2-cffi`.
6. **API, Middleware, Errors & Rate Limiter (`backend/app/main.py`, `api/v1/router.py`, `core/errors.py`, `core/rate_limit.py`, `modules/playback/router.py`):**
   - `CORSMiddleware` is already configured in `main.py` with `allow_origins=[settings.frontend_origin]`, `allow_credentials=True`, `allow_methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]`, `allow_headers=["Content-Type", "X-CSRF-Token", "X-Request-ID"]`, `expose_headers=["Content-Range", "Accept-Ranges", "Content-Length"]`.
   - `core/errors.py` defines `AppError(status_code, code, message)` and `build_error_response(...)` yielding `{"error": {"code", "message", "request_id"}}`.
   - `core/rate_limit.py` already provides `SlidingWindowRateLimiter`, `resolve_client_ip`, and `build_rate_limit_response`.
   - `modules/playback/router.py` already implements `_normalize_origin` and `_validate_origin_and_referer`, which should be extracted to `core/security.py` and shared across M2 playback and M4 CSRF.
   - `api_v1_router` mounts `health`, `catalog`, `media`, `playback`, and `search` routers under `/api/v1`.
7. **Frontend (`frontend/src/shared/api/client.ts`, `app/App.tsx`, `app/AppShell.tsx`, `app/routes.tsx`):**
   - `client.ts` already passes `credentials: "include"` and throws `ApiClientError(status, code, message, requestId)`.
   - **Gaps found:** `client.ts` only has `apiGet` and `apiPost`; `parseResponse` calls `response.json()` unconditionally (fails on `204 No Content`); no `apiPatch`/`apiPut`/`apiDelete`; no CSRF token bootstrap or `X-CSRF-Token` header injection.
   - `App.tsx` configures `QueryClient` (`retry: 1`, `refetchOnWindowFocus: false`).
   - `AppShell.tsx` mounts `<PlayerBar />` in `<footer>` outside `<Outlet />`, has desktop sidebar links (`/`, `/search`, `/library`) and mobile header (`/`, `/search`), and currently has no auth UI.
   - `routes.tsx` renders `/library` as `<PlaceholderRoute title="Your Library" />` and has no `/login`, `/register`, or `ProtectedRoute`.
8. **CI & Tests (`.github/workflows/ci.yml`, `backend/tests/conftest.py`, `frontend/e2e/`):**
   - Backend CI runs `ruff check .`, `ruff format --check .`, `mypy app` (`strict = true`), and `pytest` against PostgreSQL 16 (`tuneflow_test`).
   - `conftest.py` enforces `DATABASE_URL` ends with `_test` and recreates schema via `Base.metadata` for DB tests; `test_migrations.py` tests `alembic` `upgrade("head") -> downgrade("base") -> upgrade("head")` directly against PostgreSQL 16.
   - Frontend CI runs `tsc --noEmit`, `eslint .`, `vitest run`, `vite build`, and Playwright E2E (`uvicorn --workers 1` + `vite preview`).

---

## 2. Database Migration Strategy (`0003_auth_constraints.py`)

### 2.1 Compatibility Assessment
The existing `users` and `sessions` tables from `0001_initial_catalog.py` already contain every column, foreign key, and session index required for M4 (`users.id`, `email`, `password_hash`, `display_name`, `role`, `is_active`, `created_at`, `updated_at`; `sessions.id`, `user_id`, `token_hash`, `created_at`, `expires_at`, `last_seen_at`, `revoked_at`, `ix_sessions_user_id`, `ix_sessions_expires_at`, `uq_sessions_token_hash`). **Do not recreate `users` or `sessions`.**

### 2.2 Proposed Incremental Migration (`0003_auth_constraints.py`)
Create `backend/alembic/versions/0003_auth_constraints.py` (`revision = "0003"`, `down_revision = "0002"`) and update `backend/app/models/user.py` to match (`alembic check` clean):

- **Design Choice — Retain `uq_users_email` + Canonical `CHECK` (Avoid Redundant Unique Index):**
  - `0001_initial_catalog.py` already defines `uq_users_email` (`UNIQUE (email)`), backed by a PostgreSQL unique B-tree index.
  - Adding `ck_users_email_normalized` guarantees that every persisted `email` is strictly canonical (`email = lower(btrim(email))`, non-empty, contains `@` after index 1, no whitespace). Because non-canonical emails can never enter the table, the existing `uq_users_email` unique constraint enforces case-insensitive uniqueness without creating a second redundant unique B-tree index (`ix_users_email_lower`), avoiding extra write overhead and storage while keeping `User.email` (`unique=True`) in `backend/app/models/user.py` aligned with Alembic.
- **Accepted Email Validation Policy (Implemented & Verified in M4.1 across 44-Case Corpus):**
  - Application (`NormalizedEmail` in `modules/auth/schemas.py` + `validate_canonical_email` in `core/security.py`), frozen migration `0003` preflight, and Database (`ck_users_email_normalized` in `0003_auth_constraints.py` + `models/user.py`) enforce exact parity: ASCII-only, trimmed (`btrim`), lowercase, `3..254` total chars, local part `1..64` (dot-atom, no quotes or consecutive/leading/trailing dots), domain `1..253` (LDH labels `1..63`, TLD >= 2 letters or `xn--...`), and rejection of RFC 2606/6761 reserved TLDs (`arpa|invalid|local|localhost|onion|test`).
- **`upgrade()` Execution Order (Lock -> Preflight -> Normalize -> Constrain, inside one PostgreSQL DDL transaction):**
  1. **Prevent concurrent writes between preflight and constraint creation:**
     ```sql
     SET LOCAL lock_timeout = '5s';
     LOCK TABLE users IN SHARE ROW EXCLUSIVE MODE;
     ```
     Executing within Alembic's single PostgreSQL transaction (`context.begin_transaction()`), `SHARE ROW EXCLUSIVE MODE` blocks concurrent `INSERT`/`UPDATE`/`DELETE` mutations on `users` from the moment preflight begins until `ALTER TABLE` completes (while `lock_timeout` prevents indefinite queueing behind long-running queries).
  2. **Preflight 1 — Blank or malformed existing emails:**
     ```sql
     SELECT id FROM users
     WHERE email IS NULL
        OR length(btrim(email)) NOT BETWEEN 3 AND 255
        OR btrim(email) !~ '^[^[:space:]@]+@[^[:space:]@.]+(\.[^[:space:]@.]+)+$'
     ORDER BY created_at, id;
     ```
     If any rows match, abort immediately (`RuntimeError`) with the count and offending `users.id` UUIDs (no email PII logged) and remediation guidance.
  3. **Preflight 2 — Case-insensitive / whitespace collisions after `lower(btrim(email))`:**
     ```sql
     SELECT lower(btrim(email)) AS normalized_email,
            count(*) AS duplicate_count,
            array_agg(id ORDER BY created_at, id) AS user_ids
     FROM users
     GROUP BY lower(btrim(email))
     HAVING count(*) > 1;
     ```
     If any collision group exists, abort immediately (`RuntimeError`) reporting the collision count and colliding `users.id` UUID arrays so an operator resolves duplicates manually before re-running (never silently deleting or renaming accounts).
  4. **Preflight 3 — Blank legacy display names:**
     ```sql
     SELECT id FROM users
     WHERE display_name IS NULL OR length(btrim(display_name)) = 0
     ORDER BY created_at, id;
     ```
     If any rows match, abort immediately (`RuntimeError`) with offending `users.id` UUIDs so an operator populates valid display names before constraining.
  5. **Normalize only after all preflight checks succeed:**
     ```sql
     UPDATE users
     SET email = lower(btrim(email)),
         display_name = btrim(display_name)
     WHERE email <> lower(btrim(email))
        OR display_name <> btrim(display_name);
     ```
  6. **Add canonical `CHECK` constraints (retaining `uq_users_email`):**
     - `ck_users_email_normalized`: `email = lower(btrim(email)) AND length(email) BETWEEN 3 AND 255 AND email ~ '^[^[:space:]@]+@[^[:space:]@.]+(\.[^[:space:]@.]+)+$'`
     - `ck_users_display_name_nonempty`: `length(btrim(display_name)) > 0`
- **SQLAlchemy Metadata Agreement (`backend/app/models/user.py`):**
  - Keep `email: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)` (preserving `uq_users_email`).
  - Add matching `CheckConstraint(..., name="email_normalized")` and `CheckConstraint("length(btrim(display_name)) > 0", name="display_name_nonempty")` to `User.__table_args__` (generating `ck_users_email_normalized` and `ck_users_display_name_nonempty` via `NAMING_CONVENTION` in `core/database.py`), verified via `alembic check`.
- **`downgrade()`:**
  1. Drop constraints `ck_users_display_name_nonempty` and `ck_users_email_normalized` (leaving `uq_users_email` intact as in `0001`).
- **Upgrade Verification:**
  - Upgrade from empty database: `base -> 0001 -> 0002 -> 0003`.
  - Upgrade from existing M3 database: `0002 -> 0003` (including existing user rows, collision abort test, and blank legacy value abort test).
  - Clean downgrade: `0003 -> 0002 -> 0001 -> base` and re-upgrade to `head`.
- **Future M5 Note:** When M5 is planned/implemented, its migration (`library_playlists_history`) will use `revision = "0004"`, `down_revision = "0003"`.

---

## 3. Configuration Additions (`backend/app/core/config.py`)

Add M4 settings to `Settings` (preserving all existing M0–M3 settings and `.env.example` names):

| Env Variable | Default | Production Requirement / Validation |
|---|---|---|
| `SESSION_COOKIE_NAME` | `"tuneflow_session"` | Non-empty string |
| `SESSION_TTL_HOURS` | `168` (7 days) | `> 0` |
| `SESSION_COOKIE_SECURE` | `False` | **Must be `True` when `APP_ENV == "production"`** (fail fast on startup) |
| `SESSION_LAST_SEEN_UPDATE_INTERVAL_SECONDS` | `300` (5 min) | `>= 0` |
| `CSRF_COOKIE_NAME` | `"tuneflow_csrf"` | Non-empty string |
| `PREAUTH_NONCE_COOKIE_NAME` | `"tuneflow_preauth_nonce"` | Non-empty string |
| `CSRF_SECRET` | `""` | In `production`: `>= 32` UTF-8 bytes and **not** `"replace_with_random_32_byte_hex_secret"`. In `development`/`test`: ephemeral random secret generated if unset. |
| `CSRF_TOKEN_TTL_SECONDS` | `3600` (1 hour) | `> 0` |
| `RATE_LIMIT_KEY_SECRET` | `""` | Dedicated HMAC secret for email rate-limit keys (**never reuse `CSRF_SECRET`**). In `production`: `>= 32` UTF-8 bytes, non-placeholder, and `!= CSRF_SECRET`. Ephemeral in dev/test if unset. |
| `PASSWORD_HASHER` | `"argon2"` | `Literal["argon2"]` |
| `ARGON2_MAX_CONCURRENCY` | `4` | `> 0` (per-process Argon2id permit limit; total cluster RAM = `workers * replicas * ARGON2_MAX_CONCURRENCY * 64 MiB`) |
| `ARGON2_ACQUIRE_TIMEOUT_SECONDS` | `2.0` | `> 0` (fail fast with `503` + `Retry-After` if acquire times out) |
| `ARGON2_EXECUTION_TIMEOUT_SECONDS` | `5.0` | `> 0` (request timeout while awaiting `to_thread()`; permit remains held until thread exits) |
| `AUTH_LOGIN_IP_RATE_LIMIT` | `10` | `> 0` (per 60s window) |
| `AUTH_LOGIN_ACCOUNT_RATE_LIMIT` | `5` | `> 0` (per 900s window per IP + email-hash) |
| `AUTH_REGISTER_IP_RATE_LIMIT` | `5` | `> 0` (per 900s window) |
| `AUTH_LOGOUT_IP_RATE_LIMIT` | `10` | `> 0` (per 60s window) |
| `AUTH_CSRF_IP_RATE_LIMIT` | `60` | `> 0` (per 60s window) |
| `RATE_LIMIT_MAX_TOTAL_BUCKETS` | `20000` | `>= 60` (partitioned aggregate bucket ceiling across all 6 limiters; prune-first, never evict active buckets, fail closed `503` if exhausted) |

Also add a validator ensuring `frontend_origin` normalizes to a valid `scheme://netloc` and is never `"*"` (because `CORSMiddleware` uses `allow_credentials=True`).

---

## 4. API Contract (`/api/v1`)

All endpoints adhere to TuneFlow's standard error envelope:
`{ "error": { "code": "<machine_code>", "message": "<human_message>", "request_id": "<uuid>" } }`.
**Sensitive Fields Policy:** `password_hash`, `token_hash`, raw session tokens, and `preauth_nonce` are **never** serialized in any API response.

### 4.1 `GET /api/v1/auth/csrf`
- **Purpose:** Idempotently initialize or return the context-bound CSRF token required by the frontend for unsafe methods (`POST`, `PUT`, `PATCH`, `DELETE`), without invalidating valid tokens held in other browser tabs.
- **Auth:** IP rate limit (`60/60s`) -> duplicate-cookie check (`403`) -> `get_optional_auth_context`.
- **Request:** No body.
- **Response (`200 OK`):** `CsrfTokenResponse`: `{ "csrf_token": "<signed_token>" }`.
- **Cookie Side Effects (Idempotent when valid > 60s remaining):**
  - If unauthenticated and both `tuneflow_preauth_nonce` and `tuneflow_csrf` are valid (`> 60s` TTL): reuses both and returns existing token. Otherwise sets/rotates host-only `tuneflow_preauth_nonce` and `"p"` `tuneflow_csrf` (`HttpOnly=True`, `SameSite=Lax`, `Path=/`, `Secure` in prod, no `Domain`, `Max-Age=3600`).
  - If authenticated and incoming `tuneflow_csrf` is valid (`> 60s` TTL) and bound to `session:<session.id>`: reuses existing token without overwriting cookie. Otherwise mints fresh `"s"` `tuneflow_csrf`; leaves `tuneflow_session` untouched.
- **Security:** `Cache-Control: no-store` header on response so proxies/browsers never cache CSRF tokens.
- **Tests:** Anonymous issuance & multi-tab idempotent reuse; authenticated issuance & multi-tab idempotent reuse; near-expiry rotation; duplicate-cookie rejection (`403`); `Cache-Control: no-store`.

### 4.2 `POST /api/v1/auth/register`
- **Purpose:** Create a new `listener` account, start an authenticated session, and rotate CSRF context.
- **Auth:** Public + Pre-auth CSRF (`tuneflow_csrf` + `tuneflow_preauth_nonce`) + `Origin`/`Referer` + IP rate limit (`429`).
- **Request Schema (`RegisterRequest`, `extra="forbid"`):**
  - `email: EmailStr` (normalized via `strip().lower()`, `max_length=255`)
  - `password: str` (`min_length=12`, `max_length=128`, non-whitespace-only check via `if not password.strip()` **without** mutating/trimming/lowercasing/normalizing `password`; never echoed in errors/logs)
  - `display_name: str` (`strip()`, `min_length=1`, `max_length=100`)
  - *(Note: `extra="forbid"` causes client-supplied `"role": "admin"` to be rejected with `422 validation_error`, and `AuthService` hardcodes `role="listener"` regardless.)*
- **Response (`201 Created`):** `AuthUserResponse`: `{ "id": UUID, "email": str, "display_name": str, "role": "listener" | "admin", "created_at": datetime }`.
- **Cookie Side Effects:** Sets `tuneflow_session` (`HttpOnly`, `SameSite=Lax`, `Path=/`, `Secure` in prod, no `Domain`, `Max-Age=SESSION_TTL_HOURS*3600`), clears `tuneflow_preauth_nonce`, rotates `tuneflow_csrf` to a fresh session-bound token tied to the new `session.id`, and revokes any pre-existing `tuneflow_session` if the browser happened to hold one.
- **Statuses:** `201`, `403` (CSRF/Origin), `409` (`email_already_exists`), `422` (`validation_error`), `429` (`rate_limit_exceeded`), `503` (`auth_service_busy` + `Retry-After` if Argon2 concurrency limit saturates).
- **Tests:** Success `201`, lowercase email persistence, Argon2id `$argon2id$` prefix in DB, password whitespace & case preserved verbatim, `role="listener"` forced, `extra="forbid"` rejects `role="admin"`, duplicate email `409`, concurrent duplicate registration (`asyncio.gather`) yields one `201` and one `409`, rate limit `429` (checked before Argon2id).

### 4.3 `POST /api/v1/auth/login`
- **Purpose:** Authenticate with email/password, rotate current browser session, and issue session-bound CSRF.
- **Auth:** Public + Pre-auth CSRF (or current session-bound CSRF if re-authenticating) + `Origin`/`Referer` + IP & IP+email-hash rate limits (`429`) **executed strictly before** DB lookup or Argon2id verification.
- **Request Schema (`LoginRequest`):**
  - `email: EmailStr` (normalized `strip().lower()`, `max_length=255`)
  - `password: str` (`min_length=1`, `max_length=128`; **never** trimmed, lowercased, or normalized) *(Do not enforce registration min-length on login so legacy/rotated policies always hit uniform credential check.)*
- **Response (`200 OK`):** `AuthUserResponse` (same schema as `/register`).
- **Cookie Side Effects:** Revokes old browser session (if valid `tuneflow_session` cookie was sent) in the same DB transaction, inserts new `Session` row, sets new `tuneflow_session`, clears `tuneflow_preauth_nonce`, and rotates `tuneflow_csrf` to a fresh token bound to the **new `session.id`** (invalidating both prior pre-auth and prior-session CSRF tokens). Leaves sessions on other devices untouched.
- **Statuses:** `200`, `401` (`invalid_credentials`: `"Invalid email or password"` — identical for unknown email, wrong password, and `is_active=false`, with dummy Argon2id verification on unknown email), `403` (CSRF/Origin), `422`, `429`, `503` (`auth_service_busy` + `Retry-After` if Argon2 semaphore times out).
- **Tests:** Valid login `200` + cookie attributes, password leading/trailing/internal whitespace preserved, wrong password `401`, unknown email `401` (same error body), inactive user `401`, session rotation revokes old browser session while keeping second-device session active, old CSRF tokens invalidated after rotation, transparent rehash check, rate limit `429` before Argon2id, Argon2 concurrency limit `503`.

### 4.4 `POST /api/v1/auth/logout`
- **Purpose:** Revoke current server-side session and rotate/clear auth & CSRF cookies.
- **Auth:** `Origin`/`Referer` + CSRF validation (`get_optional_user` + `require_csrf`, so an active session requires valid session-bound CSRF, and an idempotent repeat logout without a valid session still requires valid pre-auth CSRF and clears cookies safely -> `204`, while missing/invalid CSRF returns `403`).
- **Response (`204 No Content`):** Empty body; revokes active `Session` (`revoked_at = now_utc`), clears `tuneflow_session`, and **invalidates/clears the session-bound `tuneflow_csrf` cookie** (plus `tuneflow_preauth_nonce` if present) with matching attributes (`path="/"`, `samesite="lax"`, `httponly=True`, `secure=settings.session_cookie_secure`). Any subsequent replay of the revoked session's CSRF token is rejected (`403`), and the SPA resets its in-memory CSRF token and fetches a fresh pre-auth pair via `GET /auth/csrf` before the next unauthenticated mutation.
- **Tests:** Logout revokes `revoked_at` in DB, clears cookies, subsequent `GET /auth/me` returns `401`, old session-bound CSRF token rejected (`403`) after logout, repeated `POST /auth/logout` safe, missing/bad CSRF returns `403`.

### 4.5 `GET /api/v1/auth/me`
- **Purpose:** Return the authenticated user for SPA auth bootstrap.
- **Auth:** `get_current_user` (`401` if unauthenticated, expired, revoked, or inactive).
- **Response (`200 OK`):** `AuthUserResponse` (`id`, `email`, `display_name`, `role`, `created_at`).
- **Headers:** `Cache-Control: no-store`.
- **Tests:** Unauthenticated `401`, valid cookie `200`, expired `401`, revoked `401`, `is_active=false` `401`, throttled `last_seen_at` avoids DB write within 300s window and updates after 300s.

### 4.6 `GET /api/v1/users/me`
- **Purpose:** Return the authenticated user's profile.
- **Auth:** `get_current_user`.
- **Response (`200 OK`):** `UserProfileResponse`: `{ "id": UUID, "email": str, "display_name": str, "role": str, "is_active": bool, "created_at": datetime, "updated_at": datetime }`.
- **Tests:** Authenticated `200`, unauthenticated `401`, never exposes `password_hash`.

### 4.7 `PATCH /api/v1/users/me`
- **Purpose:** Update editable profile fields (`display_name` only in M4).
- **Auth:** `get_current_user` + session-bound CSRF + `Origin`/`Referer`.
- **Request Schema (`UserProfileUpdateRequest`, `extra="forbid"`):**
  - `display_name: str` (`strip()`, `min_length=1`, `max_length=100`)
- **Response (`200 OK`):** `UserProfileResponse`.
- **Statuses:** `200`, `401`, `403` (CSRF/Origin), `422` (whitespace-only `display_name` or forbidden fields like `role`, `is_active`, `email`).
- **Tests:** Updates `display_name` + `updated_at`, rejects `role`/`is_active`/`email` (`422`), rejects missing CSRF (`403`), rejects unauthenticated (`401`).

---

## 5. Proposed Module & File Structure

### 5.1 Backend (`backend/`)
- `backend/pyproject.toml` — add `argon2-cffi>=23.1.0,<26.0.0`.
- `backend/alembic/versions/0003_auth_constraints.py` — preflight checks + normalized email & non-empty display_name constraints (retaining `uq_users_email`, no redundant unique index).
- `backend/app/models/user.py` — mirror `0003` `CheckConstraint` definitions on `User.__table_args__` (`alembic check` clean).
- `backend/app/core/config.py` — add session, CSRF, Argon2id (`ARGON2_MAX_CONCURRENCY`, `ARGON2_ACQUIRE_TIMEOUT_SECONDS`), and auth rate-limit settings + production startup validators.
- `backend/app/core/logging.py` — extend `SensitiveDataFilter` redaction patterns for `tuneflow_session`, `tuneflow_csrf`, `tuneflow_preauth_nonce`, `x-csrf-token`.
- `backend/app/core/security.py` — Argon2id hashing/verification (`asyncio.to_thread` + per-process `asyncio.Semaphore` with thread-owned release via `loop.call_soon_threadsafe` so permits remain reserved on cancellation/timeout + `503` on acquire/execution timeout, verbatim password preservation), SHA-256 session token generation/hashing, signed context-bound CSRF generation/verification, shared `normalize_origin` & `validate_origin_and_referer`, cookie set/clear helpers.
- `backend/app/modules/playback/router.py` — reuse shared `validate_origin_and_referer` from `app.core.security`.
- `backend/app/modules/auth/`:
  - `__init__.py`, `schemas.py`, `repository.py`, `service.py`, `dependencies.py` (`get_optional_user`, `get_current_user`, `require_admin`, `require_csrf`), `router.py`.
- `backend/app/modules/users/`:
  - `__init__.py`, `schemas.py`, `service.py`, `router.py`.
- `backend/app/api/v1/router.py` — include `auth_router` and `users_router`.
- `backend/scripts/create_admin.py` — secure operator CLI using `getpass.getpass()`.
- `backend/scripts/cleanup_sessions.py` — *(optional future CLI proposal; not currently implemented in `backend/scripts/`)*.
- `.env.example` — add optional new documented defaults (`CSRF_COOKIE_NAME`, `AUTH_LOGIN_IP_RATE_LIMIT`, etc., keeping existing vars intact).

### 5.2 Frontend (`frontend/`)
- `frontend/src/shared/api/client.ts` — handle `204 No Content`, add `apiPatch`/`apiPut`/`apiDelete`, add in-memory CSRF token cache + `getCsrfToken`/`clearCsrfToken` + automatic `X-CSRF-Token` injection on unsafe methods (`skipCsrf` option for `/tracks/{id}/playback-url`) + 401/403-CSRF recovery hook.
- `frontend/src/shared/api/auth.ts` — TypeScript contracts (`AuthUser`, `UserProfile`, `LoginInput`, `RegisterInput`, `UpdateProfileInput`), `authQueryKeys`, `useAuthQuery` (`["auth", "me"]`), `useLoginMutation`, `useRegisterMutation`, `useLogoutMutation`, `useUpdateProfileMutation`.
- `frontend/src/features/auth/`:
  - `LoginPage.tsx` — email/password form, client validation, loading/error states, safe `next` redirect (`isSafeRedirectPath`).
  - `RegisterPage.tsx` — display name/email/password form, validation (min 12 chars, max 128 chars), loading/error states.
  - `ProtectedRoute.tsx` — checks `useAuthQuery()`, renders loading skeleton while pending, redirects anonymous users to `/login?next=...`.
  - `AccountPage.tsx` (or `/account` profile view) — renders `GET /users/me` and edits `display_name` via `PATCH /users/me`.
- `frontend/src/app/AppShell.tsx` — add Sign In / Register links when anonymous and User badge + Account link + Logout button when authenticated (both desktop sidebar and mobile header), keeping `<PlayerBar />` mounted outside `<Outlet />`.
- `frontend/src/app/routes.tsx` — wire `/login`, `/register`, and protected `/account` *(wrapping `/library` in `<ProtectedRoute>` deferred to M5.5)*.

---

## 6. Phased Implementation Plan (`M4.1`–`M4.4` -> `M4.1` + `M4.2.1`–`M4.2.4` Completed)

> **Execution Note:** Original `M4.1` was committed in `5c8a3d1`; original `M4.2` was executed as `M4.2.1` (`da1e9d0`) and `M4.2.2` (`f2f1fb7`, + logging fix `162e6bc`); original `M4.3` was executed as `M4.2.3` (`c7d3bc6`); original `M4.4` was executed as `M4.2.4` (`15a12e2`). See [releases/m4.md](releases/m4.md).

### Phase M4.1 — Backend Authentication Foundation *(Complete: `5c8a3d1`)*
- **Objective:** Implement password hashing, email normalization, user/session repositories, session lifecycle, `/auth/register`, `/auth/login`, `/auth/logout`, `/auth/me`, `/users/me`, and `0003_auth_constraints.py`.
- **Proposed Files:** `backend/pyproject.toml`, `backend/alembic/versions/0003_auth_constraints.py`, `backend/app/models/user.py`, `backend/app/core/config.py`, `backend/app/core/security.py` (password + token helpers), `backend/app/modules/auth/{schemas,repository,service,dependencies,router}.py`, `backend/app/modules/users/{schemas,service,router}.py`, `backend/app/api/v1/router.py`, `backend/scripts/create_admin.py`.
- **Dependencies:** M1 (`users`/`sessions`), M3 (`0002` migration baseline).
- **Sequence:**
  1. Add `argon2-cffi` to `pyproject.toml`, install it in `.venv`, and benchmark Argon2id (`time_cost=3`, `memory_cost=65536`, `parallelism=4`) measuring **single-call latency (median/p95/p99), peak RSS/memory, and concurrency scaling** (accounting for multi-worker/multi-replica memory budgets).
  2. Update `User` model constraints & write `0003_auth_constraints.py` (with `LOCK TABLE users IN SHARE ROW EXCLUSIVE MODE`, malformed-email regex preflight, collision preflight, and blank-display_name preflight + `uq_users_email` retention); test `upgrade`/`downgrade` and `alembic check`.
  3. Add auth & Argon2 concurrency/timeout config settings + production validators to `core/config.py`.
  4. Implement Argon2id hashing/verification (`asyncio.to_thread` + per-process `asyncio.Semaphore` where the permit is released via `loop.call_soon_threadsafe(semaphore.release)` inside the thread wrapper's `finally:` so slots stay reserved on `CancelledError`/timeout until the thread finishes, never trimming/normalizing passwords) and 256-bit SHA-256 session token helpers in `core/security.py`.
  5. Implement `AuthRepository` (atomic user insert with `IntegrityError` -> `409`, session create/lookup/revoke/throttled `last_seen_at`) and `AuthService` (register, login with dummy verify + session rotation, logout, resolve_session).
  6. Implement `UsersService` & `/users/me` (`GET`, `PATCH`).
  7. Implement `scripts/create_admin.py`.
- **Risks:** Blocking event loop or OOM under concurrent Argon2id load (mitigated via `asyncio.to_thread` + `asyncio.Semaphore` + rate limiting before verification); legacy data collisions in `0003` (mitigated via preflight abort); `last_seen_at` DB write amplification.
- **Tests:** Migration `0003` upgrade/downgrade + case-insensitive collision abort + blank legacy value abort tests; unit tests for Argon2id, verbatim password whitespace preservation, bounded Argon2 concurrency (`503`), and email normalization; API tests for register, concurrent register, login, generic `401`, dummy-hash timing path, session rotation, multi-device preservation, expiration, revocation, `is_active=false`, throttled `last_seen_at`, logout, `/users/me`.
- **Exit Criteria:** All auth & profile endpoints work against real PostgreSQL 16; `ruff`, `mypy`, `pytest` pass; `alembic check` clean.

### Phase M4.2 — Security Middleware & Authorization *(Complete: `da1e9d0`, `f2f1fb7`, `162e6bc`; see [m4.2-implementation-plan.md](m4.2-implementation-plan.md))*
- **Objective:** Implement signed context-bound Double-Submit CSRF (`GET /auth/csrf`), shared strict `Origin`/`Referer` validation, CORS hardening, sliding-window rate limiting on `/auth/login` and `/auth/register`, RBAC (`get_current_user`, `require_admin`), cookie security enforcement, and log redaction.
- **Proposed Files:** `backend/app/core/security.py` (CSRF + Origin/Referer + cookie helpers), `backend/app/core/logging.py`, `backend/app/core/config.py`, `backend/app/modules/playback/router.py` (reuse shared Origin validator), `backend/app/modules/auth/{dependencies,router}.py`, `backend/app/modules/users/router.py`, `backend/app/main.py` (CORS wildcard guard if needed).
- **Dependencies:** M4.1.
- **Sequence:**
  1. Extract `_normalize_origin` and `validate_origin_and_referer` from `playback/router.py` into `core/security.py` and update `playback/router.py` to import them.
  2. Implement HMAC-SHA256 context-bound CSRF token creation/verification (`tuneflow_preauth_nonce` + `tuneflow_csrf`) and `GET /api/v1/auth/csrf`.
  3. Implement `require_csrf` dependency and apply it to `POST /auth/register`, `POST /auth/login`, `POST /auth/logout`, and `PATCH /users/me`.
  4. Wire `SlidingWindowRateLimiter` instances on `app.state` for login (IP + IP/account-hash) and register (IP), honoring `TRUSTED_PROXY_IPS`, **executed before** any DB user lookup or Argon2id hash/verify call.
  5. Finalize `get_current_user` (`401`) and `require_admin` (`403`) dependencies.
  6. Extend `core/logging.py` sensitive-data filter.
- **Risks:** Breaking M2 anonymous `/tracks/{id}/playback-url` (mitigated by strict route-specific exemption preserving `validate_origin_and_referer`); cross-session or post-rotation CSRF replay (mitigated by context binding and rotation on login/logout).
- **Tests:** Negative CSRF tests (missing header, missing cookie, mismatched token, expired token, missing `tuneflow_preauth_nonce`, anonymous-to-authenticated CSRF transition, pre-auth/prior-session CSRF invalidated after login rotation, session-bound CSRF invalidated after logout, User A token used on User B session), untrusted `Origin`/`Referer`/`Origin: null` (`403`), rate limit `429` before Argon2id + `Retry-After` + controllable-clock recovery, `X-Forwarded-For` spoofing ignored, `require_admin` unit + dynamic test-router API tests (`401`/`403`/`200`), M2 playback regression tests.
- **Exit Criteria:** Full backend security test suite green; M2 playback tests green; `ruff`, `mypy`, `pytest` pass.

### Phase M4.3 — Frontend Authentication *(Complete as M4.2.3: `c7d3bc6`; `/library` remains public until M5 while `/account` enforces `ProtectedRoute`)*
- **Objective:** Build `/login`, `/register`, `/account`, `ProtectedRoute`, auth bootstrap (`GET /auth/me`), CSRF client integration, logout, and session-expiry handling while keeping anonymous catalog/search/playback intact.
- **Proposed Files:** `frontend/src/shared/api/client.ts`, `frontend/src/shared/api/auth.ts`, `frontend/src/shared/api/playback.ts` (`skipCsrf: true`), `frontend/src/features/auth/{LoginPage,RegisterPage,ProtectedRoute,AccountPage}.tsx`, `frontend/src/app/{AppShell,routes}.tsx`.
- **Dependencies:** M4.1, M4.2.
- **Sequence:**
  1. Update `client.ts` (`204` support, `apiPatch`/`apiPut`/`apiDelete`, in-memory CSRF token fetch/injection + 401 cache invalidation + 403 stale-CSRF single retry). Pass `{ skipCsrf: true }` in `playback.ts`.
  2. Create `shared/api/auth.ts` with TanStack Query hooks (`useAuthQuery` on `["auth", "me"]`, login/register/logout/profile mutations).
  3. Build `LoginPage.tsx`, `RegisterPage.tsx`, `AccountPage.tsx`, and `ProtectedRoute.tsx` with safe `next` URL validation (rejecting external URLs like `//evil.com` or `https://...`).
  4. Update `AppShell.tsx` navigation and `routes.tsx` (`/login`, `/register`, protected `/account`; protecting `/library` deferred to M5.5).
- **Risks:** Duplicating user state in Zustand (forbidden—keep strictly in TanStack Query); unmounting `<PlayerBar />` on login/logout redirects (avoided by keeping `<PlayerBar />` outside `<Outlet />`); storing CSRF or auth data in `localStorage` (strictly prohibited).
- **Tests:** Vitest + RTL tests for form validation, loading/error states, auth bootstrap, `ProtectedRoute` redirect + safe `next` sanitization, CSRF header injection & `playback-url` exemption, logout cache clearing, 401 session-expiry handling, assertion that `localStorage`/`sessionStorage` contain zero tokens/credentials.
- **Exit Criteria:** `tsc --noEmit`, `eslint`, `vitest run`, `vite build` all pass cleanly.

### Phase M4.4 — Security Testing & Integration *(Complete as M4.2.4: `15a12e2` on `app.tuneflow.test:5173` <-> `api.tuneflow.test:8000`)*
- **Objective:** Verify end-to-end authentication, session persistence across reloads, RBAC, anonymous playback regression, and CI green status on PostgreSQL 16.
- **Proposed Files:** `frontend/e2e/auth.spec.ts`, updates to `.github/workflows/ci.yml` (only if env vars such as `CSRF_SECRET` need explicit test values in `e2e` job), `docs/releases/m4.md` (at implementation completion).
- **Dependencies:** M4.1, M4.2, M4.3.
- **Sequence:**
  1. Write `frontend/e2e/auth.spec.ts` covering all 9 Playwright journeys against real FastAPI + PostgreSQL 16.
  2. Run full backend suite (`ruff`, `mypy`, `pytest` on `tuneflow_test`).
  3. Run full frontend suite (`typecheck`, `lint`, `vitest`, `build`).
  4. Run full Playwright suite (`player.spec.ts`, `search.spec.ts`, `auth.spec.ts`).
  5. Audit logs and browser storage (`localStorage`/`sessionStorage`) during E2E for zero secret leakage.
- **Risks:** Rate-limit thresholds tripping during rapid E2E suite execution (configure generous `AUTH_*_RATE_LIMIT` env vars in CI `e2e` job, similar to `PLAYBACK_RATE_LIMIT_PER_MINUTE: "100"`, while testing `429` in dedicated Pytest/isolated E2E tests).
- **Tests:** Full backend + frontend + all Playwright specs (`player.spec.ts`, `search.spec.ts`, `auth.spec.ts`).
- **Exit Criteria:** Every M4 acceptance criterion (§9) verified green on PostgreSQL 16.

---

## 7. Sequential Antigravity Implementation Prompts

Run each prompt separately in order after M4 planning is approved. Verify checks and inspect diff before advancing to the next phase.

### Prompt M4.1 — Backend Authentication Foundation
```text
Read docs/m4-architecture.md, docs/m4-implementation-plan.md, docs/architecture-decisions.md, and inspect backend/app/ before editing.

Implement Phase M4.1 ONLY (Backend Authentication Foundation):
1. Add argon2-cffi to backend/pyproject.toml, install it in .venv, and benchmark Argon2id (time_cost=3, memory_cost=65536, parallelism=4) recording latency (median/p95/p99), peak memory/RSS, concurrency scaling, and multi-process memory budget.
2. Add auth/session/CSRF/Argon2-concurrency/timeout/rate-limit settings to backend/app/core/config.py (matching .env.example and adding production validation for SESSION_COOKIE_SECURE=true and strong CSRF_SECRET).
3. Update backend/app/models/user.py (retaining uq_users_email + matching CheckConstraints) and create Alembic migration backend/alembic/versions/0003_auth_constraints.py (down_revision="0002") acquiring LOCK TABLE users IN SHARE ROW EXCLUSIVE MODE (with lock_timeout) before preflight checks for blank/malformed emails (missing domain, trailing @, multiple @, whitespace), lower(btrim(email)) collisions, and blank display_name, then normalizing and adding ck_users_email_normalized & ck_users_display_name_nonempty (no redundant unique index), with clean downgrade().
4. Create backend/app/core/security.py with Argon2id hashing/verification (asyncio.to_thread + per-process asyncio.Semaphore where the thread wrapper releases the permit via loop.call_soon_threadsafe in finally so slots stay held on request cancellation/timeout until the thread completes; 503 + Retry-After on saturation; never trimming/lowercasing/normalizing passwords), 256-bit secrets.token_urlsafe(32) generation, and SHA-256 token hashing.
5. Implement backend/app/modules/auth/ (schemas, repository, service, dependencies, router) for POST /auth/register, POST /auth/login (with dummy-hash timing mitigation, session rotation revoking current browser session only, preserving other devices), POST /auth/logout, GET /auth/me (with 300s throttled last_seen_at updates).
6. Implement backend/app/modules/users/ (schemas, service, router) for GET /users/me and PATCH /users/me (display_name only, extra="forbid").
7. Create backend/scripts/create_admin.py using getpass.getpass() for secure operator admin provisioning.
8. Add comprehensive unit, migration (0003 upgrade/downgrade, collision abort, blank-value abort on PostgreSQL 16), concurrency/whitespace, and API tests (including concurrent registration race).

Do NOT implement CSRF/Origin enforcement (M4.2) or frontend changes (M4.3) yet, except stubbing clean dependency hooks if needed. Do NOT introduce M5/M6 features. Run ruff, mypy, alembic check, and pytest against tuneflow_test, report exact results, and stop after M4.1.
```

### Prompt M4.2 — Security Middleware & Authorization
```text
Read docs/m4-architecture.md, docs/m4-implementation-plan.md, and inspect the M4.1 codebase before editing.

Implement Phase M4.2 ONLY (Security Middleware & Authorization):
1. Extract _normalize_origin and validate_origin_and_referer from backend/app/modules/playback/router.py into backend/app/core/security.py, and update playback/router.py to reuse them.
2. Implement signed context-bound Double-Submit CSRF (HMAC-SHA256 with CSRF_SECRET, tuneflow_csrf cookie + X-CSRF-Token header + HttpOnly host-only tuneflow_preauth_nonce cookie for pre-auth, session.id binding for authenticated requests) and GET /api/v1/auth/csrf (Cache-Control: no-store).
3. Enforce require_csrf + Origin/Referer validation on POST /auth/register, POST /auth/login, POST /auth/logout, and PATCH /users/me, rotating/invalidating CSRF context on both login/register AND logout. Keep POST /tracks/{id}/playback-url as the sole route-specific CSRF-token exemption per ADR-003 while preserving strict Origin/Referer, JSON, and rate-limit checks.
4. Wire SlidingWindowRateLimiter from app/core/rate_limit.py (using app.state and TRUSTED_PROXY_IPS) on POST /auth/login (per-IP and per-IP+hashed-email) and POST /auth/register (per-IP) strictly BEFORE DB user lookup or Argon2id operations, supporting controllable clock injection in tests.
5. Finalize get_optional_user, get_current_user (401), and require_admin (403) dependencies. Enforce non-wildcard CORS in Settings.
6. Update backend/app/core/logging.py SensitiveDataFilter to scrub cookie/CSRF/session patterns.
7. Add negative security tests for CSRF (including anonymous-to-authenticated transition and invalidation after login/logout rotation), Origin/Referer, rate limiting before Argon2id (429 + Retry-After + recovery), proxy spoofing, cookie attributes under same-site deployment topology, and require_admin (via unit tests + test-only dynamic route in tests/api/, with zero fake admin routes in production code).

Do NOT edit frontend files yet. Run ruff, mypy, and full pytest suite (including M2 playback regression), report exact results, and stop after M4.2.
```

### Prompt M4.3 — Frontend Authentication
```text
Read docs/m4-architecture.md, docs/m4-implementation-plan.md, and inspect frontend/src/ before editing.

Implement Phase M4.3 ONLY (Frontend Authentication):
1. Update frontend/src/shared/api/client.ts to handle 204 No Content, add apiPatch/apiPut/apiDelete, manage an in-memory CSRF token fetched solely from GET /auth/csrf JSON (never reading document.cookie and never storing in localStorage/sessionStorage), clear/refresh the in-memory token after login/register/logout, inject X-CSRF-Token on unsafe methods (except skipCsrf: true on playback-url), clear ["auth", "me"] on 401, and retry once on stale CSRF 403.
2. Create frontend/src/shared/api/auth.ts with TanStack Query hooks (useAuthQuery on ["auth", "me"], login, register, logout, updateProfile). Never duplicate user state in Zustand.
3. Build frontend/src/features/auth/{LoginPage,RegisterPage,AccountPage,ProtectedRoute}.tsx with form validation, loading/error states, and safe relative-path redirect validation on ?next=.
4. Update frontend/src/app/AppShell.tsx (desktop sidebar + mobile header auth actions) and routes.tsx (/login, /register, protected /account; note: wrapping /library in ProtectedRoute was deferred to M5.5), preserving PlayerBar and the single <audio> element outside <Outlet />.
5. Add Vitest + React Testing Library tests covering validation, loading/API errors, auth bootstrap, ProtectedRoute redirect, logout cache invalidation, CSRF header injection, 401 session-expiry handling, and zero auth secrets in browser storage.

Do NOT add M5 library/playlist APIs. Run npm run typecheck, npm run lint, npm test, and npm run build, report exact results, and stop after M4.3.
```

### Prompt M4.4 — Security Testing & Integration
```text
Read docs/m4-architecture.md, docs/m4-implementation-plan.md, and inspect frontend/e2e/ and .github/workflows/ci.yml before editing.

Implement Phase M4.4 ONLY (Security Testing & Integration):
1. Create frontend/e2e/auth.spec.ts covering all 10 Playwright E2E journeys against real FastAPI + PostgreSQL 16:
   - Anonymous visitor browses and searches
   - User registers
   - User logs in
   - Page reload preserves authentication
   - User logs out
   - Protected route redirects anonymous visitor to /login
   - Listener cannot access admin protection (verified via backend API / session check or test assertion without fake prod routes)
   - Invalid credentials show generic error
   - Existing audio playback (player.spec.ts & search.spec.ts) remains functional across auth transitions
   - Separate-subdomain same-site topology (implemented on app.tuneflow.test:5173 -> api.tuneflow.test:8000, since Chromium treats *.localhost as cross-site): verify document.cookie on SPA origin has zero tuneflow_* cookies, SPA fetches CSRF via GET /auth/csrf JSON, and register -> profile edit -> reload -> logout -> login work end-to-end
2. Verify CI configuration (.github/workflows/ci.yml) runs all backend, frontend, and Playwright E2E checks cleanly on PostgreSQL 16 (configure E2E auth rate-limit env vars if needed).
3. Run the complete verification suite: ruff check, ruff format --check, mypy app, pytest, npm run typecheck, npm run lint, npm test, npm run build, and full Playwright E2E (CI=1 npx playwright test).
4. Create docs/releases/m4.md summarizing M4 verification results and update README.md/implementation-roadmap.md if approved.

Report exact commands and outputs, and stop after M4.4.
```

---

## 8. Detailed Test Plan (PostgreSQL 16 Required — No SQLite)

### 8.1 Backend Tests (`backend/tests/`)
- **Unit (`tests/unit/`):**
  - Argon2id hash & verify (`$argon2id$`, wrong password, `check_needs_rehash`, `asyncio.to_thread` non-blocking, `asyncio.Semaphore` concurrency bound returning `503` + `Retry-After` on acquire timeout).
  - **Argon2 semaphore thread-lifetime & cancellation/timeout tests:** verify that when an awaiting coroutine is cancelled (`CancelledError`) or hits `argon2_execution_timeout_seconds` while `to_thread()` is actively running, the semaphore permit remains held until the underlying thread function finishes (a competing caller cannot enter early), and is released cleanly once the thread exits.
  - Password whitespace & case preservation (e.g., `"  correct horse battery  "` hashes/verifies identically with exact spaces and fails when trimmed or case-altered; all-whitespace `"            "` rejected).
  - Email normalization (`"  User@Example.COM "` -> `"user@example.com"`), password length boundaries (`<12` rejected on register, `>128` rejected).
  - Signed CSRF token signing/verification, expiration, cross-session mismatch, pre-auth nonce mismatch, `Origin`/`Referer` normalization & `"null"` rejection.
  - `require_admin` dependency unit test (`listener` -> 403, `admin` -> passes).
  - Rate limiter controllable-clock sliding-window recovery and IP+email-hash keying.
- **Integration (`tests/integration/`):**
  - `test_migrations.py`: `upgrade("head")` -> `0003` constraints (`ck_users_email_normalized`, `ck_users_display_name_nonempty`, `uq_users_email`) present without redundant unique indexes -> `downgrade("base")` -> `upgrade("head")`.
  - Migration `0003` **case-insensitive email collision abort test**: insert `"Alice@Example.com"` and `"alice@example.com"` at revision `0002`, run `upgrade("0003")`, verify migration aborts with actionable user-ID diagnostics and leaves rows unmodified.
  - Migration `0003` **blank & malformed legacy values abort test**: insert blank/malformed emails (`""`, `"   "`, `"no-at-sign"`, `"user@"`, `"@example.com"`, `"user@nodomain"`, `"user@.com"`, `"a@b@c.com"`, `"a b@c.com"`) or blank `display_name` (`"   "`) at revision `0002`, verify `upgrade("0003")` aborts cleanly with actionable `users.id` diagnostics before applying `UPDATE` or `CHECK`.
  - Migration `0003` **concurrent-write lock serialization test**: simulate an overlapping write transaction during `upgrade("0003")` and verify `LOCK TABLE users IN SHARE ROW EXCLUSIVE MODE` serializes writes until constraint creation completes (or aborts cleanly on `lock_timeout`).
  - Concurrent duplicate registration (`asyncio.gather` on two async sessions) creates exactly 1 row and raises conflict cleanly for the second.
  - Concurrent Argon2 operations test (`asyncio.gather` exceeding `argon2_max_concurrency` with controlled slow/blocking verify) verifies bounded memory/slots and deterministic `503` + `Retry-After` fail-fast behavior while `/health/live` stays responsive.
- **API & Security (`tests/api/`):**
  - `POST /auth/register`: `201`, email normalized, Argon2id in DB, password whitespace preserved verbatim, `role="listener"` forced, `"role": "admin"` payload rejected (`422`), duplicate email `409`, rate limit `429` checked before Argon2id.
  - `POST /auth/login`: `200`, cookie flags (`HttpOnly`, `SameSite=Lax`, `Path=/`, no `Domain`, `Secure` flag matches config), raw token not in DB (`SHA-256` stored), invalid password `401` generic error, unknown email `401` identical error, inactive user `401`, login rotates current browser session (`revoked_at` set on old session) without revoking other device sessions, rate limit `429` + `Retry-After` + clock recovery before Argon2id, spoofed `X-Forwarded-For` ignored.
  - `GET /auth/me`: missing cookie `401`, invalid token `401`, expired session `401`, revoked session `401`, inactive user `401`, throttled `last_seen_at` avoids write within 300s and updates after 300s.
  - `POST /auth/logout`: revokes session in DB, clears cookies (`Max-Age=0`/expired with matching path), invalidates prior session-bound CSRF (`403` on replay), repeat logout safe, subsequent `/auth/me` -> `401`.
  - CSRF & Origin: anonymous-to-authenticated CSRF transition (`GET /auth/csrf` -> `POST /auth/login` -> `GET /auth/csrf` -> `PATCH /users/me`), CSRF token invalidation after session rotation (pre-auth token & prior-session token rejected `403` after login), missing header `403`, missing cookie `403`, mismatched token `403`, missing `tuneflow_preauth_nonce` `403`, User A CSRF token used on User B session `403`, untrusted `Origin` `403`, `Origin: null` `403`, untrusted `Referer` `403`, valid CSRF + `Origin` succeeds; M2 `/tracks/{id}/playback-url` remains strictly exempt from CSRF token while enforcing `Origin`/`Referer` (`403` on untrusted origin).
  - Cookie deployment topology checks: verify cookie attributes under same-site origin/subdomain headers and verify production startup fails if `APP_ENV=production` and `SESSION_COOKIE_SECURE=false`.
  - RBAC: test-only dynamic admin route returns `401` (anon), `403` (listener), `200` (admin).
  - Profile: `GET /users/me` (`200`/`401`), `PATCH /users/me` updates `display_name`, rejects `role`/`is_active`/`email` (`422`), never returns `password_hash` or `token_hash`.

### 8.2 Frontend Tests (`frontend/src/`)
- Registration validation (email format, display name non-empty, password >= 12 / <= 128 chars).
- Login validation & loading/API error banner states.
- Auth bootstrap (`GET /auth/me` 200 vs 401) & state preservation across reload (simulated via QueryClient hydration).
- `ProtectedRoute` redirects unauthenticated user to `/login?next=...` and sanitizes unsafe `next` values (e.g., `https://evil.com` -> `/`).
- Logout clears `["auth", "me"]` query cache and resets in-memory CSRF token.
- CSRF bootstrap (`GET /auth/csrf` called once, `X-CSRF-Token` attached to mutations, skipped for `/playback-url`, refreshed on 403 stale CSRF).
- 401 session-expiration handling clears auth state cleanly.
- Assert `localStorage` and `sessionStorage` contain zero tokens, passwords, or CSRF secrets.

### 8.3 Playwright E2E (`frontend/e2e/`)
1. Anonymous visitor browses Home and searches `/search`.
2. User registers via `/register`, reaches authenticated state.
3. User logs out and logs back in via `/login`.
4. Full page reload preserves authenticated user state (header/sidebar & `/account`).
5. User logs out and session is invalidated (`GET /auth/me` returns `401` after reload).
6. Anonymous visitor navigating to protected `/account` *(and `/library` once protected in M5.5)* is redirected to `/login?next=...`.
7. Listener user cannot access admin-protected resource (verified via real backend RBAC / API check).
8. Invalid credentials on `/login` display generic `"Invalid email or password"` error.
9. Existing audio playback (`player.spec.ts` & `search.spec.ts`) continues working before, during, and after auth flows with single `<audio>` element preserved.
10. **Separate-subdomain same-site cookie & CSRF topology test (`app.tuneflow.test:5173` -> `api.tuneflow.test:8000`):** verify `document.cookie` on the SPA origin contains zero `tuneflow_*` cookies (API cookies remain host-only on `api.tuneflow.test`), SPA obtains CSRF via `GET /auth/csrf` JSON, and anonymous -> register -> `PATCH /users/me` -> reload -> logout -> login all succeed end-to-end with `SameSite=Lax`. *(Note: Chromium treats `*.localhost` subdomains as cross-site under RFC 6265bis, so `.tuneflow.test` is used for same-site subdomain verification.)*

---

## 9. Measurable Acceptance Criteria

1. `POST /auth/register` creates a `listener` account (`201`) with `display_name` and normalized lowercase email.
2. Passwords are stored exclusively as Argon2id hashes (`$argon2id$...`), never trimmed/lowercased/normalized, and never logged or returned; verbatim whitespace/case preservation is verified by test.
3. Duplicate normalized emails cannot create duplicate accounts (enforced by app + retained PostgreSQL `uq_users_email` + `ck_users_email_normalized` without redundant unique indexes), and `0003` migration preflight acquires `SHARE ROW EXCLUSIVE` table lock and safely aborts on case-insensitive email collisions, blank legacy values, or malformed addresses (missing domains, trailing `@`, multiple `@`, whitespace) with actionable diagnostics.
4. Argon2id hash/verify calls execute off the event loop (`asyncio.to_thread`), are benchmarked for latency, peak memory, and concurrency (accounting for multi-process memory budgets), are preceded by rate limiting, and are bounded by per-process `asyncio.Semaphore` whose permit remains held until thread completion even on cancellation or timeout (`503` + `Retry-After` on saturation).
5. Session tokens have >= 256 bits of entropy (`secrets.token_urlsafe(32)`), and PostgreSQL `sessions.token_hash` stores only `SHA-256(token)` (`CHAR(64)`).
6. Session, pre-auth nonce, and CSRF cookies set `HttpOnly`, `SameSite=Lax`, `Path=/`, no `Domain`, and `Secure=true` enforced in `production` under the documented same-site subdomain / reverse-proxy deployment topology; SPA obtains CSRF exclusively via `GET /auth/csrf` JSON without reading API-host-only cookies, verified by a separate-subdomain Playwright browser integration test.
7. Expired (`expires_at <= now`), revoked (`revoked_at IS NOT NULL`), and deactivated-user (`is_active = false`) sessions are rejected with `401`.
8. `POST /auth/login` mints a new session and revokes the current browser's prior session without revoking unrelated device sessions, and invalidates prior pre-auth and prior-session CSRF tokens (`403`).
9. `POST /auth/logout` revokes the server-side session, clears cookies with matching attributes, and invalidates the prior session-bound CSRF token (`403` on replay).
10. Invalid login credentials return a generic `401` error without distinguishing unknown email vs wrong password vs inactive user.
11. All unsafe M4 routes (`POST`, `PUT`, `PATCH`, `DELETE`) reject duplicate `tuneflow_csrf`/`tuneflow_preauth_nonce`/`tuneflow_session` cookies (`403`) before `request.cookies` and enforce signed context-bound Double-Submit CSRF (`tuneflow_csrf` + `X-CSRF-Token`, using DB-backed `session.id` lookup when authenticated for revocation safety or 0-DB pre-auth nonce binding when anonymous), while `GET /auth/csrf` stays idempotent for active contexts across tabs and `POST /tracks/{id}/playback-url` remains the sole route-specific CSRF-token exemption preserving `Origin`/`Referer` validation.
12. Requests with `Origin: null` or untrusted `Origin`/`Referer` are rejected with `403`, and `CORSMiddleware` exposes `Retry-After` in `Access-Control-Expose-Headers`.
13. IP rate limits (`login_ip`, `register_ip`, `logout_ip`, `csrf_ip`) execute **before session DB lookup and CSRF** (0 DB/Argon2 on `429`), while `login_acct` executes after email normalization and **before `AuthService` DB user lookup and Argon2id** using dedicated **`RATE_LIMIT_KEY_SECRET`**; `max_buckets` never evicts active buckets and fails closed (`503`) for unseen keys until capacity recovers.
14. `get_current_user` (`401`) and `require_admin` (`403`) enforce RBAC server-side.
15. Registration payload cannot assign `role="admin"`.
16. `/auth/me` and `/users/me` never expose `password_hash` or `token_hash`.
17. Zero session tokens, passwords, or CSRF secrets enter `localStorage` or `sessionStorage`.
18. Protected frontend routes redirect anonymous visitors safely and render for authenticated users.
19. Anonymous Home, Search, Artist, Album, and published-track playback continue working identically to M3.
20. All existing M0–M3 tests continue passing without regression.
21. Full CI pipeline (`ruff`, `mypy`, `pytest`, `tsc`, `eslint`, `vitest`, `vite build`, Playwright E2E) passes against PostgreSQL 16.

---

## 10. Risk Register & Open Decisions

### 10.1 M4 Risk Register

| # | Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|---|
| **1** | **Cookie behavior across frontend/API origins** (`localhost:5173` vs `8000`, E2E `app.tuneflow.test:5173` vs `api.tuneflow.test:8000`, or `app.tuneflow.app` vs `api.tuneflow.app`) | High | High | Deploy production SPA and API on same-site subdomains (`https://app.tuneflow.app` + `https://api.tuneflow.app`) or behind a same-origin reverse proxy with `SameSite=Lax`; deliver `csrf_token` in `GET /auth/csrf` JSON body so frontend never relies on `document.cookie` across subdomains; ensure `credentials: "include"` on all API calls; treat cross-site deployments as out-of-scope unless separately reviewed with `SameSite=None; Secure`. |
| **2** | **CSRF token initialization & rotation races** | Medium | High | Fetch CSRF token lazily in `apiClient` before unsafe calls; rotate/invalidate `tuneflow_csrf` server-side on both login/register AND logout and clear in-memory token client-side; auto-retry once on `403 csrf_invalid` after refreshing `/auth/csrf`. |
| **3** | **Session revocation correctness** | Medium | High | Enforce `revoked_at IS NULL` and `expires_at > now` and `user.is_active` in one authoritative `AuthRepository.get_active_session_with_user` query; clear cookies on logout even if session already expired. |
| **4** | **Concurrent login & session rotation** | Low | Medium | Execute old-session revocation + new-session insert in one DB transaction; target only the current cookie's `token_hash` (not all user sessions), preventing cross-device logouts. |
| **5** | **In-memory rate limiter limitations** | Medium | Medium | Document `--workers 1` / single-instance MVP constraint (ADR-005); key login by IP + IP/email-hash; enforce `TRUSTED_PROXY_IPS` so `X-Forwarded-For` cannot be spoofed. |
| **6** | **Account enumeration** | Medium | Medium | Generic `401` on login + dummy Argon2id verification for unknown emails. Document registration `409` vs `202` trade-off below. |
| **7** | **Admin bootstrap security** | Low | High | No public admin signup endpoint; operator CLI `scripts/create_admin.py` reads password via `getpass.getpass()` (no CLI-arg passwords in shell history). |
| **8** | **Email normalization, legacy collisions, malformed emails & concurrent migration writes** | Medium | Medium | `0003_auth_constraints.py` takes `SHARE ROW EXCLUSIVE` lock (with `lock_timeout`) in one transaction, runs preflight checks for blank/malformed emails (missing domain, trailing `@`, multiple `@`, whitespace), `lower(btrim(email))` collisions, and blank `display_name` (aborting safely before normalizing); retain `uq_users_email` + `ck_users_email_normalized`; catch `IntegrityError` (`23505`) -> `409`. |
| **9** | **Password hashing CPU/memory DoS & cancelled-request semaphore leak** | Medium | High | Cap password length at `128` chars (never trimming/normalizing); benchmark latency/peak memory/concurrency & size multi-process RAM budget; run rate limits BEFORE Argon2id; run Argon2id in `asyncio.to_thread` with thread-owned semaphore release (`loop.call_soon_threadsafe`) so cancelled/timed-out requests keep permits reserved until the thread frees memory, failing fast with `503` + `Retry-After`. |
| **10** | **Preserving anonymous playback** | Low | High | Keep `POST /tracks/{id}/playback-url` CSRF-token-exempt (ADR-003/ADR-010), pass `skipCsrf: true` in `playback.ts`, keep `<PlayerBar />` outside `<Outlet />` and auth providers. |
| **11** | **Existing database schema compatibility** | Low | Medium | `users` and `sessions` already match M4 fields; `0003_auth_constraints.py` runs preflight validation and adds only safe `CHECK` constraints (retaining `uq_users_email`) with clean `downgrade()` and `alembic check` verification. |
| **12** | **Test fixture isolation** | Medium | Medium | Reset `app.state` rate limiters per fresh `create_app()` fixture, inject controllable clocks for rate-limit tests, and clear `get_settings.cache_clear()` in `monkeypatch` fixtures. |

### 10.2 Unresolved Decisions (Requiring Confirmation Before M4.1)

*(Distinguishing already-approved blueprint/ADR requirements from M4-specific recommended defaults.)*

| Decision Item | Approved Baseline | Recommended M4 Default | Alternative(s) |
|---|---|---|---|
| **1. Admin bootstrap mechanism** | No public admin registration endpoint (Blueprint §9.3 / Prompt §10). | Dedicated operator CLI `python -m scripts.create_admin` using `getpass.getpass()` (with `--promote-existing` flag). | Seeded dev-only admin in `scripts/seed.py` (rejected for prod risk; keep `seed.py` catalog-only). |
| **2. Profile-editable fields (`PATCH /users/me`)** | Update `display_name` / preferences (Blueprint §7.1). | Allow **only `display_name`** (`1..100` non-whitespace chars) in M4; reject extra fields (`extra="forbid"`). | Allow email changes (deferred: requires re-verification flow outside M4). |
| **3. Duplicate-registration response** | Unique normalized email enforced in PostgreSQL (Blueprint §6.3). | Return `409 Conflict` (`email_already_exists`: `"An account with this email already exists"`). | Return generic `202`/`200` pretending success (poor UX without email verification infrastructure). |
| **4. Password length policy** | Argon2id, no restrictive composition rules (Prompt §5). | **Minimum 12 chars, maximum 128 chars**, non-whitespace-only, no forced special/uppercase rules. | Minimum 8 or 10 chars (weaker against offline guessing) or 128+ max (risks Argon2id DoS). |
| **5. Session lifetime & `last_seen_at` write frequency** | `SESSION_TTL_HOURS=168` in `.env.example`; avoid DB write on every request (Prompt §6). | **Fixed 168-hour (7-day) TTL** from creation; update `last_seen_at` at most once every **300 seconds (5 min)**. | Sliding TTL extension on activity (increases complexity & write frequency). |
| **6. Rate-limit thresholds** | In-memory sliding-window on `/login` & `/register` (ADR-005). | Login: **10/60s per IP** + **5/900s per (IP + email-hash)**; Register: **5/900s per IP** (all env-configurable). | Tighter/looser thresholds or global account lock (global lock risks remote DoS on victim emails). |
| **7. Dev vs Prod cookie config** | `SESSION_COOKIE_SECURE=false` in `.env.example`; `HttpOnly`, `SameSite=Lax`, `Path=/`, no `Domain` (Blueprint §9.1). | `SESSION_COOKIE_SECURE=false` allowed **only** in `development`/`test`; **startup fails fast** in `production` if `SESSION_COOKIE_SECURE=false`. | Silently coercing `True` in prod (explicit startup failure prevents misconfigured deploys). |
