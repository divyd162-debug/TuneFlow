# TuneFlow — Comprehensive Architecture Review & Planning Report

**Phase:** Historical Pre-Implementation Planning Snapshot *(No Application Code Written at Time of Authoring)*  
**Status:** Historical Record *(Approved at Planning; M0–M5.2 are now implemented on `main` @ `13e009e` — see [implementation-roadmap.md](implementation-roadmap.md))*  
**Related Planning Docs:**
- [architecture-decisions.md](architecture-decisions.md)
- [implementation-roadmap.md](implementation-roadmap.md)
- [risk-register.md](risk-register.md)
- [TuneFlow_Technical_Blueprint.md](TuneFlow_Technical_Blueprint.md)

---

## 1. Project Overview

**TuneFlow** is a full-stack, Spotify-inspired music streaming web application with its own original branding and catalog of license-cleared audio. Rather than being a superficial UI clone, TuneFlow is engineered to demonstrate production-minded software architecture:

- **Modular Monolith Backend:** Clean domain boundaries in FastAPI without premature microservices.
- **Relational Data Integrity:** Normalized PostgreSQL schema with constraints, transactions, and Full-Text Search.
- **Audio Streaming & Networking:** HTTP Byte-Range Requests (`206 Partial Content`), direct-to-object-storage presigned URLs (Cloudflare R2), and a persistent HTML `<audio>` controller.
- **Security Engineering:** Argon2id password hashing, opaque server-side sessions in `HttpOnly` cookies, CSRF protection, RBAC, and strict ownership checks.
- **Quality & CI/CD:** Pytest, Vitest, Playwright E2E, Docker Compose, and GitHub Actions.

---

## 2. Functional Requirements

| ID | Category | Requirement | Key Acceptance Condition |
|---|---|---|---|
| **FR-01** | Catalog | Browse home, artists, albums, tracks, and genres | Only `published` tracks and parents with published tracks appear publicly. |
| **FR-02** | Search | Search across track titles, artist names, and album titles | Paginated, ranked results; handles empty/no-result states safely. |
| **FR-03** | Playback | Play, pause, seek, volume, mute, next, previous, shuffle, repeat (`off`/`all`/`one`) | Seek works at start, middle, and end; autoplay blocks handled gracefully. |
| **FR-04** | Player Shell | Persistent bottom audio player | Audio continues playing without interruption across **client-side SPA route navigation** (full browser reload rehydrates DB-backed user data, not active DOM audio). |
| **FR-05** | Auth | Register, login, logout, current user (`/auth/me`), profile edit | Passwords hashed with Argon2id; opaque session token in `HttpOnly` cookie; session-bound CSRF protection. |
| **FR-06** | Library | Like and unlike tracks; view liked tracks | Idempotent `PUT`/`DELETE`; persists in PostgreSQL across reloads. |
| **FR-07** | Playlists | Create, rename, update visibility (`private` or `public` by UUID URL), delete, add/remove/reorder tracks | Private playlists are owner-only; public playlists are readable by UUID URL (`GET /playlists/{id}`); writes & positive-offset reordering (`position >= 0`, 1:1 completeness) are strictly owner-only. Custom slugs, discovery feeds, followers, and collaborative editing are post-MVP. |
| **FR-08** | History | Record best-effort play events and view recently played | Recorded after threshold + deduplication; client `played_ms` treated as untrusted best-effort input. |
| **FR-09** | Admin Catalog | Create/edit/publish/unpublish artists, albums, and tracks | Requires `admin` role; publish enforces non-null, non-whitespace license/attribution, valid `http(s)://` `license_url`, and verified MP3 metadata. |
| **FR-10** | Media Upload | Direct-to-storage presigned upload for MP3 audio (<= 50 MB) & artwork (<= 5 MB) | Browser uploads go direct to R2; audio verified via `HEAD` -> quick ranged `GET` -> **FFprobe + bounded FFmpeg decode pass**; artwork verified via **Pillow** (dimensions & decompression-bomb check); rejected objects deleted. |
| **FR-11** | Media Delivery | Anonymous playback of published tracks; local streaming (`200`/`206`/`416`) & R2 signed `GET` URLs | Published catalog playback requires no registration; `POST /tracks/{id}/playback-url` is non-mutating (CSRF-exempt, strict `Origin` + JSON + trusted-proxy-aware rate limit); expired URLs refreshed by player. |
| **FR-12** | UX Reliability | Loading skeletons, empty states, error/retry states, responsive layout | Every primary view handles loading, empty, and failure states cleanly. |

---

## 3. Non-Functional Requirements

| Category | Target |
|---|---|
| **Performance** | Paginated list endpoints (`page_size <= 50`); PostgreSQL GIN index for search; zero audio bytes buffered in FastAPI RAM; `boto3` network calls offloaded via `asyncio.to_thread`. |
| **Security** | No tokens in `localStorage`/`sessionStorage`; Argon2id hashing; `HttpOnly` + `SameSite=Lax` + `Secure` (prod) cookies; **signed context-bound Double-Submit CSRF** (`tuneflow_csrf` + `X-CSRF-Token`, HMAC-SHA256-bound to `session.id` when authenticated) + **short-lived `HttpOnly` host-only pre-auth nonce cookie + HMAC token** (rotated on login) + strict `Origin` check (with non-mutating `/playback-url` CSRF-exempt); single-worker/single-instance in-memory rate limiting honoring **`TRUSTED_PROXY_IPS`**; redacted logs. |
| **Reliability** | `GET /health/live` and `GET /health/ready` operational probes; transaction-safe DB writes; graceful `<audio>` error & URL-expiry recovery. |
| **Maintainability** | Strict TypeScript + Ruff/Mypy on Python; modular monolith with thin routes and domain services; Alembic migrations from empty DB. |
| **Testability** | >= 90% coverage on critical backend domain services; negative security tests for all auth/ownership rules; Playwright E2E for 8 core journeys. |
| **Cost** | Designed to run on free/low-cost tiers ($0–$10/month) using static SPA hosting, single-container backend, managed Postgres, and R2 ($0 egress). |

---

## 4. Final Recommended Technology Stack

*(Full evaluation & alternatives in [architecture-decisions.md](architecture-decisions.md).)*

- **Frontend:** React + TypeScript (`strict`) + Vite + Tailwind CSS + shadcn/ui + React Router + TanStack Query (server state) + Zustand (player/UI state).
- **Backend:** Python 3.12+ + FastAPI + Pydantic v2 + Async SQLAlchemy 2.0 (`psycopg` v3) + Alembic + `argon2-cffi` + `boto3` + **FFmpeg/FFprobe** (MP3 stream/duration & frame-decode validation) + **Pillow** (artwork decode, dimension & decompression-bomb validation).
- **Database:** PostgreSQL 16+ (relational storage + `tsvector` GIN Full-Text Search).
- **Media Storage:** `MediaStorage` interface with `LocalStorage` (dev/test) and `R2Storage` (Cloudflare R2 S3-compatible API).
- **Testing & CI:** Pytest + `httpx`, Vitest + React Testing Library, Playwright, Docker + Docker Compose, GitHub Actions.

---

## 5. System Architecture & Blueprint Review

```mermaid
flowchart TD
  Browser[Browser: React SPA + Persistent Audio]
  API[FastAPI Modular Monolith]
  DB[(PostgreSQL 16)]
  R2[(Cloudflare R2: Private Audio + Artwork)]
  Local[(Local Disk Media Root - Dev Only)]

  Browser -->|HTTPS JSON /api/v1 + HttpOnly Cookie| API
  API -->|Async SQLAlchemy| DB
  API -->|Presigned PUT/GET URLs| R2
  Browser -->|Direct PUT Upload / Direct GET + Range| R2
  API -->|Dev Streaming 200/206/416| Local
```

### Missing Components & Architectural Weaknesses Identified in Blueprint

1. **Missing Artwork Upload Endpoints:** The blueprint defines `MAX_ARTWORK_UPLOAD_BYTES` and `artwork_key`/`cover_key` but omits `/admin/uploads/artwork-url` in the API contract. **Fix:** Add `POST /admin/uploads/artwork-url` sharing the `uploads` verification pipeline.
2. **Missing CSRF Token Delivery & Pre-Auth Context Binding:** Cookie auth requires CSRF protection, and `/auth/csrf` was omitted from the blueprint endpoints. Naive unsigned Double-Submit cookies can be overwritten from sibling subdomains or replayed across contexts. **Fix:** Add `GET /api/v1/auth/csrf` and implement **signed context-bound Double-Submit CSRF tokens** (`tuneflow_csrf` cookie + `X-CSRF-Token` header HMAC-SHA256-bound to `session_id`) for authenticated users, plus a **short-lived `HttpOnly`, host-only pre-authentication nonce cookie (`tuneflow_preauth_nonce`) paired with an HMAC-SHA256 CSRF token** for `/auth/login` and `/auth/register` (rotated upon login), combined with strict `Origin`/`Referer` validation.
3. **Missing Upload Orphan & Rejection Lifecycle:** Presigned `PUT` URLs uploaded to R2 without calling `/complete`, or failing validation, leave orphaned files. **Fix:** Add an `uploads` table (`pending`, `completed`, `rejected`, `expired`), delete rejected objects via `delete_object()`, clean temp files in `finally:`, and configure an R2 lifecycle rule.
4. **Synchronous `boto3` / Subprocess Blocking Risk:** `boto3` network calls (`head_object`, ranged/streamed `get_object`, `delete_object`) and `ffprobe`/`ffmpeg` execution would block FastAPI's async event loop or hang if uninterruptible. **Fix:** Wrap `boto3` I/O in `asyncio.to_thread()` and execute `ffprobe`/`ffmpeg` via **`asyncio.create_subprocess_exec`** (`shell=False`, non-root, restricted temp storage, no network access) with strict timeouts and explicit **`proc.kill()`** termination on timeout.
5. **Rate Limiting Without Redis & Proxy Spoofing:** In-memory rate limiting works **only with 1 Uvicorn worker (`--workers 1`) and 1 application instance/container**, and client IP extraction is vulnerable to `X-Forwarded-For` spoofing if blindly trusted. **Fix:** Enforce 1 worker / 1 instance for MVP (ADR-005), only read forwarded IP headers from explicitly configured **`TRUSTED_PROXY_IPS`**, rate-limit `/auth/login`, `/auth/register`, `POST /tracks/{id}/playback-url`, and admin uploads, and define migration triggers to Redis/Cloudflare WAF.
6. **Single-Artist Album Limitation:** The blueprint's `albums.artist_id` only supports one artist per album. **Fix:** Add `album_artists` many-to-many credits alongside `track_artists` so collaborative albums and split EPs are modeled cleanly.
7. **Session Garbage Collection:** Expired/revoked rows in `sessions` need periodic or opportunistic cleanup.
8. **Presigned URL Expiry Mid-Playback:** Long pauses (>10 min) expire the signed URL. **Fix:** Player controller catches `403`/network error on resume and transparently fetches a new playback URL.

---

## 6. Database Design

All primary keys use `UUID` (unless composite PK). All timestamps use `TIMESTAMPTZ` in UTC.

### 6.1 Complete Entity-Relationship Schema (14 Tables)

| Table | Columns & Types | Constraints, FKs (`ON DELETE`), & Indexes |
|---|---|---|
| **`users`** | `id` UUID PK, `email` VARCHAR(255) NOT NULL, `password_hash` TEXT NOT NULL, `display_name` VARCHAR(100) NOT NULL, `role` VARCHAR(20) NOT NULL DEFAULT `'listener'`, `is_active` BOOLEAN NOT NULL DEFAULT true, `created_at` TIMESTAMPTZ, `updated_at` TIMESTAMPTZ | `UNIQUE(email)` (lowercased); `CHECK (role IN ('listener', 'admin'))` |
| **`sessions`** | `id` UUID PK, `user_id` UUID NOT NULL, `token_hash` CHAR(64) NOT NULL, `created_at` TIMESTAMPTZ, `expires_at` TIMESTAMPTZ NOT NULL, `last_seen_at` TIMESTAMPTZ, `revoked_at` TIMESTAMPTZ NULL | FK `user_id -> users.id ON DELETE CASCADE`; `UNIQUE(token_hash)`; `INDEX(user_id)`, `INDEX(expires_at)` |
| **`artists`** | `id` UUID PK, `name` VARCHAR(200) NOT NULL, `bio` TEXT NULL, `image_key` TEXT NULL, `created_at` TIMESTAMPTZ, `updated_at` TIMESTAMPTZ | `INDEX(name)` |
| **`albums`** | `id` UUID PK, `title` VARCHAR(200) NOT NULL, `release_date` DATE NULL, `cover_key` TEXT NULL, `album_type` VARCHAR(20) NOT NULL DEFAULT `'album'`, `created_at` TIMESTAMPTZ, `updated_at` TIMESTAMPTZ | `CHECK (album_type IN ('album', 'single', 'ep'))`; `INDEX(title)` |
| **`album_artists`** *(Added)* | `album_id` UUID, `artist_id` UUID, `artist_order` INTEGER NOT NULL DEFAULT 0, `credit_role` VARCHAR(30) NOT NULL DEFAULT `'primary'` | PK `(album_id, artist_id)`; FK `album_id -> albums.id ON DELETE CASCADE`; FK `artist_id -> artists.id ON DELETE RESTRICT`; `CHECK (artist_order >= 0)`; `CHECK (credit_role IN ('primary', 'featured', 'compilation'))`; `INDEX(artist_id)` |
| **`tracks`** | `id` UUID PK, `title` VARCHAR(200) NOT NULL, `album_id` UUID NOT NULL, `duration_ms` INTEGER NULL, `track_number` INTEGER NOT NULL DEFAULT 1, `disc_number` INTEGER NOT NULL DEFAULT 1, `audio_key` TEXT NULL, `artwork_key` TEXT NULL, `content_type` VARCHAR(100) NULL, `size_bytes` BIGINT NULL, `status` VARCHAR(20) NOT NULL DEFAULT `'draft'`, `is_explicit` BOOLEAN NOT NULL DEFAULT false, `license_name` VARCHAR(150) NULL, `license_url` TEXT NULL, `attribution` TEXT NULL, `search_vector` TSVECTOR NULL, `created_at` TIMESTAMPTZ, `updated_at` TIMESTAMPTZ | FK `album_id -> albums.id ON DELETE RESTRICT`; `CHECK (status IN ('draft', 'published', 'archived'))`; explicit `IS NOT NULL` publication `CHECK` (see §6.2); `INDEX(status)`, `INDEX(album_id)`, `GIN(search_vector)` |
| **`track_artists`** | `track_id` UUID, `artist_id` UUID, `artist_order` INTEGER NOT NULL DEFAULT 0, `credit_role` VARCHAR(30) NOT NULL DEFAULT `'primary'` | PK `(track_id, artist_id)`; FK `track_id -> tracks.id ON DELETE CASCADE`; FK `artist_id -> artists.id ON DELETE RESTRICT`; `CHECK (artist_order >= 0)`; `CHECK (credit_role IN ('primary', 'featured', 'producer'))`; `INDEX(artist_id)` |
| **`genres`** | `id` UUID PK, `name` VARCHAR(100) NOT NULL, `slug` VARCHAR(100) NOT NULL | `UNIQUE(name)`, `UNIQUE(slug)` |
| **`track_genres`** | `track_id` UUID, `genre_id` UUID | PK `(track_id, genre_id)`; FK `track_id -> tracks.id ON DELETE CASCADE`; FK `genre_id -> genres.id ON DELETE CASCADE` |
| **`playlists`** | `id` UUID PK, `owner_id` UUID NOT NULL, `name` VARCHAR(150) NOT NULL, `description` TEXT NULL, `visibility` VARCHAR(20) NOT NULL DEFAULT `'private'`, `created_at` TIMESTAMPTZ, `updated_at` TIMESTAMPTZ *(early `cover_key` deferred post-MVP)* | FK `owner_id -> users.id ON DELETE CASCADE`; `CHECK (visibility IN ('private', 'public'))`; `CHECK (length(btrim(name)) > 0)`; `INDEX(owner_id, updated_at)` |
| **`playlist_tracks`** | `playlist_id` UUID, `track_id` UUID, `position` INTEGER NOT NULL, `added_at` TIMESTAMPTZ, `added_by` UUID NULL | PK `(playlist_id, track_id)`; `UNIQUE(playlist_id, position)`; `CHECK (position >= 0)`; FK `playlist_id -> playlists.id ON DELETE CASCADE`; FK `track_id -> tracks.id ON DELETE CASCADE`; FK `added_by -> users.id ON DELETE SET NULL`; `INDEX(track_id)` |
| **`liked_tracks`** | `user_id` UUID, `track_id` UUID, `created_at` TIMESTAMPTZ | PK `(user_id, track_id)`; FK `user_id -> users.id ON DELETE CASCADE`; FK `track_id -> tracks.id ON DELETE CASCADE`; `INDEX(user_id, created_at)`, `INDEX(track_id)` |
| **`play_events`** | `id` UUID PK, `user_id` UUID NOT NULL, `track_id` UUID NOT NULL, `idempotency_key` VARCHAR(64) NOT NULL, `started_at` TIMESTAMPTZ NOT NULL, `played_ms` INTEGER NOT NULL, `source` VARCHAR(50) NULL, `created_at` TIMESTAMPTZ NOT NULL *(MVP omits `ended_at`)* | FK `user_id -> users.id ON DELETE CASCADE`; FK `track_id -> tracks.id ON DELETE CASCADE`; `UNIQUE(user_id, idempotency_key)`; `CHECK (played_ms >= 0)`; `INDEX(user_id, created_at)`, `INDEX(user_id, track_id, created_at)`, `INDEX(created_at)` |
| **`uploads`** *(Added)* | `id` UUID PK, `uploaded_by` UUID NOT NULL, `asset_type` VARCHAR(20) NOT NULL, `object_key` TEXT NOT NULL, `expected_content_type` VARCHAR(100) NOT NULL, `max_bytes` BIGINT NOT NULL, `status` VARCHAR(20) NOT NULL DEFAULT `'pending'`, `failure_reason` TEXT NULL, `created_at` TIMESTAMPTZ, `expires_at` TIMESTAMPTZ NOT NULL, `completed_at` TIMESTAMPTZ NULL | FK `uploaded_by -> users.id ON DELETE CASCADE`; `UNIQUE(object_key)`; `CHECK (asset_type IN ('audio', 'artwork'))`; `CHECK (status IN ('pending', 'completed', 'rejected', 'expired'))` |

### 6.2 Track Publication & License `CHECK` Constraints (PostgreSQL NULL & Whitespace-Safe)

In PostgreSQL, a `CHECK` constraint only rejects a row when its expression evaluates to `FALSE`—if any column is `NULL`, comparisons like `duration_ms > 0` evaluate to `UNKNOWN` and **silently pass**. Additionally, `IS NOT NULL` alone would still allow `""` or `"   "` (whitespace-only strings). Therefore, the `tracks` table enforces explicit `IS NOT NULL`, value bounds, and trimmed non-empty (`length(btrim(...)) > 0`) checks:

```sql
CONSTRAINT ck_tracks_published_complete CHECK (
  status <> 'published' OR (
    duration_ms IS NOT NULL AND duration_ms > 0 AND
    size_bytes IS NOT NULL AND size_bytes > 0 AND
    audio_key IS NOT NULL AND length(btrim(audio_key)) > 0 AND
    license_name IS NOT NULL AND length(btrim(license_name)) > 0 AND
    license_url IS NOT NULL AND length(btrim(license_url)) > 0 AND
    attribution IS NOT NULL AND length(btrim(attribution)) > 0
  )
)
```

In addition, the backend Pydantic schema and publish service strip whitespace and enforce that `license_url` parses as a valid `http://` or `https://` URL with a non-empty network host (rejecting empty/whitespace strings, relative paths, and schemes like `javascript:` or `data:`).

### 6.3 Artist Relationships (`album_artists` & `track_artists`)

- **Evaluation:** Replacing the single `albums.artist_id` foreign key with `album_artists` (`album_id`, `artist_id`, `artist_order`, `credit_role`) supports multiple credited artists on both albums (collaborative albums, split EPs, compilations) and tracks (`track_artists`), without maintaining two competing sources of truth (`albums.artist_id` drifting from `album_artists`).
- **Invariant:** The catalog/admin service enforces that every album has at least one primary artist in `album_artists` and every published track has at least one credited artist in `track_artists`.

### 6.4 Transaction-Safe Playlist Reordering, Quotas & Overflow Guard (`CHECK (position >= 0)`)

Temporary negative positions would violate `CHECK (position >= 0)`. Instead, `PUT /playlists/{id}/tracks/order` executes inside a single database transaction using a **positive-offset strategy**:
1. Lock the playlist row (`SELECT id FROM playlists WHERE id = :id FOR UPDATE`) to serialize concurrent writes (creation quota `MAX_PLAYLISTS_PER_USER = 100` separately locks the owning `users` row `FOR UPDATE` before counting/inserting).
2. Load current `track_id`s and validate **1:1 exact-set completeness** (submitted `track_ids` contains no duplicates, no missing visible tracks, and no extra/unknown track IDs).
3. Verify `max_existing_position <= (INT4_MAX - 1) // 2` (`1_073_741_823`) so `position + offset` stays within PostgreSQL `INTEGER`; otherwise abort **before any update** with `409 playlist_position_space_exhausted` (same pre-check on `POST /playlists/{id}/tracks` append). Compute `offset = max_existing_position + 1` (always `>= 1`).
4. Update all rows: `SET position = position + :offset`—every new position is strictly greater than any old position, avoiding `UNIQUE(playlist_id, position)` collisions while staying `>= 0`.
5. Assign final positions `0, 1, ..., N - 1` (all `< offset`), preserving both `UNIQUE(playlist_id, position)` and `CHECK (position >= 0)` at every row write.

### 6.5 Search Index Maintenance (`tracks.search_vector`)

`tracks.search_vector` (`TSVECTOR` with GIN index) combines weighted terms (`'A'` = track title, `'B'` = credited artist names, `'C'` = album title).
- **Recommended Mechanism (Application-Layer Transactional Refresh):** Rather than spreading complex multi-table triggers across `tracks`, `albums`, `artists`, `track_artists`, and `album_artists`, an explicit `recompute_track_search_vectors(session, track_ids)` helper runs **inside the same SQLAlchemy transaction** whenever:
  1. A track's `title` is created or updated -> recompute that track.
  2. An album's `title` is updated -> recompute all tracks in that album (`album_id`).
  3. An artist's `name` is updated -> recompute all tracks linked to that artist via `track_artists` (and `album_artists`).
  4. `track_artists` (or `album_artists`) relationships are added, removed, or replaced -> recompute affected track(s).
- A CLI command (`recompute_search_vectors --all`) handles initial seeding and recovery. `albums.title` and `artists.name` also have dedicated search indexes for direct album/artist search results.

### 6.6 `play_events` Trust Boundary & Idempotency

Client-reported `played_ms`, `started_at`, and `source` are **untrusted client input** (`ended_at` is omitted in MVP). The backend applies basic sanity bounds (`0 <= played_ms <= track.duration_ms * 2`, published track check, meaningful-play threshold check), enforces a per-user `30/60s` sliding-window rate limit (`429`/`503` + `Retry-After`), uses server-generated `created_at` (never untrusted `started_at`) for `GET /me/recently-played` ordering and `played_at`, and enforces full canonical `(user_id, idempotency_key)` deduplication (`200` if identical `track_id`, `played_ms`, UTC `started_at`, and `source`; `409 idempotency_key_conflict` if any field differs). Events are strictly for **best-effort listening history ("Recently Played") and future recommendation signals**—never authoritative proof of playback (e.g., billing, royalties, or compliance audits). *(See finalized details in [m5-architecture.md](m5-architecture.md).)*

---

## 7. Backend Architecture

The FastAPI backend is structured as a **modular monolith** under `backend/app/`:

- **`core/`**: `config.py` (Pydantic Settings), `database.py` (AsyncEngine & `AsyncSession`), `security.py` (Argon2id, SHA-256 session hashing, session-bound CSRF + `tuneflow_preauth_nonce` HMAC CSRF + Origin checks, single-worker in-memory rate limiter), `errors.py` (unified JSON error envelope + request IDs), `logging.py` (structured JSON with secret/URL redaction).
- **`modules/auth/`**: Registration, login (session + pre-auth-to-session CSRF context rotation), logout (revocation), `/auth/me`, `/auth/csrf`.
- **`modules/users/`**: Profile read/update (`/users/me`).
- **`modules/catalog/`**: Public read-only queries for home, tracks, albums, artists, genres; supports multi-artist album/track credits (`album_artists`, `track_artists`) and enforces `status = 'published'`.
- **`modules/search/`**: Query normalization, `to_tsquery('simple', ...)` prefix queries + 4-tier exact/prefix/FTS ranking, pagination, and transactional `search_vector` refresh helper.
- **`modules/playlists/`**: Playlist CRUD (`private` owner-only and `public` readable by UUID URL), add/remove tracks, transaction-safe positive-offset `PUT /order` with 1:1 track completeness check, owner-only write authorization.
- **`modules/library/`**: Idempotent like/unlike and liked-tracks listing.
- **`modules/playback/`**: Anonymous-capable rate-limited playback URL issuance for published tracks, best-effort play-event sanity validation (untrusted `played_ms`) + idempotency deduplication, recently played.
- **`modules/media/`**: `MediaStorage` protocol, `LocalStorage` (byte-range streaming), `R2Storage` (`boto3` + `asyncio.to_thread`).
- **`modules/admin/`**: Role-protected catalog CRUD, presigned upload URLs, complete upload verification (**`HEAD` + ranged `GET` + `ffprobe` + bounded `ffmpeg` decode pass** for MP3; **Pillow** decode/dimension/bomb check for artwork; `rejected` status & storage cleanup), HTTP/HTTPS license validation, publish/unpublish state machine.

---

## 8. API Specification (`/api/v1`)

All errors return:
```json
{
  "error": {
    "code": "string_error_code",
    "message": "Human-readable explanation",
    "request_id": "uuid"
  }
}
```
Paginated lists return `{ "items": [...], "page": 1, "page_size": 20, "total": 0 }`.

| Group | Method & Path | Auth | Request / Response Summary |
|---|---|---|---|
| **Ops** | `GET /health/live` | Public | `200 { "status": "ok" }` |
| **Ops** | `GET /health/ready` | Public | `200` if DB reachable, `503` otherwise |
| **Auth** | `GET /auth/csrf` | Public | If authenticated: returns session-bound CSRF token. If unauthenticated: sets short-lived `HttpOnly` host-only `tuneflow_preauth_nonce` cookie + returns HMAC-bound `{ "csrf_token": "..." }` |
| **Auth** | `POST /auth/register` | Public (Pre-auth CSRF + Rate Limit) | `{ email, password, display_name }` -> `201` user + sets `HttpOnly` session cookie + clears pre-auth nonce + rotates to session-bound CSRF |
| **Auth** | `POST /auth/login` | Public (Pre-auth CSRF + Rate Limit) | `{ email, password }` -> `200` user + rotated `HttpOnly` session cookie + clears pre-auth nonce + rotates to session-bound CSRF |
| **Auth** | `POST /auth/logout` | Listener | Revokes session, clears cookie -> `204` |
| **Auth** | `GET /auth/me` | Listener | Returns `{ id, email, display_name, role }` |
| **Users** | `GET/PATCH /users/me` | Listener | Read or update `display_name` |
| **Catalog** | `GET /home` | Optional | Featured albums, recent published tracks, genres |
| **Catalog** | `GET /tracks`, `/tracks/{id}` | Optional | Published tracks only (`404` if draft/archived) |
| **Catalog** | `GET /albums`, `/albums/{id}` | Optional | Albums with >=1 published track; detail includes ordered tracks |
| **Catalog** | `GET /artists`, `/artists/{id}` | Optional | Artist list and detail with published discography |
| **Catalog** | `GET /genres` | Optional | Genre list |
| **Search** | `GET /search?q=&page=&page_size=` | Optional | Ranked `{ tracks, albums, artists }` |
| **Playback** | `POST /tracks/{id}/playback-url` | Public (Published Only, **CSRF-Exempt** + Origin + Rate Limit) | Non-mutating read-URL request: exempt from CSRF token, enforces strict `Origin`, `Content-Type: application/json`, and trusted-proxy-aware rate limit (`429`) -> `{ url, expires_at }` |
| **Playback** | `POST /playback/events` | Listener | `{ track_id, idempotency_key, played_ms, started_at, source }` -> `201`/`200` (untrusted input; `409` on key/payload conflict; `30/60s` per-user RL) |
| **Playback** | `GET /me/recently-played` | Listener | Paginated recent unique track history ordered by server `created_at DESC` |
| **Media (Dev)** | `GET/HEAD /media/stream?key=...` | Signed/Dev | Streams local file (`200`, `206`, `416`) |
| **Library** | `GET /me/liked-tracks`, `/ids` | Listener | Paginated liked tracks and liked track UUID list |
| **Library** | `PUT/DELETE /me/liked-tracks/{id}` | Listener | Idempotent like (`204`) / unlike (`204`) |
| **Playlists** | `GET /me/playlists`, `POST /playlists` | Listener | List owned playlists / create playlist (`201`) |
| **Playlists** | `GET /playlists/{id}` | Owner or Public UUID | Returns playlist if owned by caller or `visibility == 'public'` (no custom slugs/discovery in MVP) |
| **Playlists** | `PATCH/DELETE /playlists/{id}` | Owner | Update metadata/visibility or delete playlist |
| **Playlists** | `POST /playlists/{id}/tracks` | Owner | `{ track_id }` -> `201` (`409` if duplicate) |
| **Playlists** | `DELETE /playlists/{id}/tracks/{track_id}` | Owner | `204` |
| **Playlists** | `PUT /playlists/{id}/tracks/order` | Owner | `{ track_ids: [...] }` -> transaction-safe positive-offset reorder (1:1 completeness required) |
| **Admin** | `POST/PATCH /admin/artists`, `/admin/albums`, `/admin/tracks` | Admin | Catalog entity CRUD (multi-artist `album_artists`/`track_artists` + transactional search refresh) |
| **Admin** | `POST /admin/uploads/audio-url` | Admin | `{ content_type: "audio/mpeg", size_bytes }` -> `{ upload_id, upload_url, object_key, expires_at }` (MP3 only in MVP; direct browser PUT to R2) |
| **Admin** | `POST /admin/uploads/artwork-url` | Admin | `{ content_type, size_bytes }` -> `{ upload_id, upload_url, object_key, expires_at }` (JPEG/PNG/WebP) |
| **Admin** | `POST /admin/uploads/{upload_id}/complete` | Admin | `HEAD` (size/metadata) -> quick ranged `GET` -> bounded temp file -> **`ffprobe` + `ffmpeg` decode pass** (MP3) or **Pillow** (artwork); cleans temp files & deletes rejected objects -> `{ object_key, size_bytes, content_type, duration_ms }` |
| **Admin** | `POST /admin/tracks/{id}/publish` & `/unpublish` | Admin | Enforces non-empty duration, size, audio key, HTTP/HTTPS `license_url`, and non-whitespace `license_name`/`attribution` |

*Note: Public catalog browsing and playback of published tracks require no registration; likes, playlists, and listening history require authentication.*

---

## 9. Frontend Architecture

- **Routes:** `/` (Home), `/search`, `/album/:albumId`, `/artist/:artistId`, `/playlist/:playlistId`, `/library`, `/liked`, `/recently-played`, `/login`, `/register`, `/admin` (role-guarded).
- **App Shell:** Persistent `Sidebar` (desktop) / `MobileNav`, scrollable `<main>` with route-level `ErrorBoundary`, and persistent `PlayerBar` at the bottom containing the single `<audio>` element.
- **State Boundary:**
  - **TanStack Query:** All API data (`/home`, `/albums`, `/search`, `/auth/me`, `/me/playlists`, `/me/liked-tracks`).
  - **Zustand (`playerStore`):** `currentTrack`, `playbackUrl`, `urlExpiresAt`, `queue`, `currentIndex`, `isPlaying`, `currentTime`, `duration`, `volume`, `isMuted`, `shuffleEnabled`, `repeatMode` (`off | all | one`), `playbackStatus` (`idle | loading | playing | paused | error`).
  - **Local Component State:** Form inputs, dialogs, dropdowns.

---

## 10. Audio Streaming Design

1. **Single Persistent `<audio>` Element:** Mounted once in `AppShell` via `useAudioController`. Never unmounts during **client-side SPA route navigation** (note: a full browser page reload terminates DOM audio as expected; only DB-backed user data persists across full page reloads).
2. **MVP Audio Format & Expansion Path:** MVP supports **MP3 (`audio/mpeg`)** exclusively for universal browser and iOS `<audio>` byte-range compatibility. **AAC / M4A (`audio/mp4`)** support is deferred to post-MVP after verifying MP4 `ftyp`/`moov` fast-start atom placement, codec inspection, and cross-browser seeking across Chromium, Firefox, and Safari/WebKit.
3. **Play Flow:** User clicks Play -> Zustand updates `currentTrack` & `queue` -> controller calls `POST /tracks/{id}/playback-url` -> sets `audio.src = url` -> `await audio.play()` wrapped in `try/catch` (handles `NotAllowedError`).
4. **HTTP Range Requests:** Browser `<audio>` automatically sends `Range: bytes=start-end` when buffering or seeking.
   - `LocalStorage` (dev): Parses single byte range, streams 64 KB chunks from disk, returns `200`, `206` (with `Content-Range`, `Accept-Ranges: bytes`, `Content-Length`), or `416`.
   - `R2Storage` (prod): Cloudflare R2 natively serves `206 Partial Content` on presigned `GET` URLs.
5. **Expired URL Recovery:** If `audio` fires an error or `Date.now() >= urlExpiresAt` on resume, controller silently requests a fresh playback URL, sets `audio.currentTime = savedTime`, and resumes.
6. **Queue, Shuffle & Repeat:** `shuffleEnabled` maintains a shuffled index order without losing the original queue; `repeatMode = 'one'` seeks to `0` and replays on `ended`; `'all'` wraps to index `0`.

---

## 11. Security & Threat Model

- **Passwords:** Argon2id (`argon2-cffi`) with safe memory/time parameters; generic `"Invalid email or password"` error on failure.
- **Sessions:** 256-bit `secrets.token_urlsafe(32)` in `HttpOnly`, `SameSite=Lax`, `Secure` (prod), `Path=/` cookie; SHA-256 hash in DB; rotated on login; revoked on logout.
- **CSRF & CORS:** Rejects naive unsigned Double-Submit cookies.
  - **Authenticated unsafe methods:** Require a **Signed Context-Bound Double-Submit CSRF Token** (`tuneflow_csrf` + `X-CSRF-Token`) HMAC-SHA256-bound to the active `session_id`.
  - **Pre-authentication unsafe methods (`/auth/login`, `/auth/register`):** Require a short-lived, `HttpOnly`, `Secure` (prod), `SameSite=Lax`, `Path=/`, **host-only** cookie (`tuneflow_preauth_nonce`) paired with an **HMAC-SHA256 CSRF token** (`{expires_at}.{hmac}`) bound to that nonce. Upon successful login/register, `tuneflow_preauth_nonce` is cleared and the CSRF context rotates to the new session-bound token.
  - **Public Playback Exception:** `POST /api/v1/tracks/{track_id}/playback-url` is non-mutating and **exempt from CSRF-token validation**, while still enforcing strict `Origin` validation, `Content-Type: application/json`, and rate limiting.
  - **Origin validation & CORS:** Strict `Origin`/`Referer` allowlist validation on all unsafe methods (including `/playback-url`), plus exact `FRONTEND_ORIGIN` in CORS (no `*` with credentials).
- **Rate Limiting & Trusted Proxies:** In-memory sliding-window limiter covering `/auth/login`, `/auth/register`, `POST /tracks/{id}/playback-url`, and admin uploads—**requires 1 Uvicorn worker (`--workers 1`) and 1 application instance/container**. Client IP extraction only reads forwarded headers (`X-Forwarded-For` / `Forwarded`) when the immediate TCP peer is in **`TRUSTED_PROXY_IPS`**; otherwise it uses `request.client.host`. Migrate to Redis or a shared edge rate limiter (e.g., Cloudflare WAF) upon scaling >1 worker/instance, needing restart persistence, or mitigating distributed edge abuse.
- **Authorization:** Server-side `require_admin` dependency for `/admin/*`; `owner_id == current_user.id` check in service/query layer for private playlist reads and all playlist writes (prevents IDOR); public playlists readable strictly by UUID URL.
- **Upload Verification & Cleanup (Direct-to-R2 + Bounded Subprocess/Pillow):** Browser uploads directly to Cloudflare R2 via presigned `PUT` URL with random UUID keys (never user filenames) and strict caps (50 MB audio, 5 MB artwork). On `/complete`:
  - **MP3 Audio (<= 50 MB):** (1) `HEAD` checks existence and `size_bytes <= 50 MB`; (2) quick ranged `GET` (`bytes=0-4095`) rejects obvious non-MP3 headers early; (3) stream bounded object into restricted temp storage (deleted in `finally:`) and run via **`asyncio.create_subprocess_exec`** (`shell=False`, **non-root**, **no network access**, strict timeout with **`proc.kill()` on timeout**): **`ffprobe`** for stream/codec & authoritative `duration_ms`, plus a **bounded `ffmpeg` decode-validation pass** (`-v error -f null -`) to detect corrupt audio frames (`ffprobe` metadata alone does not guarantee frame-level decodability).
  - **Artwork (JPEG/PNG/WebP, <= 5 MB):** Verify actual image content with **Pillow**, enforcing file-size caps, max width/height dimension limits, and `MAX_IMAGE_PIXELS` decompression-bomb protection (`DecompressionBombError`).
  - **Zero trust in filename extensions or client-declared MIME types.** On any failure/timeout, set `uploads.status = 'rejected'`, delete the uploaded object via `delete_object()`, and remove all temp files in `finally:`.
- **License Validation:** Reject `NULL`, empty (`""`), and whitespace-only (`"   "`) `license_name`, `license_url`, and `attribution` at both PostgreSQL (`CHECK` with `btrim`) and Pydantic/service layers, and enforce `http://` or `https://` scheme with a valid host on `license_url`.
- **Headers & Logging:** `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: strict-origin-when-cross-origin`, restrictive CSP, and log redaction for cookies/CSRF tokens/passwords/presigned URLs.

---

## 12. Testing Strategy

| Layer | Tools | Scope |
|---|---|---|
| **Backend Unit & Integration** | Pytest + `httpx` + Test PostgreSQL | Domain services, explicit `IS NOT NULL` & non-empty `btrim` publication `CHECK` constraint (`IntegrityError` tests), `album_artists` + `track_artists`, transactional search vector refresh across track/album/artist mutations, positive-offset playlist reorder (`CHECK (position >= 0)` + 1:1 validation), private vs public UUID-URL playlist access, anonymous `/playback-url` (CSRF-exempt), Argon2id/session hashing, Alembic upgrade/downgrade from empty DB, `LocalStorage` `200`/`206`/`416` range responses, `ffprobe` + `ffmpeg` decode pass & Pillow artwork validation. |
| **Backend Security (Negative)** | Pytest | Wrong password, expired/revoked session `401`, missing/mismatched/expired `tuneflow_preauth_nonce` CSRF `403`, pre-auth CSRF reuse after login `403`, missing/cross-session authenticated CSRF `403`, untrusted `Origin` `403` (including `/playback-url`), non-JSON `/playback-url`, spoofed `X-Forwarded-For` from untrusted peer ignored, rate limit `429` (on auth and `/playback-url`), non-admin `/admin` `403`, cross-user private playlist `403`/`404` & public playlist write `403`, corrupt-frame/polyglot/spoofed `.mp3` rejected by ranged `GET` + **`ffprobe` + `ffmpeg` decode pass** (`proc.kill()` on timeout), corrupt/oversized/decompression-bomb artwork rejected by **Pillow**, rejected upload `status = 'rejected'` + `delete_object()` + temp cleanup, empty/whitespace/non-HTTP(S) license fields rejected (`422`/DB `IntegrityError`), path traversal `400`/`404`. |
| **Frontend Unit & Component** | Vitest + React Testing Library | `playerStore` queue/shuffle/repeat transitions, loading/empty/error UI states, form validation, TanStack Query cache invalidation. |
| **End-to-End** | Playwright | 8 critical journeys: browse/search, play/seek MP3 & persistence across **SPA route navigation**, register/login, like/unlike, playlist CRUD/reorder, **database-backed user data persistence across full page reload** (session, likes, playlists, order—not mid-stream audio resume), non-admin denial, cross-user playlist denial. |
| **CI Gates** | GitHub Actions | Ruff lint/format, Mypy, Pytest, `tsc --noEmit`, Vitest, `vite build`, Playwright E2E. |

---

## 13. Deployment Strategy (Low-Cost Options)

| Component | Recommended Option | Free / Low-Cost Tier | Trade-offs & Notes |
|---|---|---|---|
| **Frontend SPA** | **Cloudflare Pages** (or Vercel) | **$0/mo** (unlimited bandwidth on CF Pages) | Configure SPA fallback (`/* -> /index.html`). |
| **Backend API** | **Railway** or **Fly.io** (or Render) | **$0–$5/mo** (single Docker container, **strictly `--workers 1`, 1 instance**) | Required for in-memory rate limiting & local state; migrate rate limiter to Redis/Cloudflare WAF before scaling >1 worker/instance. |
| **PostgreSQL** | **Neon** or **Supabase** (or Railway Postgres) | **$0/mo** (Neon 0.5 GB free tier) | Enable automated backups; run `alembic upgrade head` as a release step. |
| **Media Storage** | **Cloudflare R2** | **$0/mo** (10 GB storage, 10M reads, **$0 egress**) | Private bucket with presigned URLs + strict CORS for frontend origin. |

> [!TIP]
> **Cookie Domain Tip:** Host the SPA at `tuneflow.yourdomain.com` and the API at `api.tuneflow.yourdomain.com` (or proxy `/api/*` through Cloudflare) so `SameSite=Lax` cookies work seamlessly without cross-site cookie blocking.

---

## 14. Milestone Implementation Roadmap

*(Full details, files affected, acceptance criteria, and required tests in [implementation-roadmap.md](implementation-roadmap.md).)*

- **M0:** Foundation, Docker Compose Postgres, `/health/*`, CI skeleton.
- **M1:** Core DB schema (`album_artists`, `track_artists`, explicit `IS NOT NULL` & non-empty `btrim` publication `CHECK`), seed script, public catalog APIs & browse UI.
- **M2:** Persistent `<audio>` player (SPA route persistence), anonymous published playback (rate-limited `/playback-url`), MP3-only MVP format, Zustand store, `LocalStorage` byte-range streaming (`200`/`206`/`416`).
- **M3:** PostgreSQL Full-Text Search (`tsvector` + GIN) with transactional index maintenance across track/album/artist mutations & `/search` UI.
- **M4:** Auth, Argon2id, `HttpOnly` sessions, session-bound CSRF + `tuneflow_preauth_nonce` HMAC pre-auth CSRF + strict `Origin` check, single-worker/single-instance rate limiting, RBAC.
- **M5:** Likes, playlists (private + public by UUID URL, positive-offset reorder preserving `CHECK(position >= 0)` + 1:1 validation), best-effort `play_events` & recently played.
- **M6:** Cloudflare R2 adapter, creates/updates `backend/Dockerfile` with `ffmpeg`/`ffprobe` + documents local FFprobe setup, direct-to-R2 presigned MP3/artwork uploads verified via `HEAD` + ranged `GET` + **`ffprobe` + bounded `ffmpeg` decode pass** (MP3) & **Pillow** (artwork) with `rejected` cleanup, HTTP/HTTPS license validation, admin dashboard.
- **M7:** Playwright E2E suite (SPA playback vs DB-backed reload persistence), security headers, log redaction, accessibility audit.
- **M8:** Finalizes the **same** `backend/Dockerfile` from M6 for production (non-root, 1 worker / 1 instance, no competing backend Dockerfiles) & portfolio polish.

---

## 15. Risk Register

*(Full 13-item register in [risk-register.md](risk-register.md).)*

Top 4 risks to watch:
1. **R-01:** Signed R2 URL expiring during a long pause (mitigated by automatic transparent refresh + seek restore).
2. **R-03:** R2 CORS / `Range` header mismatch in production (mitigated by explicit bucket CORS + M6 real-bucket test).
3. **R-08:** Cross-origin cookie blocking or pre-auth/double-submit CSRF bypass (mitigated by same-site hosting + `tuneflow_preauth_nonce` HMAC pre-auth CSRF + signed context-bound Double-Submit CSRF + strict `Origin` check).
4. **R-11:** Corrupt MP3 frames, image decompression bombs, or upload spoofing (mitigated by MP3-only MVP + `HEAD` + ranged `GET` + **`ffprobe` + `ffmpeg` decode pass** + **Pillow** validation + `rejected` cleanup).

---

## 16. Open Questions & Decisions Requiring Your Approval

All major architectural questions are resolved in the planning docs (`backend/Dockerfile` owned in M6 and finalized in M8, complete `ffprobe` + `ffmpeg` decode pass + Pillow upload validation, CSRF-exempt non-mutating `/playback-url` with strict `Origin`/JSON/rate-limit, `TRUSTED_PROXY_IPS` handling, and `rejected` upload cleanup). Please confirm the following final items before we start **M0**:

1. **Cloudflare R2 & Hosting:** Confirm keeping M0–M5 100% local and finalizing Cloudflare R2 / cloud hosting accounts at M6/M8.
2. **M0 Greenlight:** Confirm explicit approval of these final planning documents so we can begin **Milestone M0**.
