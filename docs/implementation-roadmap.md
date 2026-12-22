# TuneFlow — Milestone Implementation Roadmap

**Phase:** Active Implementation (M0–M4 Complete; M5 In Progress [M5.1–M5.4 Complete, M5.5–M5.6 Pending]; M6–M8 Planned)
**Source of Truth:** [TuneFlow_Technical_Blueprint.md](TuneFlow_Technical_Blueprint.md)

---

## 1. MVP vs. Postponed Features

| Feature Area | MVP (Milestones M0–M8) | Postponed (Phase 2+) |
|---|---|---|
| **Catalog & Discovery** | Browse home, artists, albums, genres, tracks; draft/published/archived visibility | Curated editorial banners, personalized "Made For You" feeds |
| **Search** | PostgreSQL Full-Text Search (`tsvector` + GIN) with prefix/exact ranking & pagination | `pg_trgm` typo tolerance (only if needed), semantic vector search (`pgvector`) |
| **Audio Playback** | Persistent `<audio>` player across SPA navigation, **anonymous playback of published tracks** (non-mutating `/playback-url`: CSRF-exempt, strict `Origin` + JSON + rate limit), **MP3 (`audio/mpeg`)** MVP format, play/pause/seek/volume/mute, queue, shuffle, repeat (`off/all/one`), HTTP Range (`200`/`206`/`416`) | AAC/M4A (after cross-browser codec & container verification), gapless crossfade, equalizer, lyrics sync, lossless/FLAC transcoding, HLS/DASH |
| **Authentication & Security** | Email/password register & login, Argon2id, opaque `HttpOnly` cookie sessions, **signed context-bound Double-Submit CSRF** (`tuneflow_csrf` + `X-CSRF-Token` bound to `session.id` or short-lived `HttpOnly` host-only `tuneflow_preauth_nonce`, rotated on login) + strict `Origin` check, RBAC (`listener`/`admin`), single-worker/single-instance in-memory rate limiting with **`TRUSTED_PROXY_IPS`** allowlist | OAuth2/Social login (Google/GitHub), email verification, password reset via email, MFA, Redis/edge rate limiting |
| **Library & Playlists** | Like/unlike tracks, **private playlists** (owner-only), **public playlists accessible by UUID URL** (`/playlists/{id}`), playlist CRUD, add/remove/reorder tracks (no duplicates, positive-offset transaction), best-effort recently played history | Custom sharing slugs, public playlist discovery/browse feeds, playlist followers, collaborative playlists, saved albums |
| **Media & Admin** | Local filesystem adapter + Cloudflare R2 direct presigned upload/download (MP3 audio <= 50 MB + artwork <= 5 MB), `HEAD` + ranged `GET` + **FFprobe + bounded FFmpeg decode pass** (audio) + **Pillow** (artwork dimensions & bomb check), `rejected` upload cleanup, non-empty HTTP/HTTPS license enforcement | Background audio transcoding worker (FFmpeg), waveform peak generation, automated loudness normalization |
| **Recommendations / AI** | None in MVP (per Blueprint §1.3) | Audio embeddings (CLAP/Essentia), `pgvector` similarity, hybrid recommender with offline NDCG/Recall evaluation |
| **Infrastructure** | Docker Compose (Postgres), GitHub Actions CI, **1 worker / 1 instance FastAPI** + static SPA | Redis cache/rate-limiter, multi-worker/multi-instance scaling, CDN edge caching, Sentry/OpenTelemetry |

---

## 2. Milestone Breakdown (M0–M8)

Build strictly one milestone at a time. Each milestone ends with passing tests, a short summary, and a clean Git commit.

---

### Milestone M0 — Foundation & CI Baseline
- **Objective:** Establish a reproducible monorepo skeleton with PostgreSQL, FastAPI health checks, React/Vite shell, and automated CI.
- **Scope:**
  - Initialize `backend/` (FastAPI, Pydantic Settings, structured JSON logging, request-ID middleware, unified error handler, `/health/live`, `/health/ready`).
  - Initialize `frontend/` (React, TypeScript `strict: true`, Vite, Tailwind CSS, shadcn/ui base setup, React Router shell).
  - Add `docker-compose.yml` (PostgreSQL 16 with healthcheck + persistent volume), `.env.example`, `.gitignore`, and `.github/workflows/ci.yml`.
- **Files / Modules Affected:**
  - `docker-compose.yml`, `.env.example`, `.gitignore`, `.github/workflows/ci.yml`
  - `backend/pyproject.toml`, `backend/alembic.ini`, `backend/app/main.py`, `backend/app/core/{config,database,errors,logging}.py`, `backend/app/api/v1/router.py`
  - `frontend/package.json`, `frontend/tsconfig.json`, `frontend/vite.config.ts`, `frontend/src/app/{App,routes,ErrorBoundary}.tsx`
- **Dependencies:** None (first milestone).
- **Acceptance Criteria:**
  - `docker compose up -d` starts healthy PostgreSQL.
  - `GET /api/v1/health/live` returns `200`; `GET /api/v1/health/ready` verifies DB connectivity and returns `200` (without leaking secrets).
  - Frontend dev server renders the TuneFlow app shell with zero TypeScript errors.
  - CI pipeline runs backend lint/test and frontend typecheck/test/build on push.
- **Required Tests:**
  - Backend: `GET /health/live` returns `200`, `GET /health/ready` returns `200` (and `503` when DB is unreachable).
  - Frontend: App shell smoke test renders without crashing.
- **Expected Deliverables:** Working local dev environment, passing CI skeleton, clean initial commit.

---

### Milestone M1 — Database Schema & Catalog Read APIs
- **Objective:** Model core entities in PostgreSQL, seed license-cleared demo data, and expose public catalog browsing endpoints and UI.
- **Scope:**
  - Create SQLAlchemy 2.0 models and initial Alembic migration for `users`, `sessions`, `artists`, `albums`, `album_artists`, `tracks`, `track_artists`, `genres`, `track_genres`.
  - Add explicit PostgreSQL `CHECK` constraint on `tracks` publication requiring `IS NOT NULL` and `> 0` for `duration_ms` and `size_bytes`, plus `IS NOT NULL` and **non-empty (`length(btrim(...)) > 0`)** for `audio_key`, `license_name`, `license_url`, and `attribution` whenever `status = 'published'`.
  - Implement `catalog` module (repositories, services, schemas, `/home`, `/tracks`, `/tracks/{id}`, `/albums`, `/albums/{id}`, `/artists`, `/artists/{id}`, `/genres`) returning multi-artist credits at both album and track levels.
  - Enforce `status = 'published'` filtering on every public query; drafts/archived tracks and parent albums/artists with zero published tracks are excluded.
  - Build deterministic seed script with license-cleared MP3 demo metadata (including multi-artist album & track examples).
  - Build frontend Home, Artist Detail, and Album Detail views with TanStack Query (loading skeletons, empty states, error/retry states).
- **Files / Modules Affected:**
  - `backend/alembic/versions/0001_initial_catalog.py`
  - `backend/app/models/{user,session,catalog}.py`, `backend/app/modules/catalog/*`, `backend/scripts/seed.py`
  - `frontend/src/shared/api/*`, `frontend/src/features/home/*`, `frontend/src/features/catalog/*`
- **Dependencies:** M0.
- **Acceptance Criteria:**
  - Clean migration runs from an empty PostgreSQL database.
  - PostgreSQL rejects publishing a track (`status = 'published'`) if any of `duration_ms`, `size_bytes`, `audio_key`, `license_name`, `license_url`, or `attribution` is `NULL`, empty/whitespace-only, or invalid (`<= 0`).
  - Multiple credited artists are supported and returned for both albums (`album_artists`) and tracks (`track_artists`).
  - Seed script is idempotent and populates valid demo artists, albums, tracks, and genres.
  - Draft/archived tracks never appear in any public endpoint.
  - Frontend renders Home, Album, and Artist pages from live API data.
- **Required Tests:**
  - Migration test (upgrade from empty DB + downgrade).
  - DB constraint tests: attempting to insert/update `status = 'published'` with `NULL` or whitespace-only (`""`, `"   "`) `license_name`, `license_url`, `attribution`, `NULL` `duration_ms`, or `0` `size_bytes` raises `IntegrityError`.
  - Backend unit/API tests: multi-artist album & track serialization, pagination, 404 on draft/archived/missing entities, schema validation.
  - Frontend component tests: loading, empty, error/retry, and success states.
- **Expected Deliverables:** Migrated PostgreSQL catalog, seed script, public catalog API, browse UI.

---

### Milestone M2 — Persistent Player & Local Audio Delivery
- **Objective:** Deliver reliable MP3 audio playback across SPA route changes backed by a storage interface and local HTTP Byte-Range streaming.
- **Scope:**
  - Backend `media` module: `MediaStorage` protocol/interface + `LocalStorage` adapter with strict path-traversal validation, configured for **MP3 (`audio/mpeg`)** as the MVP audio format.
  - Streaming endpoint `GET /api/v1/media/stream` (and `HEAD`, using signed `key`, `exp`, `m`, `sig` query parameters) supporting full (`200`), single byte-range (`206 Partial Content`, `Content-Range`, `Accept-Ranges: bytes`), open-ended (`bytes=N-`), suffix (`bytes=-N`), and invalid range (`416 Range Not Satisfiable`) without loading files into RAM.
  - `POST /api/v1/tracks/{track_id}/playback-url` accessible anonymously for **published** tracks, returning `{ url, expires_at }`. Because it is non-mutating, it is **exempt from CSRF-token validation**, while enforcing **strict `Origin` validation**, **`Content-Type: application/json`**, and per-IP/session **rate limiting** (only trusting forwarded IP headers from configured `TRUSTED_PROXY_IPS`).
  - Frontend: Zustand `playerStore` + single persistent `<audio>` element mounted in `AppShell`, `useAudioController` hook, bottom player bar (play/pause, seek bar, volume/mute, next/prev, shuffle, repeat `off/all/one`), and expired-URL/media-error recovery.
- **Files / Modules Affected:**
  - `backend/app/modules/media/*`, `backend/app/modules/playback/*`
  - `frontend/src/stores/playerStore.ts`, `frontend/src/features/player/*`
- **Dependencies:** M1.
- **Acceptance Criteria:**
  - Anonymous visitors can play/seek published tracks without registering; `POST /tracks/{id}/playback-url` works without a CSRF token, enforces strict `Origin` + JSON content type, and returns `429 Too Many Requests` on excessive bursts (ignoring spoofed `X-Forwarded-For` from untrusted peers).
  - Audio keeps playing uninterrupted during **client-side SPA route navigation** (Home, Album, Artist); full browser page reload stops active DOM audio as expected by browser lifecycle.
  - Seeking near start, middle, and end of an MP3 test track works in the browser.
  - `play()` Promise rejection (autoplay block) is handled without uncaught errors.
- **Required Tests:**
  - Backend: `200`, `206` (bounded, open-ended, suffix), `416`, `HEAD`, path-traversal rejection (`../`), anonymous published playback allowed without CSRF token, untrusted `Origin` rejected (`403`), non-JSON rejected (`415`/`422`), draft track playback rejection (`404`), `429` rate-limit enforcement on `POST /tracks/{id}/playback-url`, and untrusted `X-Forwarded-For` spoofing ignored.
  - Frontend: Zustand store tests (queue transitions, shuffle, repeat `off/all/one`, next/prev) and player UI tests (including `play()` rejection and expired URL refresh).
- **Expected Deliverables:** Persistent player bar, local range-streaming media endpoint, playback URL endpoint.

---

### Milestone M3 — PostgreSQL Full-Text Search *(Implemented & Verified Locally)*
- **Objective:** Enable fast, ranked, paginated search across published tracks, albums, and artists with transactional index consistency.
- **Scope:**
  - Added weighted `search_vector` (`TSVECTOR`, `'simple'` config) + `GIN` indexes and functional `lower(...)` `text_pattern_ops` prefix indexes across `artists`, `albums`, and `tracks` via Alembic migration `0002_search_vectors.py`.
  - Implemented application-layer transactional search indexer (`backend/app/modules/search/indexer.py`) with `recompute_*` and `sync_after_{track,album,artist,genre}_change` helpers + idempotent CLI backfill (`python -m scripts.reindex_search`) + `scripts/seed.py` integration.
  - Implemented `search` module (`query.py`, `schemas.py`, `repository.py`, `service.py`, `router.py`) exposing `GET /api/v1/search?q=...&type=all|tracks|albums|artists&page=1&page_size=20` with 4-tier relevance ranking (Exact > Prefix > Metadata `ts_filter` > General FTS `ts_rank_cd`).
  - Built frontend `/search` experience (`SearchPage.tsx`, `ArtistCard.tsx`, `shared/api/search.ts`) with 300ms debounced input, URL sync, category tabs with keyboard navigation, loading/empty/no-results/error-retry states, pagination, mobile header Search nav (`AppShell.tsx`), and preserved persistent `<audio>` playback.
- **Files / Modules Affected:**
  - `backend/alembic/versions/0002_search_vectors.py`, `backend/app/models/catalog.py`, `backend/app/modules/search/*`, `backend/app/modules/catalog/*`, `backend/app/api/v1/router.py`, `backend/scripts/{seed,reindex_search}.py`
  - `frontend/src/shared/api/search.ts`, `frontend/src/features/search/*`, `frontend/src/app/{AppShell,routes}.tsx`, `frontend/e2e/search.spec.ts`
  - `docs/{api/search,releases/m3,m3-architecture,m3-implementation-plan}.md`, `README.md`
- **Dependencies:** M1 (completed), M2 (completed).
- **Status & Verification (2026-12-09 on PostgreSQL 16.15):**
  - M3.1–M3.5 implemented and verified locally (`ruff`, `mypy`, `pytest` 122 passed, `tsc`, `eslint`, `vitest` 35 passed, `vite build`, Playwright 14 passed across `player.spec.ts` and `search.spec.ts`).
  - Deferred / Post-MVP: `pg_trgm` fuzzy/typo tolerance, `pgvector` semantic search.

---

### Milestone M4 — Authentication, Sessions & Security Controls *(Complete)*
- **Status:** **COMPLETE** (Implemented across `313b441`, `5c8a3d1`, `da1e9d0`, `f2f1fb7`, `c7d3bc6`, `162e6bc`, and `15a12e2`; release summary in [releases/m4.md](releases/m4.md)) — see [m4-architecture.md](m4-architecture.md), [m4-implementation-plan.md](m4-implementation-plan.md), [m4.1-benchmark-report.md](m4.1-benchmark-report.md), and [m4.2-implementation-plan.md](m4.2-implementation-plan.md)
- **Phase Mapping (Original M4.1–M4.4 -> Executed Commits):**
  - **Original M4.1** -> `M4.1` (`5c8a3d1`): Backend authentication foundation, Argon2id resource protection (`time_cost=3`, `64 MiB`, `parallelism=4`, `max_concurrency=4`), canonical email validation + `0003_auth_constraints.py`, 256-bit `HttpOnly` SHA-256 sessions, `/auth/*`, `/users/me`, `scripts/create_admin.py`.
  - **Original M4.2** -> `M4.2.1` (`da1e9d0`) & `M4.2.2` (`f2f1fb7`) + logging fix (`162e6bc`): Context-bound HMAC Double-Submit CSRF (`GET /auth/csrf`, `tuneflow_preauth_nonce`, `tuneflow_csrf`), shared `Origin`/`Referer` validator, credentialed exact-origin CORS exposing `Retry-After`, bounded IPv6 `/64`-aware rate limiters (`RATE_LIMIT_MAX_TOTAL_BUCKETS=20000`, `RATE_LIMIT_KEY_SECRET`), `require_admin` (`401`/`403`), and `SensitiveDataFilter` across root and Uvicorn handlers.
  - **Original M4.3** -> `M4.2.3` (`c7d3bc6`): Frontend `client.ts` in-memory CSRF + single `403 csrf_invalid` retry + `401` cache clearing + `skipCsrf` playback exemption, TanStack Query auth hooks (`auth.ts`), `/login`, `/register`, `/account`, `ProtectedRoute` with `sanitizeNextPath`, responsive `AppShell` nav preserving `<PlayerBar />`. (`/library` stays public placeholder until M5 to preserve M2 navigation continuity; `/account` enforces `ProtectedRoute`.)
  - **Original M4.4** -> `M4.2.4` (`15a12e2`): Separate-subdomain Playwright suite (`app.tuneflow.test:5173` <-> `api.tuneflow.test:8000`: `17` auth scenarios + `14` playback/search scenarios), CI `e2e-subdomain` job, and localhost `127.0.0.1` playback/search regression (`14` scenarios).
- **Objective:** Implement secure user accounts, server-side sessions, signed context-bound Double-Submit CSRF protection, single-worker rate limiting, and role-based access control.
- **Scope (Implemented Summary):**
  - **M4.1 (`5c8a3d1`):** `auth` and `users` modules (`POST /auth/register`, `POST /auth/login` with session rotation, `POST /auth/logout`, `GET /auth/me`, `GET/PATCH /users/me`), Argon2id (`time_cost=3`, `64 MiB`, `parallelism=4`, bounded `max_concurrency=4`, verified inside a 512 MiB Linux container), canonical email normalization + independent migration `0003_auth_constraints.py`, 256-bit `HttpOnly` SHA-256 session cookies, and `scripts/create_admin.py`.
  - **M4.2 (`M4.2.1`–`M4.2.4`, Complete in `da1e9d0`..`15a12e2`):**
    - **Signed Context-Bound Double-Submit CSRF (`tuneflow_csrf` cookie + `X-CSRF-Token` header):** HMAC-SHA256 signed with `CSRF_SECRET` and bound to **session ID** (`session:<id>`) or **short-lived `HttpOnly` host-only pre-auth nonce (`tuneflow_preauth_nonce`)**, delivered to cross-subdomain SPAs (`https://app.tuneflow.app` <-> `https://api.tuneflow.app`, E2E `http://app.tuneflow.test:5173` <-> `http://api.tuneflow.test:8000`) via idempotent `GET /auth/csrf` JSON (`Cache-Control: no-store`, never `document.cookie`), rotated on register/login/logout.
    - **Strict `Origin`/`Referer` + CORS Hardening:** Shared validator in `core/security.py` rejecting `"null"` / untrusted origins (`403`), non-wildcard HTTPS-enforced `FRONTEND_ORIGIN`, `expose_headers` including `Retry-After`, preserving `POST /tracks/{id}/playback-url` as the sole CSRF-token-exempt route per ADR-003.
    - **In-Memory Sliding-Window Rate Limiting (`core/rate_limit.py`):** Per-IP (`login`, `register`, `logout`, `csrf`) and per-IP+email-HMAC (`login_acct` keyed via dedicated `RATE_LIMIT_KEY_SECRET`) buckets with IPv6 `/64` normalization, partitioned `RATE_LIMIT_MAX_TOTAL_BUCKETS=20000` fail-closed capacity ceiling, and `TRUSTED_PROXY_IPS`, evaluated strictly **before** DB user lookup/Argon2id.
    - **RBAC & Logging:** `require_admin` (`401`/`403`) dependency and expanded `SensitiveDataFilter` preserving Uvicorn `AccessFormatter` 5-tuple arguments while scrubbing cookies, CSRF headers, passwords, and signed URL signatures across root and Uvicorn loggers.
    - **Frontend & Separate-Subdomain Playwright E2E:** `client.ts` in-memory CSRF + `401`/`403` recovery, `/login`, `/register`, `/account`, `ProtectedRoute`, `17`-scenario Playwright auth suite + `14` playback/search tests on `http://app.tuneflow.test:5173` <-> `http://api.tuneflow.test:8000`, and GitHub Actions `e2e-subdomain` job.
- **Operational Constraints (MVP):** `1` Uvicorn worker (`--workers 1`) per 512 MiB container and `1` replica for process-local rate limiting (Redis/WAF required before horizontal scaling); production SPA/API require same-site subdomains or reverse proxy.
- **Files / Modules Affected:**
  - `backend/alembic/versions/0003_auth_constraints.py`, `backend/app/models/user.py`, `backend/app/core/{config,logging,security}.py`, `backend/app/modules/auth/*`, `backend/app/modules/users/*`, `backend/scripts/create_admin.py`
  - `frontend/src/features/auth/*`, `frontend/src/shared/api/{client,auth,playback}.ts`, `frontend/src/app/{AppShell,routes}.tsx`
- **Dependencies:** M1 (`users` & `sessions` tables).
- **Acceptance Criteria:**
  - Zero credentials or session tokens stored in `localStorage` or `sessionStorage`.
  - Invalid credentials return generic error; expired/revoked cookies return `401`.
  - State-changing requests without a valid session-bound CSRF token (or valid nonce-bound pre-auth HMAC token) or without a trusted `Origin` return `403`.
  - Pre-auth tokens are rejected if the pre-auth nonce cookie is missing, mismatched (different browser context), expired, or replayed after login; session-bound tokens from User A's session are rejected on User B's session; session-bound CSRF tokens are invalidated on login rotation and logout.
  - Migration `0003` serializes concurrent writes (`SHARE ROW EXCLUSIVE`), aborts safely with diagnostics on case-insensitive email collisions or blank/malformed legacy user values; passwords preserve whitespace verbatim; Argon2 concurrency permits stay held until thread completion (even on cancellation/timeout) and saturation fails fast with `503`.
  - Non-admin users receive `403` on admin endpoints.
- **Required Tests:**
  - Negative security tests: wrong password, expired session, revoked session after logout, missing pre-auth nonce cookie, mismatched browser-context pre-auth CSRF token, expired pre-auth CSRF token, anonymous-to-authenticated CSRF transition & invalidation after login/logout rotation, missing/cross-session authenticated CSRF token, untrusted `Origin`, spoofed `X-Forwarded-For` from untrusted peer, rate-limit `429` before Argon2id, concurrent Argon2 `503` + cancellation/timeout permit retention, password whitespace preservation, migration `0003` collision/blank/malformed-email & lock-serialization tests, separate-subdomain browser cookie/CSRF topology test, non-admin `403`.
  - Frontend: login/register validation, auth state refresh on reload.
- **Expected Deliverables:** Complete cookie-session auth system, session-bound CSRF protection, RBAC dependencies, auth UI.

---

### Milestone M5 — Library, Playlists & Listening History *(In Progress — M5.1–M5.4 Complete; M5.5–M5.6 Pending)*
- **Planning Docs:** [m5-architecture.md](m5-architecture.md) · [m5-implementation-plan.md](m5-implementation-plan.md) (`M5.1`–`M5.6`)
- **Stage Status (`main` @ `775e495585dff971070640c3544356bf2f525210`, CI run `50895856105`):**
  - **M5.1 *(Complete)*:** `f0c06f33e1a2117657529d637825ab54d37c5b8a` — `models/{library,playlist,playback}.py`, `0004_library_playlists_history.py`, `test_migrations.py`, `test_m5_schema_constraints.py`.
  - **M5.2 *(Complete & Published)*:** `13e009e346f59086961cae6c3b480eb9d46fc2f6` (CI run `50045588748`) — `modules/library/*` (`GET /me/liked-tracks`, `GET /me/liked-tracks/ids`, `PUT`/`DELETE /me/liked-tracks/{track_id}`), `api/v1/router.py`, `tests/api/test_library_likes.py`.
  - **M5.3 *(Complete & Published)*:** `b520296`..`58afb53afd6c1c05433259258d42d523f1dd2728` — `modules/playlists/*` (CRUD, visibility, membership, safe positive-offset reordering), `tests/unit/test_playlists_schemas.py`, `tests/integration/test_playlists_service.py`, `tests/api/test_playlists.py`.
  - **M5.4 *(Complete & Published)*:** `bd1749d`..`775e495585dff971070640c3544356bf2f525210` (CI run `50895856105`, all 4 jobs passed) — 7-limiter config/rate limiting, `modules/playback/*` (`POST /playback/events`, `GET /me/recently-played`), `scripts/cleanup_play_events.py`, and unit/integration/API tests.
  - **M5.5–M5.6 *(Pending — M5.5 Not Started)*:** frontend library/playlist/history views & player telemetry (`M5.5`, Slices A–E planned), and Playwright `library.spec.ts` (`M5.6`).
- **Objective:** Enable authenticated listeners to like tracks, manage ordered playlists with positive-offset transactions, and view best-effort recently played history.
- **Scope:**
  - Alembic migration `0004_library_playlists_history.py` (`revision = "0004"`, `down_revision = "0003"`) for `playlists` (MVP omits `cover_key`), `playlist_tracks` (`CHECK (position >= 0)`, `UNIQUE(playlist_id, position)`), `liked_tracks`, and `play_events` (`UNIQUE(user_id, idempotency_key)`, `CHECK (played_ms >= 0)`, `created_at` authoritative timestamp; MVP omits `ended_at`).
  - Implement `library` (`GET /me/liked-tracks`, `GET /me/liked-tracks/ids`, idempotent `PUT/DELETE /me/liked-tracks/{track_id}`), `playlists` (CRUD with `users` `FOR UPDATE` quota check, add/remove track, transaction-safe positive-offset `PUT /playlists/{id}/tracks/order` locking `playlists FOR UPDATE`, validating 1:1 track completeness, and guarding `INT4` position overflow with `409 playlist_position_space_exhausted`), and `playback` (`POST /playback/events` with per-user `30/60s` rate limiting & canonical payload `409` idempotency, `GET /me/recently-played` collapsed to latest play per track ordered by server `created_at DESC, id DESC`).
  - Document and enforce `play_events` trust boundary: client-reported `played_ms`, `started_at`, and `source` are treated as **untrusted best-effort input** (sanity-bounded `0 <= played_ms <= track.duration_ms * 2`, meaningful-play threshold enforced, and deduplicated via `(user_id, idempotency_key)`; server `created_at` drives `played_at` and ordering; never treated as authoritative proof of playback).
  - Enforce MVP playlist visibility scope: **private** playlists (owner-only read/write, returning non-disclosing `404` to non-owners/anonymous) and **public** playlists accessible directly by UUID URL (`GET /playlists/{playlist_id}` with `403` on non-owner writes). Custom slugs, playlist discovery feeds, followers, and collaborative playlists remain post-MVP.
  - Frontend `/library`, `/liked`, `/recently-played` (protected via `ProtectedRoute`), `/playlist/:playlistId` (public UUID read / owner edit + accessible Move Up/Down reorder controls), `AppShell` navigation, strict auth cache purging (`clearAuthState` + public `is_owner` refresh), and user-bound `useAudioController` active-segment play-event reporting with frozen payload retries.
- **Files / Modules Affected:**
  - `backend/alembic/versions/0004_library_playlists_history.py`
  - `backend/app/models/{playlist,library,playback}.py`, `backend/app/modules/{library,playlists,playback}/*`, `backend/scripts/cleanup_play_events.py`
  - `frontend/src/shared/api/{library,playback,auth}.ts`, `frontend/src/features/library/*`, `frontend/src/features/player/useAudioController.ts`, `frontend/src/app/{AppShell,routes}.tsx`
- **Dependencies:** M2 (player progress) + M4 (auth).
- **Acceptance Criteria:**
  - Database-backed user data (authenticated session, liked tracks, playlists, track ordering, recently played) persists across a full browser reload, while active `<audio>` playback continues uninterrupted across SPA navigation.
  - Reordering playlist tracks never produces negative positions (`CHECK (position >= 0)` holds at every step), never triggers duplicate position `IntegrityError`, and rejects duplicate, missing, or extra `track_ids` lists.
  - User A cannot read or modify User B's private playlist (non-disclosing `404`), and cannot modify User B's public UUID-URL playlist (`403`); anonymous/other users can read public playlists by UUID URL.
  - Play events apply sanity bounds to untrusted client `played_ms`, enforce threshold + `(user_id, idempotency_key)` deduplication, and exclude paused/seeking intervals on the frontend.
- **Required Tests:**
  - Backend: migration `0004` upgrade/downgrade & constraints, idempotent/concurrent like/unlike, concurrent playlist creation quota (`users FOR UPDATE`), `409 playlist_position_space_exhausted` overflow boundaries, duplicate track in playlist rejected (`409`), positive-offset reorder correctness (`CHECK (position >= 0)` verified mid-transaction & rollback), concurrent reorder/add serialization, reorder rejection on duplicate (`422`) or missing/extra (`409`) `track_ids`, private playlist `404` vs public UUID-URL read access & non-owner `403`, play-event threshold/bounds, full canonical payload `409` idempotency, cross-user isolation, per-user `429`/`503` rate limits, and `created_at DESC` ordering.
  - Frontend & E2E: invalidation-based cache updates on like and playlist edits, `clearAuthState` cache privacy & public `is_owner` refresh, `useAudioController` user-bound stopwatch & User A -> logout -> User B tests, and Playwright `library.spec.ts` persistence/isolation/SPA-playback journeys.
- **Expected Deliverables:** Library, playlist management, and best-effort listening history features end-to-end.

---

### Milestone M6 — Cloudflare R2 Storage & Admin Upload Pipeline
- **Objective:** Connect production object storage (Cloudflare R2) and build the admin catalog & direct-to-storage MP3/artwork upload workflow with content-level verification.
- **Scope:**
  - Add `uploads` table migration to track presigned upload lifecycle (`pending`, `completed`, `rejected`, `expired`).
  - Implement `R2Storage` adapter (`boto3` S3-compatible client, `asyncio.to_thread` for network calls, short-lived presigned `PUT` and `GET` URLs).
  - Implement `admin` module: artist/album/track CRUD (including `album_artists` and `track_artists` credits + search index refresh), `POST /admin/uploads/audio-url` (MP3 only in MVP, max 50 MB), `POST /admin/uploads/artwork-url` (JPEG/PNG/WebP, max 5 MB), `POST /admin/uploads/{upload_id}/complete`, `POST /admin/tracks/{id}/publish` (enforces non-empty metadata, duration, and HTTP/HTTPS `license_url` + non-whitespace `license_name`/`attribution`), `POST /admin/tracks/{id}/unpublish`.
  - Implement strict upload verification & cleanup in `/complete` while keeping browser uploads **direct to Cloudflare R2**:
    1. **`HEAD`** verifies object existence and actual `size_bytes <= max_bytes` (50 MB audio / 5 MB artwork).
    2. Quick **ranged `GET`** (`bytes=0-4095`) catches invalid magic-byte signatures early.
    3. **Complete MP3 verification (`FFprobe` + bounded `FFmpeg` decode pass):** Stream the bounded audio object (`<= 50 MB`) from storage into restricted temporary storage (always cleaned in `finally:`) and run via **`asyncio.create_subprocess_exec`** (`shell=False`, no shell execution, **non-root**, **no network access**, strict timeout with **`proc.kill()` on timeout**): (a) **`ffprobe`** for stream/codec inspection and authoritative `duration_ms`, and (b) a **bounded `ffmpeg` decode-validation pass** (`-v error -f null -`) to detect corrupt frames (`ffprobe` metadata inspection alone does not guarantee frame-level decodability).
    4. **Complete Artwork verification (`Pillow`):** Verify actual JPEG/PNG/WebP content via Pillow decode/integrity check, enforce max width/height dimension limits and `MAX_IMAGE_PIXELS` decompression-bomb protection, with zero trust in extensions or client MIME declarations.
    5. **Rejected Upload Cleanup:** On any verification failure or timeout, transition `uploads.status = 'rejected'`, call `delete_object()` to remove the invalid object from R2/local storage, and remove temp files in `finally:`.
  - Build `/admin` protected dashboard for catalog & upload management.
  - **Dockerfile & Local Dev Ownership:** M6 creates/updates **`backend/Dockerfile`** to include `ffmpeg`/`ffprobe` (running as non-root) and documents local developer installation of `ffprobe`/`ffmpeg`; M8 finalizes this **same** `backend/Dockerfile` for production (no competing backend Dockerfiles).
  - Verify real R2 CORS and browser byte-range seeking against a test bucket.
- **Files / Modules Affected:**
  - `backend/alembic/versions/0005_uploads.py` (`revision = "0005"`, `down_revision = "0004"`), `backend/app/modules/media/r2.py`, `backend/app/modules/admin/*`, `backend/Dockerfile`, `README.md` (FFprobe/FFmpeg dev setup)
  - `frontend/src/features/admin/*`
- **Dependencies:** M2 (storage interface) + M4 (admin RBAC) + M3 (search index refresh).
- **Acceptance Criteria:**
  - Large MP3/artwork files upload directly from browser to R2 without passing through FastAPI.
  - Quick ranged `GET` rejects blatant non-MP3 headers; **`ffprobe` + bounded `ffmpeg` decode pass** reject polyglot, non-MP3, and corrupt-frame MP3 files while extracting authoritative `duration_ms` (terminating hung subprocesses via `proc.kill()` on timeout, no shell, non-root, no network).
  - **Pillow** rejects corrupt images, oversized dimensions, and decompression bombs regardless of filename extension or client MIME type.
  - Rejected uploads transition to `uploads.status = 'rejected'`, trigger `delete_object()` cleanup, and leave zero orphaned temp files.
  - Tracks cannot be published if `license_name`, `license_url`, or `attribution` is `NULL`, empty/whitespace-only, or if `license_url` is not a valid `http://` or `https://` URL.
  - Browser seeking works against real R2 presigned URLs (`206 Partial Content`).
- **Required Tests:**
  - Backend: admin RBAC enforcement, `HEAD` size-limit rejection, ranged `GET` magic-byte rejection, **`ffprobe` + `ffmpeg` decode pass** rejecting corrupt-frame/polyglot/non-MP3 files (even with `.mp3` extension and `audio/mpeg` header), subprocess timeout termination & temp-file cleanup test, **Pillow** negative tests (corrupt image, oversized dimensions, decompression bomb, spoofed extension/MIME), rejected upload `status = 'rejected'` + `delete_object()` cleanup test, negative tests for empty/whitespace-only `license_name`/`license_url`/`attribution` and non-HTTP(S) `license_url` (`javascript:`, `ftp://`, relative URL); R2 integration test (skipped cleanly only when R2 credentials are absent in CI).
  - Frontend: admin upload form states and progress/error handling.
- **Expected Deliverables:** R2 adapter, verified direct-upload pipeline, admin dashboard.

---

### Milestone M7 — End-to-End Testing & Security/Reliability Hardening
- **Objective:** Verify full-stack critical journeys in a real browser and harden security, observability, and error handling.
- **Scope:**
  - Playwright E2E suite covering all 8 critical journeys: (1) browse/search, (2) play & seek MP3 + persistent playback across **SPA route navigation**, (3) register/login, (4) like/unlike, (5) playlist CRUD/reorder, (6) **database-backed user data persistence across full page reload** (session, likes, playlists, order—explicitly not mid-stream audio resume across full browser reload), (7) non-admin denied, (8) cross-user private playlist denied.
  - Add security response headers (`X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, restrictive `Content-Security-Policy`).
  - Audit structured logging to ensure secrets, cookies, CSRF tokens, and full presigned URLs are redacted.
  - Verify keyboard navigation, ARIA labels on player controls, and responsive mobile layout.
  - Verify clean Alembic upgrade from an empty DB.
- **Files / Modules Affected:**
  - `frontend/e2e/*` (Playwright), `backend/app/core/{security,logging}.py`, CI workflow updates.
- **Dependencies:** M3, M5, M6.
- **Acceptance Criteria:**
  - All 8 Playwright E2E tests pass in CI.
  - Zero high/critical findings in dependency audit (`pip-audit` / `npm audit`).
  - All negative security tests pass.
- **Required Tests:**
  - Full Playwright E2E suite + full Pytest + Vitest + TypeScript strict check + production build.
- **Expected Deliverables:** Hardened, CI-verified application ready for deployment.

---

### Milestone M8 — Deployment & Portfolio Polish
- **Objective:** Deploy TuneFlow to low-cost cloud infrastructure (1 worker / 1 instance MVP topology) and finalize portfolio documentation.
- **Scope:**
  - Finalize the **same** `backend/Dockerfile` created in M6 for production (non-root user, `ffmpeg`/`ffprobe` included, `uvicorn --workers 1`, no competing backend Dockerfiles); deploy SPA to Cloudflare Pages/Vercel, FastAPI to Railway/Fly.io/Render, Postgres to Neon/Supabase/Railway, media to R2.
  - Populate live demo with license-cleared MP3 audio and artwork.
  - Finalize `README.md` (architecture diagram, local setup, environment docs, single-worker rate-limit note & Redis migration trigger, screenshots, audio licensing policy, known limitations).
- **Files / Modules Affected:**
  - `backend/Dockerfile`, `README.md`, `docs/*`
- **Dependencies:** M7.
- **Acceptance Criteria:**
  - Live HTTPS URL works end-to-end (browse, search, auth, MP3 playback/seek, playlists).
  - A fresh developer can clone and run the project locally following `README.md`.
- **Required Tests:**
  - Post-deploy smoke test against production URLs (`/health/ready`, catalog load, audio `206` range request).
- **Expected Deliverables:** Live deployed demo, polished repository, portfolio-ready documentation.
