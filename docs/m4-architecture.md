# TuneFlow — Milestone M4 Architecture: Authentication, Sessions & Security Controls

**Milestone:** M4 — Authentication, Sessions & Security Controls
**Baseline:** `main` @ `15a12e25b500b371a059f2ebbaee4727271231f6`
**Status:** Complete (M4.1 + M4.2.1–M4.2.4 Implemented; Release Notes: [releases/m4.md](releases/m4.md))
**References:**
- [Implementation Roadmap](implementation-roadmap.md)
- [Architecture Decisions (ADRs)](architecture-decisions.md)
- [M4 Implementation Plan](m4-implementation-plan.md)
- [M4.2 Implementation Plan](m4.2-implementation-plan.md)
- [M4.1 Benchmark Report](m4.1-benchmark-report.md)
- [Risk Register](risk-register.md)
- [Technical Blueprint](TuneFlow_Technical_Blueprint.md)

---

## 1. Architectural Goals & Scope Boundaries

### 1.1 Objectives
1. **Opaque Server-Side Sessions:** Authenticate users with cryptographically random 256-bit tokens (`secrets.token_urlsafe(32)`) stored in `HttpOnly`, `SameSite=Lax`, `Path=/` (host-only) cookies while persisting only `SHA-256(token)` in PostgreSQL `sessions`.
2. **Argon2id Password Security:** Hash and verify passwords with Argon2id (`argon2-cffi`), normalize emails to lowercase before persistence and lookup, and enforce PostgreSQL uniqueness without leaking account existence on login.
3. **Signed Context-Bound Double-Submit CSRF + Origin Validation:** Protect all unsafe HTTP methods (`POST`, `PUT`, `PATCH`, `DELETE`)—excluding the intentionally non-mutating public `POST /api/v1/tracks/{track_id}/playback-url` endpoint—using an HMAC-SHA256 signed `tuneflow_csrf` cookie paired with `X-CSRF-Token`, bound to the caller's authentication context (`tuneflow_preauth_nonce` pre-login or `session.id` post-login), plus strict `Origin`/`Referer` checks.
4. **Single-Worker Sliding-Window Rate Limiting:** Reuse `backend/app/core/rate_limit.py` (`SlidingWindowRateLimiter` + `resolve_client_ip` with `TRUSTED_PROXY_IPS`) to rate-limit `/auth/login` and `/auth/register`.
5. **Server-Side RBAC:** Provide `get_optional_user`, `get_current_user`, and `require_admin` FastAPI dependencies enforcing `401`/`403` boundaries server-side while keeping self-registration strictly `listener`-only.
6. **Anonymous Discovery & Playback Preservation:** Keep Home, Search, Artist, Album, and published-track playback (`POST /tracks/{id}/playback-url` + `PlayerBar` single `<audio>`) 100% functional for anonymous visitors.

### 1.2 Explicit Non-Goals (Out of Scope for M4)
- No JWTs in `localStorage` or `sessionStorage`.
- No Redis or distributed cache/rate limiter (single-worker MVP per ADR-005).
- No microservices split (preserve modular monolith per ADR-001).
- No OAuth2 / social login, MFA, email verification, or password-reset email infrastructure.
- No M5 features (`liked_tracks`, `playlists`, `play_events`) or M6 features (`R2Storage`, `/admin` catalog/upload dashboard).

---

## 2. Architecture Diagrams

### 2.1 System Context Diagram

```mermaid
flowchart TB
  subgraph Browser["Browser (React 19 + TypeScript SPA)"]
    RQ["TanStack Query\n(authUser cache via /auth/me)"]
    CSRFMem["In-Memory CSRF Token\n(never in localStorage)"]
    Player["Zustand playerStore + <audio>\n(preserved in AppShell)"]
    Cookies["Browser Cookie Jar\n• tuneflow_session (HttpOnly)\n• tuneflow_preauth_nonce (HttpOnly)\n• tuneflow_csrf (HttpOnly, signed)"]
  end

  subgraph Backend["FastAPI Modular Monolith (--workers 1)"]
    CORS["CORSMiddleware\n(Exact FRONTEND_ORIGIN, credentials=True)"]
    SecCore["core/security.py\n(Argon2id, SHA-256, HMAC CSRF, Origin/Referer)"]
    RL["core/rate_limit.py\n(SlidingWindowRateLimiter + TRUSTED_PROXY_IPS)"]
    AuthMod["modules/auth/\n(/register, /login, /logout, /me, /csrf)"]
    UsersMod["modules/users/\n(/users/me GET/PATCH)"]
    CatalogPlay["Existing M1-M3 Modules\n(catalog, search, playback, media)"]
  end

  PG[("PostgreSQL 16\nusers, sessions (+ M1-M3 catalog)")]

  Browser -->|"HTTPS/HTTP JSON + Cookies + X-CSRF-Token"| CORS
  CORS --> AuthMod
  CORS --> UsersMod
  CORS --> CatalogPlay
  AuthMod --> SecCore
  AuthMod --> RL
  AuthMod --> PG
  UsersMod --> SecCore
  UsersMod --> PG
  CatalogPlay --> PG
```

### 2.2 Authentication Sequence Diagram (CSRF Init, Register/Login, Session Bootstrap, Logout)

```mermaid
sequenceDiagram
  autonumber
  actor User
  participant SPA as React SPA + apiClient
  participant API as FastAPI Auth Router
  participant RL as RateLimiter
  participant Sec as core/security.py
  participant PG as PostgreSQL (users, sessions)

  Note over SPA,API: 1. App Bootstrap
  SPA->>API: GET /api/v1/auth/me (credentials: include)
  API->>PG: Lookup SHA-256(tuneflow_session) + user
  alt No valid session
    API-->>SPA: 401 unauthenticated (User state = null)
  else Valid active session
    API-->>SPA: 200 AuthUserResponse
  end

  Note over SPA,API: 2. Pre-Auth CSRF Initialization & Login
  SPA->>API: GET /api/v1/auth/csrf
  API->>Sec: Generate preauth_nonce + HMAC(preauth:nonce, exp)
  API-->>SPA: 200 { csrf_token } + Set-Cookie: tuneflow_preauth_nonce, tuneflow_csrf

  User->>SPA: Submits email & password on /login
  SPA->>API: POST /api/v1/auth/login (Cookies + X-CSRF-Token + Origin)
  API->>Sec: Validate Origin/Referer + CSRF cookie == header + preauth HMAC
  API->>RL: Check IP limit & (IP + email_hash) limit
  API->>PG: SELECT user by lower(trim(email))
  API->>Sec: Verify Argon2id password_hash
  alt Invalid credentials or inactive user
    API-->>SPA: 401 invalid_credentials ("Invalid email or password")
  else Valid active user
    opt Existing tuneflow_session cookie present
      API->>PG: UPDATE sessions SET revoked_at = now() WHERE token_hash = ...
    end
    API->>Sec: Generate 256-bit token, SHA-256 hash, session-bound CSRF token
    API->>PG: INSERT INTO sessions (...)
    API-->>SPA: 200 AuthUserResponse + Set-Cookie: tuneflow_session + rotated tuneflow_csrf (clear preauth_nonce)
    SPA->>API: Invalidate ["auth", "me"] & refresh in-memory CSRF token
  end

  Note over SPA,API: 3. Logout
  User->>SPA: Clicks Sign Out
  SPA->>API: POST /api/v1/auth/logout (Cookies + X-CSRF-Token)
  API->>Sec: Validate Origin/Referer + session-bound CSRF
  API->>PG: UPDATE sessions SET revoked_at = now() WHERE id = current_session.id
  API-->>SPA: 204 No Content + Clear tuneflow_session & tuneflow_csrf cookies
  SPA->>SPA: Clear ["auth", "me"] cache + reset in-memory CSRF token
```

### 2.3 Session Lifecycle State Diagram

```mermaid
stateDiagram-v2
  [*] --> Anonymous: Initial Visit (no session cookie)
  Anonymous --> PreAuth: GET /auth/csrf (issues tuneflow_preauth_nonce + HMAC tuneflow_csrf)
  PreAuth --> Active: POST /auth/register or /auth/login (256-bit token, SHA-256 stored)
  Active --> Active: Request with valid cookie (throttled last_seen_at update >= 300s)
  Active --> Rotated: Subsequent POST /auth/login in same browser (old session revoked_at = now(), new row created)
  Active --> Revoked: POST /auth/logout (revoked_at = now(), cookies cleared)
  Active --> Expired: Clock passes expires_at (168h default)
  Active --> UserDeactivated: users.is_active = false (rejected with 401)
  Rotated --> [*]
  Revoked --> [*]
  Expired --> [*]
  UserDeactivated --> [*]
```

### 2.4 CSRF & Origin Validation Request Flow

```mermaid
flowchart TD
  Req["Incoming HTTP Request"] --> Method{"Safe Method?\n(GET, HEAD, OPTIONS)"}
  Method -->|Yes| Allow["Proceed to Route"]
  Method -->|No: POST/PUT/PATCH/DELETE| Exempt{"Exempt Public Route?\n(/tracks/{id}/playback-url)"}
  Exempt -->|Yes| OriginOnly["Validate Origin/Referer + JSON + Rate Limit\n(No CSRF token required per ADR-003/ADR-010)"]
  Exempt -->|No| OriginCheck["1. Validate Origin / Referer\n(Reject Origin: null or untrusted -> 403)"]
  OriginCheck --> PairCheck["2. Require X-CSRF-Token header & tuneflow_csrf cookie\nConstant-time compare_digest -> else 403"]
  PairCheck --> SigCheck["3. Verify HMAC-SHA256 signature with CSRF_SECRET\n& expiry -> else 403"]
  SigCheck --> HasSession{"Valid active session\npresent?"}
  HasSession -->|Yes| BindSess["4a. Verify CSRF context == 'session:' + session.id\n(Rejects pre-auth or cross-session tokens -> 403)"]
  HasSession -->|No| BindPre["4b. Require tuneflow_preauth_nonce cookie\nVerify CSRF context == 'preauth:' + nonce -> else 403"]
  BindSess --> Allow
  BindPre --> Allow
```

### 2.5 Authorization Dependency Flow (`get_optional_user`, `get_current_user`, `require_admin`)

```mermaid
flowchart LR
  Cookie["Request Cookie: tuneflow_session"] --> Opt["get_optional_user"]
  Opt -->|"Missing / invalid / expired / revoked / inactive"| NoneUser["Returns None"]
  Opt -->|"Valid active session + active user"| AuthContext["AuthContext(user, session)\n(throttled last_seen_at UPDATE)"]

  Opt --> Curr["get_current_user"]
  Curr -->|"None"| Err401["Raise AppError(401, 'unauthenticated')"]
  Curr -->|"AuthContext"| CurrUser["Returns AuthContext / User"]

  Curr --> Admin["require_admin"]
  Admin -->|"user.role != 'admin'"| Err403["Raise AppError(403, 'forbidden')"]
  Admin -->|"user.role == 'admin'"| AdminUser["Returns AuthContext / User"]
```

### 2.6 Frontend Authentication State Flow

```mermaid
flowchart TD
  Mount["App Mount -> AuthBootstrap / useAuthQuery"] --> FetchMe["GET /api/v1/auth/me\nqueryKey: ['auth', 'me']"]
  FetchMe -->|"200 User"| Authed["TanStack Query holds User\n(Never copied to Zustand)"]
  FetchMe -->|"401 unauthenticated"| Anon["authUser = null\n(Public catalog & playback remain active)"]

  UnsafeReq["Mutation: login / register / logout / patchProfile"] --> EnsureCsrf["Ensure in-memory CSRF token\n(Fetch GET /auth/csrf if missing)"]
  EnsureCsrf --> SendReq["fetch(credentials: 'include', X-CSRF-Token)"]
  SendReq -->|"Auth boundary success\n(login/register/logout)"| RotateFront["Clear/refresh in-memory CSRF token\nInvalidate/set ['auth', 'me'] cache"]
  SendReq -->|"401 on authenticated call"| SessionExpired["Clear ['auth', 'me'] -> null\nClear CSRF token -> Redirect /login?next=..."]
  SendReq -->|"403 csrf_invalid (stale token)"| RetryCsrf["Refresh GET /auth/csrf once & retry"]

  RouteGuard["ProtectedRoute\n(/account in M4; /library deferred to M5.5)"] --> CheckQuery{"['auth', 'me'] status"}
  CheckQuery -->|Loading| Spinner["Render loading skeleton"]
  CheckQuery -->|Unauthenticated| Redir["Navigate to /login?next=<safe_relative_path>"]
  CheckQuery -->|Authenticated| RenderOutlet["Render protected <Outlet />"]
```

---

## 3. Core Architectural Decisions

### 3.1 Signed Context-Bound Double-Submit CSRF (`tuneflow_csrf` + `X-CSRF-Token`)

To satisfy both the Double-Submit Cookie contract (`tuneflow_csrf` cookie + `X-CSRF-Token` header) and ADR-003 (rejecting naive unsigned Double-Submit cookies vulnerable to sibling-subdomain cookie injection and cross-context replay):

1. **Token Format:** `{context_type}.{expires_unix}.{nonce_or_id_tag}.{hmac_hex}` (or base64url payload + HMAC-SHA256 signature using `CSRF_SECRET`).
   - Specifically: `payload = f"{ctx_tag}:{expires_at}:{jti}"` and `sig = hmac.new(csrf_secret, payload, sha256).hexdigest()`, encoded cleanly as `f"{payload}.{sig}"`.
   - `ctx_tag` is bound via a keyed HMAC digest (never exposing raw `session_id` or raw nonce in the client-visible token) of either:
     - `session:{session.id}` when authenticated, or
     - `preauth:{tuneflow_preauth_nonce}` when anonymous.
2. **Cookies Returned by `GET /api/v1/auth/csrf` (Idempotent Across Tabs):**
   - Inspects raw `Cookie` headers first (`detect_duplicate_cookies`); duplicate `tuneflow_session`, `tuneflow_csrf`, or `tuneflow_preauth_nonce` names are rejected (`403 csrf_invalid`).
   - **When anonymous:** If a valid `tuneflow_preauth_nonce` AND matching unexpired `tuneflow_csrf` (`> 60s` remaining TTL) are already present, **reuses both** without rotating (preventing Tab 2 from invalidating Tab 1). Otherwise generates missing/invalid nonce (`128`-bit URL-safe) and mints a fresh `"p"` token. Both set `HttpOnly=True`, `SameSite=Lax`, `Path=/`, `Secure` in prod, host-only (no `Domain`), `Max-Age=3600`.
   - **When authenticated:** If a valid unexpired `tuneflow_csrf` (`> 60s` remaining TTL) bound to `session:{session.id}` is already present, **reuses it** without overwriting the cookie; otherwise mints a fresh `"s"` token. Returns `{ "csrf_token": "<signed_token>" }` with `Cache-Control: no-store`.
3. **Host-Only Cookies & Cross-Subdomain CSRF Token Delivery (`GET /auth/csrf`):**
   - Because `tuneflow_session`, `tuneflow_preauth_nonce`, and `tuneflow_csrf` omit the `Domain` attribute, browsers scope them strictly as **host-only cookies on the API origin** (for example, `api.tuneflow.app`, `localhost:8000`, or E2E `api.tuneflow.test:8000`).
   - Consequently, frontend JavaScript executing on a separate SPA subdomain (for example, `app.tuneflow.app` or E2E `app.tuneflow.test:5173`) **cannot and must never attempt to** read `document.cookie` to inspect or extract `tuneflow_csrf`.
   - Instead, `apiClient` obtains the CSRF token exclusively over HTTPS/HTTP JSON via `GET /api/v1/auth/csrf` (`credentials: "include"`, `Cache-Control: no-store`, CORS `Access-Control-Allow-Credentials: true` for exact `FRONTEND_ORIGIN`):
     1. The API sets the host-only `HttpOnly` cookie(s) (`tuneflow_preauth_nonce` + `tuneflow_csrf` when anonymous, or session-bound `tuneflow_csrf` when authenticated) on the API origin and returns `{ "csrf_token": "<signed_token>" }` in the JSON body.
     2. The SPA stores `csrf_token` **solely in JavaScript module memory** (never `localStorage`, `sessionStorage`, or `document.cookie`) and attaches it as the `X-CSRF-Token` header on unsafe methods (`POST`, `PUT`, `PATCH`, `DELETE`, except the route-specific `skipCsrf` exemption on `POST /tracks/{id}/playback-url`).
     3. The browser automatically attaches the API-host-only cookies (`tuneflow_csrf`, `tuneflow_preauth_nonce`, `tuneflow_session`) on subsequent `credentials: "include"` requests to the API origin.
   - During validation, the server scans raw `Cookie` headers first (`detect_duplicate_cookies` rejecting duplicate protected cookie names), then enforces **both** Double-Submit equality (`hmac.compare_digest(header_token, cookie_token)`) **and** HMAC-SHA256 signature + DB-backed context binding (`session.id` via `get_optional_auth_context` for revocation safety, or `tuneflow_preauth_nonce` with 0 DB queries when anonymous).
4. **Rotation on Auth State Changes (Login, Register & Logout):**
   - **On `POST /auth/register` and `POST /auth/login`:** Delete `tuneflow_preauth_nonce`, issue the new `tuneflow_session` cookie, and rotate `tuneflow_csrf` to a fresh **session-bound** token tied to the new `session.id`. Any prior pre-auth CSRF token or prior-session CSRF token is immediately invalidated (`403`) once the new session takes effect. Because the SPA cannot read the rotated host-only `tuneflow_csrf` cookie via `document.cookie`, `apiClient` immediately clears its in-memory `csrf_token` upon auth completion and fetches the rotated session-bound token via `GET /api/v1/auth/csrf` before the next unsafe request (or eagerly on auth mutation success).
   - **On `POST /auth/logout`:** Revoke the current session (`revoked_at = now_utc`), clear `tuneflow_session`, and **rotate/clear CSRF context** (clear the session-bound `tuneflow_csrf` and `tuneflow_preauth_nonce` cookies using matching `Path=/`, `SameSite=Lax`, `Secure`, `HttpOnly` attributes). Any replay of the previous session-bound CSRF token is rejected (`403`), and the SPA immediately resets its in-memory `csrf_token` so the next unauthenticated mutation fetches a fresh pre-auth pair via `GET /auth/csrf`.

5. **Deployment Topology & SameSite Cookie Strategy:**
   - **Required MVP Production Topology:** Deploy the SPA and FastAPI API on **same-site subdomains** (**`https://app.tuneflow.app`** and **`https://api.tuneflow.app`**) or behind a **same-origin reverse proxy** (`https://app.tuneflow.app` + `https://app.tuneflow.app/api/v1`). For HTTP same-site subdomain Playwright E2E, use **`http://app.tuneflow.test:5173`** and **`http://api.tuneflow.test:8000`** (note: Chromium treats `app.localhost` and `api.localhost` as cross-site because `.localhost` lacks a registrable parent domain in RFC 6265bis, whereas `tuneflow.test` shares eTLD+1 identically to `tuneflow.app`). Under same-site/same-origin hosting (and on same-host `localhost`/`127.0.0.1` ports in local dev), `SameSite=Lax`, `HttpOnly`, `Secure` (prod), `Path=/`, host-only (no `Domain` attribute) cookies are transmitted reliably by browsers on `fetch(..., { credentials: "include" })`.
   - **Cross-Site Deployment Boundary:** Deploying the SPA and API on different registrable sites (e.g., `https://app.vercel.app` and `https://api.fly.dev`) is cross-site and blocks `SameSite=Lax` cookies on XHR/`fetch`. Any future cross-site deployment requires a **separately reviewed `SameSite=None; Secure` strategy** (with Safari/third-party cookie implications evaluated explicitly).

6. **Strict Route-Specific Exemption (`POST /api/v1/tracks/{track_id}/playback-url`):**
   - `POST /api/v1/tracks/{track_id}/playback-url` is the **sole** route-specific CSRF-token exemption in TuneFlow (ADR-003 / ADR-010) because it is non-mutating and required for anonymous playback. This exemption is bound strictly to that single endpoint (never a global `POST` bypass or path-prefix wildcard) and **preserves** strict `Origin`/`Referer` validation (`validate_origin_and_referer`), `Content-Type: application/json` + empty/`{}` body checks, and trusted-proxy-aware rate limiting.

### 3.2 Origin / Referer & CORS Architecture

- **Shared Origin Validator:** Extract `_normalize_origin` and `validate_origin_and_referer` from `backend/app/modules/playback/router.py` into `backend/app/core/security.py` so both M2 playback and M4 CSRF share one implementation.
- **Rules:**
  - If `Origin` header is present: normalize to `scheme://netloc` (lowercased); reject `"null"` or any value not in configured `allowed_origins` with `403` (`origin_not_allowed`).
  - Else if `Referer` header is present: normalize its `scheme://netloc`; reject any value not in `allowed_origins` with `403` (`origin_not_allowed`).
  - If neither `Origin` nor `Referer` is present: for CSRF-protected endpoints, the signed Double-Submit cookie + `X-CSRF-Token` check still enforces browser-origin safety (and non-browser API tests without `Origin` still succeed when presenting valid cookies + CSRF header).
- **CORS (`backend/app/main.py`):**
  - Already configured with `allow_origins=[settings.frontend_origin]`, `allow_credentials=True`, `allow_methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]`, `allow_headers=["Content-Type", "X-CSRF-Token", "X-Request-ID"]`, updated in M4.2 to add `"Retry-After"` to `expose_headers=["Content-Range", "Accept-Ranges", "Content-Length", "Retry-After"]` so cross-origin SPAs can read rate-limit retry delays.
  - Add a `Settings` validator forbidding `"*"` in `frontend_origin` / `cors_allowed_origins` because `allow_credentials=True` is active.
  - **CORS is never treated as a substitute for CSRF**: simple requests or non-preflighted requests bypass CORS preflight checks, so CSRF + Origin validation must enforce server-side rejection.

### 3.3 Password Hashing, Resource Protection & Email Normalization

- **Argon2id (`argon2-cffi`) & Resource Protection:**
  - **Parameters & Required Pre-Implementation Benchmark:** Baseline `argon2.PasswordHasher(time_cost=3, memory_cost=65536, parallelism=4, hash_len=32, salt_len=16, type=argon2.Type.ID)` (`64 MiB` memory, 3 iterations, 4 lanes — OWASP Password Storage Cheat Sheet baseline). Before finalizing M4.1 parameters, **benchmark and record** on target dev, CI, and production-equivalent container hardware:
    1. **Latency:** single-call `hash()` and `verify()` median, p95, and p99 (target ~50–250 ms).
    2. **Peak Memory:** RSS / working-set growth per operation (~64 MiB) and at saturated concurrency (`ARGON2_MAX_CONCURRENCY`).
    3. **Concurrency Scaling:** throughput and `/health/live` event-loop responsiveness from `1` up to `ARGON2_MAX_CONCURRENCY` and under saturation (`> ARGON2_MAX_CONCURRENCY`).
    - **Multi-Process Memory Budget:** Peak Argon2 working RAM scales across workers and replicas as `workers_per_container * ARGON2_MAX_CONCURRENCY * memory_cost` (plus `R` replicas across a cluster, alongside ~100–200 MiB baseline Python/SQLAlchemy RSS per worker). For example, `1` worker × `4` slots × `64 MiB` = `256 MiB` Argon2 peak (safe for a 512 MiB container), whereas `2` workers × `4` slots × `64 MiB` = `512 MiB` Argon2 alone. If deploying on constrained RAM or `>1` worker post-MVP, reduce `ARGON2_MAX_CONCURRENCY` or tune `memory_cost`/`time_cost` while staying above OWASP minimums (`memory_cost >= 19456` KiB, `time_cost >= 2`).
  - **Off-Event-Loop Execution:** Execute every `hash()` and `verify()` inside `await asyncio.to_thread(...)` so CPU/memory-hard Argon2id work never blocks FastAPI's asyncio event loop (keeping `/health/live`, `/health/ready`, catalog, and media streaming responsive).
  - **Thread-Lifetime-Bound Concurrency Permit (`asyncio.Semaphore` + Cancellation/Timeout Safety):**
    - Guard Argon2id `hash()`/`verify()` calls with a process-local `asyncio.Semaphore(settings.argon2_max_concurrency)` (default `4`).
    - **Acquire Phase:** Wait for a permit with `await asyncio.wait_for(semaphore.acquire(), timeout=settings.argon2_acquire_timeout_seconds)` (default `2.0`s). If the wait times out, **fail fast** without queuing unbounded memory-heavy tasks by returning **`503 Service Unavailable`** (`code: "auth_service_busy"`) with a `Retry-After` header. If the request is cancelled while waiting to acquire, `acquire()` aborts cleanly without holding a permit.
    - **Execution Phase (Permit Held Until Thread Completes):** Because `asyncio.to_thread()` runs native C-extension work inside a worker thread that **cannot be killed preemptively** if the HTTP client disconnects (`asyncio.CancelledError`) or an execution timeout fires, the coroutine **must never** release the semaphore in a coroutine-level `finally:` block before the thread returns. Instead, bind permit release to the worker thread itself (`loop.call_soon_threadsafe(semaphore.release)` inside the thread wrapper's `finally:` block, releasing synchronously only if scheduling `to_thread()` itself fails). That guarantees:
      1. The semaphore slot stays reserved until the `argon2-cffi` thread finishes and frees its 64 MiB allocation—preventing connect/disconnect floods from bypassing memory bounds.
      2. If the client disconnects (`CancelledError`) or an outer execution timeout (`argon2_execution_timeout_seconds`) expires while hashing is executing, the request stops awaiting and returns/aborts cleanly (`503`/`504` on timeout, logged without secrets) while the thread drains cleanly and releases its slot upon actual completion.
    - **Process Scope vs Multi-Process/Replica Scope:** `asyncio.Semaphore` bounds concurrency **per worker process** (matching TuneFlow's single-worker `--workers 1` MVP topology per ADR-005). In any future multi-worker (`W > 1`) or multi-replica (`R > 1`) deployment, global Argon2 concurrency becomes `W * R * ARGON2_MAX_CONCURRENCY` and must be budgeted against per-container RAM alongside shared Redis/WAF rate limiting.
  - **Rate Limiting Before Verification:** `POST /auth/login` and `POST /auth/register` execute schema validation (`max_length=128`), `Origin`/CSRF checks (`403`), and sliding-window rate limiting (`429`) **strictly before** any database lookup or Argon2id hash/verify call (including dummy verification on unknown emails).
  - **Transparent Upgrade:** Support `check_needs_rehash(password_hash)` on successful login.
- **Password Input Policy (Exact Byte/Character Preservation):**
  - Minimum length: `12` characters; maximum length: `128` characters (prevents Argon2id CPU/memory DoS on oversized payloads).
  - **Never trim, lowercase, or Unicode-normalize submitted passwords** (`password` must pass verbatim to Argon2id `hash()` and `verify()`, preserving leading, trailing, and internal whitespace and exact case).
  - Reject all-whitespace passwords (`if not password.strip():`) without mutating `password`, and avoid arbitrary character-class composition rules. Never log passwords or `password_hash`.
- **Accepted Email Validation Policy (Implemented in M4.1):**
  - Application (`NormalizedEmail` in `modules/auth/schemas.py` + `validate_canonical_email` in `core/security.py`) and Database (`ck_users_email_normalized` in `0003_auth_constraints.py` + `models/user.py`) enforce 100% parity (verified over a 44-case corpus): ASCII-only, trimmed (`btrim`), lowercase, `3..254` total chars, local-part `1..64` chars (dot-atom, no quotes or consecutive/leading/trailing dots), domain `1..253` chars (LDH labels `1..63`, TLD >= 2 letters or `xn--...`), and rejection of RFC 2606/6761 reserved TLDs (`arpa|invalid|local|localhost|onion|test`).
  - Migration `0003_auth_constraints.py` freezes these rules locally with zero `app.*` imports, acquires `LOCK TABLE users IN SHARE ROW EXCLUSIVE MODE`, aborts safely on malformed emails, case-insensitive collisions, or blank `display_name`, and retains `uq_users_email` + `ck_users_email_normalized` without redundant unique indexes.
  - Handle concurrent duplicate registration races safely by catching `sqlalchemy.exc.IntegrityError` (SQLSTATE `23505`) and returning `409 Conflict` (`email_already_exists`).

### 3.4 Session Creation, Validation, Rotation & Throttled `last_seen_at`

- **Entropy & Storage:** `raw_token = secrets.token_urlsafe(32)` (256 bits). Store `token_hash = hashlib.sha256(raw_token.encode("ascii")).hexdigest()` (`CHAR(64)`).
- **Validation Checklist (in `AuthService.resolve_session`):**
  1. Cookie `tuneflow_session` present and non-empty (sanity length check <= 128 chars).
  2. Compute SHA-256 hex digest.
  3. Query `sessions` joined with `users` where `Session.token_hash == token_hash`.
  4. Verify `session is not None`.
  5. Verify `session.revoked_at is None`.
  6. Verify `session.expires_at > now_utc`.
  7. Verify `user is not None` and `user.is_active is True`.
  8. If `(now_utc - session.last_seen_at) >= timedelta(seconds=settings.session_last_seen_update_interval_seconds)` (default `300` seconds), update `session.last_seen_at = now_utc` and commit; otherwise avoid any DB write on read requests.
- **Concurrent-Device Behavior & Rotation:**
  - Users can hold concurrent active sessions across multiple browsers/devices.
  - On `POST /auth/login`: if the incoming request already carries a valid `tuneflow_session` cookie, **revoke only that current browser session** (`revoked_at = now_utc`) in the same DB transaction that creates the new session. Unrelated sessions on other devices remain active.
  - On `POST /auth/logout`: revoke only the current session (`revoked_at = now_utc`), clear cookies with identical attributes (`httponly`, `secure`, `samesite="lax"`, `path="/"`), and remain idempotent (`204 No Content`) on repeat logout requests when paired with valid `Origin`/CSRF checks.

### 3.5 In-Memory Rate Limiting Architecture & Limitations

- Reuse `SlidingWindowRateLimiter` and `resolve_client_ip` from `backend/app/core/rate_limit.py`, adding `normalize_rate_limit_ip` (IPv4 `/32`, IPv6 `/64` except `::1`) and bounded `RATE_LIMIT_MAX_TOTAL_BUCKETS=20_000` partitioned across all 6 limiters (~`16.70 MiB` measured) which prunes stale entries first, **never evicts active buckets**, and fails closed (`503` + `Retry-After`) for unseen keys when capacity remains exhausted (preserving existing active rate-limit state).
- **Scopes & Keying (IP rate limit executes strictly before session DB lookup & CSRF):**
  - `POST /auth/login`:
    - Limiter A (IP window): key `f"login:ip:{ip_bucket}"`, default **10 requests / 60s** (runs before session DB lookup & `require_csrf`).
    - Limiter B (IP + hashed email window): key `f"login:ip_acct:{ip_bucket}:{email_hmac_prefix}"`, default **5 requests / 900s (15 min)** (runs after email normalization, before `AuthService` DB user lookup & Argon2id). Using `hmac.new(rate_limit_key_secret, normalized_email, sha256).hexdigest()[:24]` with dedicated **`RATE_LIMIT_KEY_SECRET`** (never `CSRF_SECRET`) prevents storing raw email PII in memory buckets while decoupling cryptographic domains.
  - `POST /auth/register`:
    - Limiter C (IP window): key `f"register:ip:{ip_bucket}"`, default **5 requests / 900s (15 min)** (runs before session DB lookup & `require_csrf`).
  - `POST /auth/logout`:
    - Limiter D (IP window): key `f"logout:ip:{ip_bucket}"`, default **10 requests / 60s** (runs before session DB lookup & `require_csrf`).
  - `GET /auth/csrf`:
    - Limiter E (IP window): key `f"csrf:ip:{ip_bucket}"`, default **60 requests / 60s**.
- **Proxy Trust:** Forwarded headers (`X-Forwarded-For`, `Forwarded`) are trusted **only** when `request.client.host` falls within `TRUSTED_PROXY_IPS` (already implemented and tested in `core/rate_limit.py`).
- **Response:** `429 Too Many Requests` via `build_rate_limit_response(retry_after_seconds)` with `Retry-After` header and standard `ErrorResponse` JSON.
- **Process-Local Limitation (ADR-005):** Counters live in `app.state` memory (`dict` + `asyncio.Lock`). Appropriate for TuneFlow's single-worker MVP (`uvicorn --workers 1`), **not** shared across multiple workers, containers, or restarts. Scaling beyond 1 worker/instance requires Redis or edge WAF rate limiting.

### 3.6 Role-Based Access Control (RBAC) & Admin Provisioning

- Roles: `listener` (default on self-registration; server-enforced, never accepted from client payload) and `admin`.
- Dependencies:
  - `get_current_user`: requires valid active session + active user -> `401` otherwise.
  - `require_admin`: depends on `get_current_user`, verifies `user.role == "admin"` -> `403` (`forbidden`) otherwise.
- **Admin Provisioning Strategy:**
  - **No public admin registration endpoint.**
  - Provide an operator CLI (`python -m scripts.create_admin`) that reads `--email` and prompts securely via `getpass.getpass()` (never passing plaintext passwords as shell command-line arguments in shell history), normalizes email, validates password length, hashes with Argon2id, and creates (or with explicit `--promote-existing` flag, promotes) an `admin` user in PostgreSQL.
  - Future M6 `/api/v1/admin/*` routes will mount `dependencies=[Depends(require_admin)]` at the router or endpoint level.
  - M4 tests `require_admin` via unit tests AND a test-only dynamic route mounted on the test FastAPI `app` instance inside `tests/api/`, with zero fake admin routes in production code.

---

## 4. Security & Threat Model

| # | Threat | Attack Vector / Risk | M4 Security Control & Mitigation |
|---|---|---|---|
| **T-01** | **Brute-force login** | Automated password guessing against `/auth/login` | Dual sliding-window rate limits (`10/min` per IP + `5/15min` per IP+email-hash) returning `429` + `Retry-After`; trusted-proxy IP resolution (`TRUSTED_PROXY_IPS`); Argon2id computational cost slows per-attempt throughput. |
| **T-02** | **Account enumeration** | Distinguishing registered vs unregistered emails via error message or response timing | `POST /auth/login` returns identical `401` (`invalid_credentials`: `"Invalid email or password"`) for unknown email, wrong password, and inactive user (`is_active=false`), AND executes a dummy Argon2id `verify()` on unknown email so response timing stays constant (~50–150ms). Registration `409` vs `201` trade-off is documented explicitly in §10 of the implementation plan. |
| **T-03** | **Password database compromise & Argon2id resource exhaustion** | SQL dump leak, concurrent Argon2id flooding, or client connect/disconnect cancellation bypassing semaphore bounds | Passwords hashed solely with Argon2id (`time_cost=3`, `64 MiB`, `parallelism=4`, random 16-byte salt), capped at `128` chars, executed via `asyncio.to_thread()`, bounded by per-process `asyncio.Semaphore` whose permit stays reserved until thread completion (even on `CancelledError`/timeout, failing fast with `503` + `Retry-After` on acquire saturation), and rate-limited before verification. Plaintext passwords are never normalized, persisted, or logged. |
| **T-04** | **Session theft** | XSS or network sniffing attempting to steal session token | Raw 256-bit token is sent **only** in an `HttpOnly`, `SameSite=Lax`, `Path=/`, host-only cookie (`Secure=true` enforced in production). Never returned in JSON or stored in `localStorage`/`sessionStorage`. |
| **T-05** | **Session fixation** | Attacker pre-sets or retains a known session ID across victim login | Sessions are server-generated (`secrets.token_urlsafe(32)`) strictly on authentication; `POST /auth/login` always mints a brand-new `Session` row + token and revokes any pre-existing browser session cookie; `tuneflow_preauth_nonce` is cleared and CSRF rotates on login. |
| **T-06** | **Session replay** | Re-using an intercepted or previously logged-out session cookie | Only `SHA-256(token)` is stored; `POST /auth/logout` sets `revoked_at = now()`; every request checks `revoked_at IS NULL` and `expires_at > now()`. |
| **T-07** | **Expired sessions** | Stale cookie used past 168h lifetime | Server enforces `sessions.expires_at > now_utc` on every lookup; expired sessions are rejected with `401` and never auto-extended past hard TTL; periodic cleanup removes expired rows. |
| **T-08** | **Revoked sessions & deactivated accounts** | User logged out or admin set `users.is_active = false` while cookie still exists in browser | Validation joins/checks both `sessions.revoked_at IS NULL` and `users.is_active IS TRUE`; deactivated users are immediately rejected with `401` across all existing sessions. |
| **T-09** | **CSRF & duplicate/shadowed cookies** | Cross-site forged `POST`/`PATCH`/`DELETE`, sibling-subdomain cookie injection, multi-tab overwrite, or duplicate shadowed cookies | Raw `Cookie` duplicate detection (`403`/`401`), idempotent `GET /auth/csrf`, signed Double-Submit `tuneflow_csrf` cookie + `X-CSRF-Token` header (`hmac.compare_digest` + HMAC-SHA256 with `CSRF_SECRET` + DB-validated `session.id` or `HttpOnly` host-only `tuneflow_preauth_nonce`) + `Origin`/`Referer` check. |
| **T-10** | **XSS & token exposure** | Injected script reading auth credentials or calling APIs | React auto-escaping, zero `dangerouslySetInnerHTML`, `HttpOnly` cookies keep `tuneflow_session` and `tuneflow_preauth_nonce` unreadable to JS, no secrets in `localStorage`/`sessionStorage`; restrictive CSP planned in M7. |
| **T-11** | **Cookie misconfiguration or cross-site blocking** | Cookie sent over HTTP in prod, exposed to JS, scoped too broadly via `Domain`, or blocked cross-site | `Settings` fails fast on startup if `APP_ENV=production` and `SESSION_COOKIE_SECURE=false` or `CSRF_SECRET` is weak/placeholder; `HttpOnly=True`, `SameSite=Lax`, `Path=/`, no `Domain` attribute enforced centrally; production SPA+API require same-site subdomains or reverse proxy (cross-site requires separate `SameSite=None; Secure` review). |
| **T-12** | **CORS misconfiguration** | Wildcard `*` with credentials or arbitrary reflected `Origin` | `CORSMiddleware` configured with explicit `allow_origins` (validated non-wildcard) and `allow_credentials=True`; `allow_headers` restricted to `Content-Type`, `X-CSRF-Token`, `X-Request-ID`. |
| **T-13** | **Untrusted `Origin` / `Referer`** | Cross-origin requests, sandboxed `Origin: null`, or spoofed forms | Shared `validate_origin_and_referer` in `core/security.py` normalizes `scheme://netloc` and rejects `Origin: null` and any non-allowlisted `Origin`/`Referer` with `403 origin_not_allowed`. |
| **T-14** | **Privilege escalation** | Listener calling admin APIs or elevating self via profile update | `require_admin` validates `user.role == 'admin'` server-side; `PATCH /users/me` uses an explicit allowlisted Pydantic schema (`display_name` only—never `role`, `is_active`, or `id`). |
| **T-15** | **Role injection during registration** | Client sending `{"role": "admin"}` in `POST /auth/register` | Registration schema ignores/forbids extra fields or hardcodes `role="listener"` in `AuthService.register()` regardless of payload; admin accounts can only be provisioned via operator CLI. |
| **T-16** | **IDOR in future user-owned endpoints (M5)** | Supplying another user's `user_id` or `owner_id` in request body/params | `get_current_user` derives authoritative `user.id` strictly from the validated server-side session; future M5 endpoints (`playlists`, `liked_tracks`, `play_events`) must scope queries by `current_user.id` and never accept `user_id`/`owner_id` from client payloads. |
| **T-17** | **Sensitive information in logs** | Logging passwords, `password_hash`, raw session tokens, `Cookie`/`Set-Cookie`, or CSRF tokens in app or non-propagating Uvicorn handlers | Auth services/routers log only non-secret event metadata (`user_id` UUID, normalized event outcome, `request_id`); `core/logging.py` `SensitiveDataFilter` scrubs `=` and `:` patterns across `root`, `uvicorn`, `uvicorn.error`, `uvicorn.access`, and all handlers; `RequestValidationError` handler never echoes `input` values. |
