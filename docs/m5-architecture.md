# TuneFlow — Milestone M5 Architecture: Library, Playlists & Listening History

- **Milestone:** M5 — Library, Playlists & Listening History
- **Published M5.2 Feature Commit:** `main` @ `13e009e346f59086961cae6c3b480eb9d46fc2f6` (`feat(library): add liked-tracks API and tests`)
- **Pre-Stage-0 Repository Audit Baseline:** `main` @ `f4e9190236274b177daf5a2ac099225991cf17a8` (CI run `50101948258`, `success` across all 4 jobs)
- **Published M5.3 Implementation Baseline:** `3c1b65e6228e86c4a90f28cc611ec7b524672b2d` (`docs(m5): finalize M5.3 architecture and implementation plan`; CI run `50328154628`, `success` across all 4 jobs)
- **Published M5.3 Feature Commit:** `58afb53afd6c1c05433259258d42d523f1dd2728` (`feat(playlists): add playlist API endpoints and tests`)
- **Published M5.4 Feature Commit (Verified Baseline):** `775e495585dff971070640c3544356bf2f525210` (`chore(playback): add event retention cleanup CLI`; CI run `50895856105`, `success` across all 4 jobs)
- **Status:** In Progress (`M5.1`–`M5.4` Complete & Published; `M5.5` Planning & Design Reconciliation Complete — Not Started; `M5.6` Pending)
- **Baseline & Stage 0 Finalization Note:** `13e009e346f59086961cae6c3b480eb9d46fc2f6` is the historical published M5.2 feature commit, and `f4e9190236274b177daf5a2ac099225991cf17a8` is the earlier pre-Stage-0 repository audit baseline (incorporating the three pre-`M5.3` audit commits `3b5a9a13024124139b696af399ccf38c0a8c73db`, `aab77ea2ada749c9ff5e257f32c1ff65bfa656aa`, and `f4e9190236274b177daf5a2ac099225991cf17a8`, verified by CI run `50101948258`). Stage 0 documentation changes were published in commit `3c1b65e6228e86c4a90f28cc611ec7b524672b2d` (parent `f4e9190236274b177daf5a2ac099225991cf17a8`), verified synchronized with `origin/main`, and passed GitHub Actions CI run `50328154628` across all four jobs (`Frontend Typecheck, Test & Build`, `Backend Lint, Typecheck & Tests`, `Real-Browser Playwright E2E`, and `Separate-Subdomain Auth & Playback E2E`). M5.3 (`modules/playlists`, `b520296`..`58afb53afd6c1c05433259258d42d523f1dd2728`) and M5.4 (`modules/playback` + `scripts/cleanup_play_events.py`, `bd1749d`..`775e495585dff971070640c3544356bf2f525210`, CI run `50895856105`) are complete and published. M5.5 implementation has not started.
- **References:**
- [Implementation Roadmap](implementation-roadmap.md)
- [M5 Implementation Plan](m5-implementation-plan.md)
- [Architecture Decisions (ADRs)](architecture-decisions.md)
- [Architecture Review](architecture-review.md)
- [M4 Architecture](m4-architecture.md)
- [Risk Register](risk-register.md)
- [Technical Blueprint](TuneFlow_Technical_Blueprint.md)

---

## 1. Architectural Goals & Scope Boundaries

### 1.1 Objectives
1. **Personal Library (`liked_tracks`):** Enable authenticated listeners to idempotently like and unlike published tracks and browse their paginated liked-tracks collection, backed by PostgreSQL composite primary keys and session-derived `user_id`.
2. **Playlists & Visibility (`playlists`, `playlist_tracks`):** Enable authenticated listeners to create, view, update, delete, populate, and reorder playlists with strict ownership enforcement (`private` playlists non-disclosing to non-owners via `404`; `public` playlists readable by UUID URL for any visitor including anonymous users, with owner-only mutations).
3. **Transaction-Safe Positive-Offset Reordering:** Reorder playlist tracks atomically inside a single PostgreSQL transaction using `SELECT ... FOR UPDATE` on the parent `playlists` row, 1:1 exact-set validation, and a two-phase positive-offset shift that preserves `CHECK (position >= 0)` and `UNIQUE (playlist_id, position)` at every row write.
4. **Best-Effort Listening History (`play_events`):** Extend the existing `playback` module to record meaningful play events from authenticated listeners with an explicit untrusted-telemetry boundary, duration sanity bounds, per-playback `idempotency_key` deduplication, and paginated collapsed `GET /me/recently-played` queries—without altering anonymous `POST /tracks/{track_id}/playback-url` behavior.
5. **Frontend Library & Player Telemetry:** Replace the `/library` placeholder with protected `/library`, `/liked`, and `/recently-played` views plus public/owner-editable `/playlist/:playlistId`, integrated into `AppShell` and TanStack Query while preserving uninterrupted `<PlayerBar />` audio across SPA navigation.

### 1.2 Explicit Non-Goals (Out of Scope for M5)
- **No M6 upload/admin work:** No `uploads` table, no `0005_uploads.py`, no `R2Storage`, no `/admin` dashboard, no playlist custom artwork uploads.
- **No social/collaborative playlist features:** No collaborative playlists, no playlist followers, no public playlist discovery/browse feeds, no custom sharing slugs, no user activity feeds.
- **No saved albums or artist following** (deferred post-MVP per Roadmap §1).
- **No authoritative playback/royalty tracking:** `play_events` is strictly best-effort listening history and future Phase 2 recommendation input.
- **No multi-worker Redis/distributed state:** Preserve TuneFlow's `--workers 1` / `1` instance MVP architecture (ADR-005).

---

## 2. System & Security Context

```mermaid
flowchart TB
  subgraph Browser["Browser (React 19 + TypeScript SPA)"]
    Pages["Routes\n• /library, /liked, /recently-played (ProtectedRoute)\n• /playlist/:playlistId (Public UUID or Owner)"]
    RQ["TanStack Query\n(libraryQueryKeys + authQueryKeys)"]
    Player["PlayerBar + useAudioController\n• Single persistent <audio>\n• Active-segment stopwatch (performance.now())\n• Map<userId, Set<AbortController>> + frozen payload retries"]
    Client["shared/api/client.ts\n• credentials: include + in-memory X-CSRF-Token\n• skipCsrf: true ONLY on /tracks/{id}/playback-url"]
  end

  subgraph Backend["FastAPI Modular Monolith (--workers 1)"]
    Sec["core/security.py + auth/dependencies.py\n• require_origin_and_referer\n• require_csrf (session-bound)\n• get_optional_auth_context / get_current_user"]
    RL["core/rate_limit.py\n(Bounded 7-limiter budget: playback_ip + playback_events (per-user) + 5 auth limiters)"]
    LibMod["modules/library/\n(/me/liked-tracks, /me/liked-tracks/ids)"]
    PlMod["modules/playlists/\n(/playlists, /me/playlists, /playlists/{id}/tracks*)"]
    PlayMod["modules/playback/\n(/tracks/{id}/playback-url, /playback/events, /me/recently-played)"]
    CatRepo["modules/catalog/repository.py\n(Published track filtering & eager loading)"]
  end

  PG[("PostgreSQL 16\nplaylists, playlist_tracks, liked_tracks, play_events\n(+ users, sessions, tracks)")]

  Pages --> RQ
  RQ --> Client
  Player -->|"Authenticated threshold reached"| Client
  Client -->|"HTTPS/HTTP JSON + Cookies + X-CSRF-Token"| Sec
  Sec --> RL
  Sec --> LibMod
  Sec --> PlMod
  Sec --> PlayMod
  LibMod --> CatRepo
  PlMod --> CatRepo
  PlayMod --> CatRepo
  LibMod --> PG
  PlMod --> PG
  PlayMod --> PG
```

---

## 3. Database Design & Migration Strategy (`0004_library_playlists_history.py`)

### 3.1 Migration Chain Reconciliation
Earlier planning docs (`docs/implementation-roadmap.md` §2) assigned revision `0004` to both M5 (`0004_library_playlists_history.py`) and M6 (`0004_uploads.py`). That conflict is resolved as:
- `0001_initial_catalog.py` (`revision = "0001"`, `down_revision = None`)
- `0002_search_vectors.py` (`revision = "0002"`, `down_revision = "0001"`)
- `0003_auth_constraints.py` (`revision = "0003"`, `down_revision = "0002"`)
- **M5:** `0004_library_playlists_history.py` (`revision = "0004"`, `down_revision = "0003"`)
- **M6:** `0005_uploads.py` (`revision = "0005"`, `down_revision = "0004"`)

The migration sequence remains strictly linear (`0001 -> 0002 -> 0003 -> 0004 -> 0005`). Migration `0004` must use only `alembic.op` and `sqlalchemy` primitives—**zero `app.*` imports**—and must be cleanly reversible via `downgrade()`. All four ORM models must be registered in `backend/app/models/__init__.py` so `backend/alembic/env.py` (`target_metadata = Base.metadata`) yields a clean `alembic check`.

### 3.2 Entity-Relationship Diagram

```mermaid
erDiagram
  users ||--o{ playlists : "owns (CASCADE)"
  users ||--o{ liked_tracks : "likes (CASCADE)"
  users ||--o{ play_events : "generates (CASCADE)"
  users ||--o{ playlist_tracks : "added_by (SET NULL)"
  playlists ||--o{ playlist_tracks : "contains (CASCADE)"
  tracks ||--o{ playlist_tracks : "referenced in (CASCADE)"
  tracks ||--o{ liked_tracks : "liked by (CASCADE)"
  tracks ||--o{ play_events : "played in (CASCADE)"

  playlists {
    uuid id PK
    uuid owner_id FK
    varchar_150 name
    text description
    varchar_20 visibility
    timestamptz created_at
    timestamptz updated_at
  }

  playlist_tracks {
    uuid playlist_id PK,FK
    uuid track_id PK,FK
    integer position
    timestamptz added_at
    uuid added_by FK
  }

  liked_tracks {
    uuid user_id PK,FK
    uuid track_id PK,FK
    timestamptz created_at
  }

  play_events {
    uuid id PK
    uuid user_id FK
    uuid track_id FK
    varchar_64 idempotency_key
    timestamptz started_at
    integer played_ms
    varchar_50 source
    timestamptz created_at
  }
```

### 3.3 Table Specifications

All constraint and index names conform to `NAMING_CONVENTION` in `backend/app/core/database.py`.

#### `playlists` (`backend/app/models/playlist.py`)
| Column | Type | Nullable | Default | Constraints / Notes |
|---|---|---|---|---|
| `id` | `UUID(as_uuid=True)` | `False` | `uuid.uuid4` | `PRIMARY KEY` (`pk_playlists`) |
| `owner_id` | `UUID(as_uuid=True)` | `False` | — | `FOREIGN KEY (owner_id) REFERENCES users(id) ON DELETE CASCADE` (`fk_playlists_owner_id_users`) |
| `name` | `String(150)` | `False` | — | `CHECK (length(btrim(name)) > 0 AND name !~ '^[[:space:]]*$')` (`ck_playlists_name_nonempty`) |
| `description` | `Text` | `True` | `None` | Bounded to `<= 1000` chars at Pydantic/service layer |
| `visibility` | `String(20)` | `False` | `'private'` | `CHECK (visibility IN ('private', 'public'))` (`ck_playlists_visibility_valid`) |
| `created_at` | `DateTime(timezone=True)` | `False` | `func.now()` | Server UTC timestamp |
| `updated_at` | `DateTime(timezone=True)` | `False` | `func.now()` | Server default `now()`, ORM `onupdate=func.now()`; must be bumped explicitly in SQL/service within the same transaction on track add, actual track removal (not no-op deletes), and reorder |

- **Indexes:** `ix_playlists_owner_id_updated_at` on `(owner_id, updated_at)` (serves `WHERE owner_id = :uid ORDER BY updated_at DESC, id ASC` via PostgreSQL backward index scan with zero `alembic check` reflection quirks).
- **Schema Reconciliation Note (`cover_key`):** Earlier blueprint drafts (`TuneFlow_Technical_Blueprint.md` §6.1, `architecture-review.md` §6.1) included `cover_key TEXT NULL` on `playlists`. Because M5 has no custom playlist cover upload (artwork upload is M6 admin-only for albums/tracks), `cover_key` is intentionally omitted in `0004` to keep the schema minimal and free of dead columns.

#### `playlist_tracks` (`backend/app/models/playlist.py`)
| Column | Type | Nullable | Default | Constraints / Notes |
|---|---|---|---|---|
| `playlist_id` | `UUID(as_uuid=True)` | `False` | — | Composite PK (`pk_playlist_tracks`), `FK -> playlists.id ON DELETE CASCADE` |
| `track_id` | `UUID(as_uuid=True)` | `False` | — | Composite PK (`pk_playlist_tracks`), `FK -> tracks.id ON DELETE CASCADE` |
| `position` | `Integer` | `False` | — | `CHECK (position >= 0)` (`ck_playlist_tracks_position_non_negative`) |
| `added_at` | `DateTime(timezone=True)` | `False` | `func.now()` | Server UTC timestamp |
| `added_by` | `UUID(as_uuid=True)` | `True` | `None` | `FK -> users.id ON DELETE SET NULL` (`fk_playlist_tracks_added_by_users`) |

- **Constraints & Indexes:**
  - `PRIMARY KEY (playlist_id, track_id)` (`pk_playlist_tracks`) prevents duplicate tracks inside a playlist.
  - `UNIQUE (playlist_id, position)` (`uq_playlist_tracks_playlist_id_position`) prevents duplicate ordering positions and backs `(playlist_id, position)` ordered scans without requiring a redundant non-unique index on the same pair.
  - `ix_playlist_tracks_track_id` on `(track_id)` accelerates `tracks` cascade deletes and archival checks.
- **Justification for `added_by`:** Kept nullable with `ON DELETE SET NULL` to align with `architecture-review.md` §6.1 and record insertion provenance cleanly; in M5 MVP, `added_by` is always populated with `current_user.id` (`== playlist.owner_id`).

#### `liked_tracks` (`backend/app/models/library.py`)
| Column | Type | Nullable | Default | Constraints / Notes |
|---|---|---|---|---|
| `user_id` | `UUID(as_uuid=True)` | `False` | — | Composite PK (`pk_liked_tracks`), `FK -> users.id ON DELETE CASCADE` |
| `track_id` | `UUID(as_uuid=True)` | `False` | — | Composite PK (`pk_liked_tracks`), `FK -> tracks.id ON DELETE CASCADE` |
| `created_at` | `DateTime(timezone=True)` | `False` | `func.now()` | Server UTC timestamp |

- **Indexes:**
  - `ix_liked_tracks_user_id_created_at` on `(user_id, created_at)` (PostgreSQL backward index scan serves `WHERE user_id = :uid ORDER BY created_at DESC`).
  - `ix_liked_tracks_track_id` on `(track_id)` (supports FK cascade deletes).

#### `play_events` (`backend/app/models/playback.py`)
| Column | Type | Nullable | Default | Constraints / Notes |
|---|---|---|---|---|
| `id` | `UUID(as_uuid=True)` | `False` | `uuid.uuid4` | `PRIMARY KEY` (`pk_play_events`) |
| `user_id` | `UUID(as_uuid=True)` | `False` | — | `FK -> users.id ON DELETE CASCADE` |
| `track_id` | `UUID(as_uuid=True)` | `False` | — | `FK -> tracks.id ON DELETE CASCADE` |
| `idempotency_key` | `String(64)` | `False` | — | `CHECK (length(btrim(idempotency_key)) > 0)` (`ck_play_events_idempotency_key_nonempty`) |
| `started_at` | `DateTime(timezone=True)` | `False` | — | Client-reported UTC start timestamp (untrusted diagnostic metadata only; never used for ordering) |
| `played_ms` | `Integer` | `False` | — | `CHECK (played_ms >= 0)` (`ck_play_events_played_ms_non_negative`) |
| `source` | `String(50)` | `True` | `None` | Optional UI context allowlist (`home`, `album`, `artist`, `search`, `playlist`, `liked`, `recently_played`, `queue`, `player`) |
| `created_at` | `DateTime(timezone=True)` | `False` | `func.now()` | Authoritative server-generated UTC recording timestamp (used for `played_at`, ordering, and retention) |

- **Design Note (`ended_at` omitted):** Because the frontend submits a single event when the meaningful-play threshold is crossed (and playback may continue afterwards) without an event-update protocol, `ended_at` is intentionally excluded from the MVP schema, ORM, and API contracts.
- **Constraints & Indexes:**
  - `UNIQUE (user_id, idempotency_key)` (`uq_play_events_user_id_idempotency_key`).
  - `ix_play_events_user_id_created_at` on `(user_id, created_at)` (serves chronological history queries via backward index scan).
  - `ix_play_events_user_id_track_id_created_at` on `(user_id, track_id, created_at)` (serves per-track latest-occurrence collapse in `GET /me/recently-played`).
  - `ix_play_events_created_at` on `(created_at)` (supports bounded retention cleanup).

### 3.4 Deletion, Archival & Unpublish Semantics

| Event | `liked_tracks` | `playlists` & `playlist_tracks` | `play_events` |
|---|---|---|---|
| **User deleted** (`DELETE FROM users`) | Rows cascade-deleted (`ON DELETE CASCADE`). | Owned `playlists` cascade-deleted, which cascades `playlist_tracks`. `added_by` on any other playlist becomes `NULL` (`ON DELETE SET NULL`). | Rows cascade-deleted (`ON DELETE CASCADE`). |
| **Playlist deleted** (`DELETE /playlists/{id}`) | Unchanged. | `playlists` row deleted; `playlist_tracks` cascade-deleted (`ON DELETE CASCADE`). | Unchanged. |
| **Track hard-deleted** (`DELETE FROM tracks`, e.g., admin cleanup of test/draft data) | Rows cascade-deleted (`ON DELETE CASCADE`). | Rows cascade-deleted (`ON DELETE CASCADE`). Sparse gaps in remaining `playlist_tracks.position` remain valid (`>= 0`, unique) and normalize on next reorder; `POST /tracks` queries raw `MAX(position)` and computes `0 if max_pos is None else max_pos + 1` in Python, never `COUNT(*)`. | Rows cascade-deleted (`ON DELETE CASCADE`). |
| **Track unpublished (`draft`) or `archived`** | Row is **preserved** in DB (so re-publishing restores it), **excluded** from `GET /me/liked-tracks` and `GET /me/liked-tracks/ids`, **rejected** (`404`) on new `PUT /me/liked-tracks/{id}`, and **allowed** (`204`) on `DELETE /me/liked-tracks/{id}` so users can clean up stale items. | Row is **preserved** in DB, **excluded** from `GET /me/playlists` `track_count` and `GET /playlists/{id}` `tracks` and `track_count` (while continuing to occupy a physical membership slot toward `MAX_PLAYLIST_TRACKS = 500` until removed), **rejected** (`404` after playlist write authorization) on `POST /playlists/{id}/tracks`, and **allowed** (`204`) on `DELETE /playlists/{id}/tracks/{track_id}`. During `PUT /playlists/{id}/tracks/order`, exact-set validation covers all visible (`published`) tracks while any hidden non-published rows are retained and moved cleanly to trailing positions `K..N-1` preserving relative order (see §5). | Row is **preserved** in DB, **excluded** from `GET /me/recently-played`, and **rejected** (`404`) on new `POST /playback/events`. |

---

## 4. API Contracts & Authorization Matrix (`/api/v1`)

All error responses use the standard `AppError` envelope:
`{ "error": { "code": "...", "message": "...", "request_id": "..." } }`.
All list endpoints use `PaginatedResponse[T]`:
`{ "items": [...], "page": 1, "page_size": 20, "total": 0 }` (`page >= 1`, `1 <= page_size <= 50`).
Every state-changing (`POST`, `PUT`, `PATCH`, `DELETE`) M5 route enforces `require_origin_and_referer` -> `require_csrf` -> `get_current_user` in dependency order (`Origin` / `CSRF` fail first with `403`, whereas an anonymous request carrying valid `Origin` and a valid pre-auth `tuneflow_preauth_nonce` + HMAC `"p"` CSRF token passes `require_csrf` and fails at `get_current_user` with `401 unauthenticated`). Only `POST /tracks/{track_id}/playback-url` retains its M2/ADR-003 CSRF exemption. Within `modules/playlists/router.py`, declare `PUT /playlists/{playlist_id}/tracks/order` before `DELETE /playlists/{playlist_id}/tracks/{track_id}` so unexpected HTTP methods targeting `/tracks/order` resolve to `405` rather than UUID-parsing `"order"` (`422`).

### 4.1 Endpoint & Authorization Matrix

| Method & Path | Auth | CSRF & Origin | Owner / Visibility Rule | Success Response | Error / Status Codes |
|---|---|---|---|---|---|
| `GET /me/liked-tracks` | `get_current_user` | Safe (`GET`) | Scoped to `current_user.id` | `200 PaginatedResponse[LikedTrackItem]` | `200`, `401`, `422` |
| `GET /me/liked-tracks/ids` | `get_current_user` | Safe (`GET`) | Scoped to `current_user.id` | `200 LikedTrackIdsResponse` | `200`, `401` |
| `PUT /me/liked-tracks/{track_id}` | `get_current_user` | `Origin` + `require_csrf` | Session `user_id`; published track only | `204 No Content` | `204`, `401`, `403`, `404` |
| `DELETE /me/liked-tracks/{track_id}` | `get_current_user` | `Origin` + `require_csrf` | Session `user_id`; idempotent | `204 No Content` | `204`, `401`, `403` |
| `POST /playlists` | `get_current_user` | `Origin` + `require_csrf` | `owner_id = current_user.id` | `201 PlaylistDetail` (`tracks: []`, `track_count: 0`) | `201`, `401`, `403`, `409`, `422` |
| `GET /me/playlists` | `get_current_user` | Safe (`GET`) | Scoped to `owner_id == current_user.id` | `200 PaginatedResponse[PlaylistSummary]` | `200`, `401`, `422` |
| `GET /playlists/{playlist_id}` | `get_optional_auth_context` | Safe (`GET`) | Public -> anyone; Private -> owner only, else `404` | `200 PlaylistDetail` | `200`, `404` |
| `PATCH /playlists/{playlist_id}` | `get_current_user` | `Origin` + `require_csrf` | Owner only (`404` private/missing, `403` public non-owner) | `200 PlaylistDetail` | `200`, `401`, `403`, `404`, `422` |
| `DELETE /playlists/{playlist_id}` | `get_current_user` | `Origin` + `require_csrf` | Owner only (`404` private/missing, `403` public non-owner) | `204 No Content` | `204`, `401`, `403`, `404` |
| `POST /playlists/{playlist_id}/tracks` | `get_current_user` | `Origin` + `require_csrf` | Owner authz first (`404`/`403`), then published track check (`409` dup/limit/overflow) | `201 PlaylistTrackItem` | `201`, `401`, `403`, `404`, `409`, `422` |
| `DELETE /playlists/{playlist_id}/tracks/{track_id}` | `get_current_user` | `Origin` + `require_csrf` | Owner only (`404`/`403`); idempotent | `204 No Content` | `204`, `401`, `403`, `404` |
| `PUT /playlists/{playlist_id}/tracks/order` | `get_current_user` | `Origin` + `require_csrf` | Owner only (`404`/`403`); positive-offset 1:1 reorder | `200 PlaylistDetail` | `200`, `401`, `403`, `404`, `409`, `422` |
| `POST /tracks/{track_id}/playback-url` | Public (Published) | `Origin` + JSON + RL (**CSRF-Exempt**) | Preserved unchanged from M2 | `200 PlaybackUrlResponse` | `200`, `403`, `404`, `415`, `422`, `429`, `503` |
| `POST /playback/events` | `get_current_user` | `Origin` + `require_csrf` + RL | Session `user_id`; published track; sanity + threshold | `201` / `200 PlayEventRecordResponse` | `201`, `200`, `401`, `403`, `404`, `409`, `422`, `429`, `503` |
| `GET /me/recently-played` | `get_current_user` | Safe (`GET`) | Scoped to `current_user.id`; collapsed latest per track | `200 PaginatedResponse[RecentlyPlayedItem]` | `200`, `401`, `422` |

### 4.2 Non-Disclosing Private Playlist Rule (`404` vs `403`)
- **Viewer-Specific HTTP Caching (`Cache-Control: private, no-store` + `Pragma: no-cache` on Every Response, Including `404`):** Because `GET /playlists/{playlist_id}` returns viewer-dependent `is_owner: bool` (and HTTP `404` responses can be heuristically cached, risking reuse of a non-owner's viewer-dependent `404` for the playlist owner), **every** response from `GET /playlists/{playlist_id}`—including `200` (public playlist or owner viewing private playlist) AND `404 playlist_not_found` (anonymous/non-owner private access or missing playlist)—MUST return `Cache-Control: private, no-store` and `Pragma: no-cache`.
  - *Implementation rule (`core/errors.py` `exc.headers`):* FastAPI's `handle_app_error` builds a fresh `JSONResponse(headers=exc.headers)` and discards headers attached only to an injected `Response` when `AppError` is raised. Therefore, the `GET /playlists/{playlist_id}` route handler sets both headers on `response.headers` for `200 OK` **and** attaches `{"Cache-Control": "private, no-store", "Pragma": "no-cache"}` to `exc.headers` on any raised `AppError` (preserving `PlaylistsService` HTTP-header independence).
  - Likewise, user-scoped `GET /me/*` endpoints (`/me/liked-tracks`, `/me/liked-tracks/ids`, `/me/playlists`, `/me/recently-played`) set `Cache-Control: private, no-store` and `Pragma: no-cache` on **successful `200 OK` responses** (Option A, matching TuneFlow's existing `/users/me` and `/auth/me` pattern). Unlike `GET /playlists/{id}`—whose `404` is heuristically cacheable per RFC 9111 and shares a URL with owner `200`s—`GET /me/*` endpoints return `401` (`Depends(get_current_user)`) and `422` (`RequestValidationError`) before route execution, contain zero private user data on error, and are not heuristically cacheable; guaranteeing these headers on `422` without modifying `get_current_user` or duplicating `core/errors.py` formatters would require global path-matching middleware in `main.py` or path checks in `core/errors.py`. Setting the headers on `response: Response` inside each `GET /me/*` route handler keeps caching policy scoped exclusively to those endpoints with zero impact on unrelated routes.
- If `playlist` does not exist OR (`playlist.visibility == "private"` and caller is anonymous or `caller.id != playlist.owner_id`): return **`404 Not Found`** (`code: "playlist_not_found"`, `"Playlist not found"`). Returning `404` consistently prevents a non-owner from distinguishing a private playlist UUID from a nonexistent UUID across `GET`, `PATCH`, `DELETE`, `POST /tracks`, `DELETE /tracks/{track_id}`, and `PUT /tracks/order`.
- If `playlist.visibility == "public"`: the resource's existence is intentionally public by UUID URL. Non-owners may `GET /playlists/{playlist_id}` (`200`, with `is_owner: false`), while any authenticated non-owner attempting `PATCH`, `DELETE`, `POST /tracks`, `DELETE /tracks/{track_id}`, or `PUT /tracks/order` receives **`403 Forbidden`** (`code: "playlist_forbidden"`, `"You do not have permission to modify this playlist"`). Unauthenticated callers on unsafe endpoints always fail first at `get_current_user` with `401 unauthenticated` (after `Origin` + `CSRF`).
- **Authorization-Before-Track-Lookup Rule (`POST /playlists/{playlist_id}/tracks`):** Playlist locking (`FOR UPDATE`) and ownership/visibility authorization (`_authorize_write`) MUST run **before** checking `Track.status == "published"`. Thus an authenticated non-owner submitting a draft, archived, or nonexistent `track_id` to a `public` playlist receives `403 playlist_forbidden` (and `404 playlist_not_found` for a `private` playlist), never `404 track_not_found`—preventing track existence or publication probing through another user's playlist.

### 4.3 Detailed Schemas

#### Library (`modules/library/schemas.py`, `repository.py`, `service.py`)
- `LikedTrackItem`: `{ track: TrackSummary, liked_at: datetime }`
- `LikedTrackIdsResponse`: `{ track_ids: list[uuid.UUID] }` — ordered deterministically by `LikedTrack.track_id ASC` (ascending UUID) while filtered to `user_id == current_user.id` and `Track.status == "published"`, avoiding full `TrackSummary` joins/serialization.
- **Paginated List & ORM Eager Loading (`GET /me/liked-tracks`):** Uses `page=1`, `page_size=20` (`page >= 1`, `1 <= page_size <= 50`) returning `PaginatedResponse[LikedTrackItem]`, ordered by `LikedTrack.created_at DESC, LikedTrack.track_id ASC` (`total` computed with the exact same `user_id == current_user.id` and `Track.status == "published"` filters). Because `LikedTrack.track` and `Track.{album,artist_credits,track_genres}` all use `lazy="raise"`, `LibraryRepository.list_liked_tracks` selects `LikedTrack`, joins `LikedTrack.track`, and chains `selectinload(LikedTrack.track)` into `Track.album`, `Track.artist_credits -> TrackArtist.artist`, and `Track.track_genres -> TrackGenre.genre` so `LibraryService` can call `map_track_summary(row.track)` with `liked_at=row.created_at`.
- **Response Caching Contract (`GET /me/liked-tracks`, `GET /me/liked-tracks/ids` — Option A):** Both endpoints set `Cache-Control: private, no-store` and `Pragma: no-cache` on the injected FastAPI `Response` inside the route handler, covering **successful `200 OK` responses only**. FastAPI resolves `Depends(get_current_user)` (`401 AppError`) and query validation (`422 RequestValidationError`) before invoking the handler and routes exceptions to `core/errors.py` (`build_error_response`), which replaces any injected `Response` object with a fresh `JSONResponse`. Thus `401` and `422` retain standard error responses (`ErrorResponse` with `request_id`, no private data) without requiring no-store headers, keeping the caching policy strictly scoped to `modules/library/router.py` without touching `main.py`, `core/errors.py`, or shared `get_current_user`.
- **Concurrency & Idempotency (`PUT` & `DELETE`):** `PUT /me/liked-tracks/{track_id}` checks `CatalogRepository.get_published_track(track_id)` (`404 track_not_found` if absent/draft/archived) and executes PostgreSQL `INSERT ... ON CONFLICT (user_id, track_id) DO NOTHING`. Concurrent duplicate `PUT`s from double-clicks or multiple tabs produce exactly one row and both return `204 No Content` with zero `500` errors. `DELETE /me/liked-tracks/{track_id}` deletes directly by `(current_user.id, track_id)` without requiring a published-track lookup (allowing users to clean up likes after a track is archived/unpublished) and returns `204 No Content` whether or not a row existed. Neither `PUT` nor `DELETE` ever accepts `user_id` from path, query, or body.

#### Playlists (`modules/playlists/schemas.py`, `repository.py`, `service.py`)
- Limits & Validation:
  - `name`: stripped `str`, `1..150` chars (`not name.strip()` rejected with `422 validation_error`). Duplicate playlist names owned by the same user are permitted.
  - `description`: optional `str`, normalized **before** its field-level `max_length=1000` check (`@field_validator("description", mode="before")` stripping outer whitespace and normalizing `""` / `"   "` / `None` to `None`). Consequently, raw input exceeding `1,000` characters whose stripped value is `<= 1,000` characters is accepted, while stripped values `> 1,000` characters fail with `422 validation_error`.
  - `visibility`: `Literal["private", "public"]`, default `"private"`.
  - `MAX_PLAYLISTS_PER_USER = 100` (`409 playlist_limit_exceeded`; positive `>= 1` `Settings` validator).
  - `MAX_PLAYLIST_TRACKS = 500` (`409 playlist_track_limit_exceeded`; positive `>= 1` `Settings` validator, with no extra configuration upper bound — service-layer `MAX_SAFE_PLAYLIST_POSITION` checks remain authoritative for safe append and reorder position allocation, separate from physical row count quota). Applied strictly against **physical `playlist_tracks` rows** (including hidden `draft`/`archived` membership rows until removed), keeping DB membership and Phase 2 `CASE` SQL bounded at `500` and preventing track republication from exceeding the quota.
- `PlaylistCreateRequest` (`extra="forbid"`): `{ name: str, description: str | None = None, visibility: Literal["private", "public"] = "private" }`. Endpoint returns **`201 PlaylistDetail`** (`tracks: []`, `track_count: 0`).
- `PlaylistUpdateRequest` (`extra="forbid"`): declares `name` (`str`) and `visibility` (`Literal["private", "public"]`) as **non-nullable** fields (using non-`None` defaults ignored unless present in `model_fields_set`), plus `description: str | None = None`:
  - `{"name": null}` and `{"visibility": null}` -> **`422 validation_error`**, rejected directly by **Pydantic field validation** because `name` and `visibility` are declared non-nullable.
  - `@field_validator("description", mode="before")` normalizes `None`, `""`, and whitespace-only strings (`"   "`) to `None`, and strips outer whitespace from non-empty descriptions **before** field-level `max_length=1000` is applied (so a padded `description` > `1,000` raw characters whose stripped value is `<= 1,000` characters is accepted, while a stripped value > `1,000` characters -> **`422 validation_error`**).
  - `@model_validator(mode="after")` inspects `model_fields_set` to reject an empty PATCH payload `{}` (`len(model_fields_set) == 0` -> **`422 validation_error`**).
  - Omitted fields -> absent from `model_fields_set`, so existing database values remain unchanged.
  - Invalid `visibility` or unknown fields (`extra="forbid"`) -> **`422 validation_error`**.
  - Endpoint returns authoritative updated **`200 PlaylistDetail`**.
- `PlaylistSummary`: `{ id: UUID, owner_id: UUID, owner_display_name: str, name: str, description: str | None, visibility: Literal["private", "public"], is_owner: bool, track_count: int, created_at: datetime, updated_at: datetime }` (where `track_count` counts **only** rows whose joined `Track.status == "published"`).
- `PlaylistTrackItem`: `{ track: TrackSummary, position: int, added_at: datetime }` (where `position` is the **actual database `PlaylistTrack.position`**, never synthesized array indices).
- `PlaylistDetail(PlaylistSummary)`: `{ ..., tracks: list[PlaylistTrackItem] }` — includes only `Track.status == "published"` tracks ordered by `PlaylistTrack.position ASC` (with `track_count` matching the visible published count).
- `PlaylistTrackAddRequest` (`extra="forbid"`): `{ track_id: UUID }`. Endpoint returns **`201 PlaylistTrackItem`** for the newly inserted track.
- `PlaylistReorderRequest` (`extra="forbid"`): `{ track_ids: list[UUID] }` (Pydantic validator rejects duplicate UUIDs in `track_ids` with `422 validation_error`). Endpoint returns authoritative updated **`200 PlaylistDetail`**.
- **Paginated Owned Playlists (`GET /me/playlists`):**
  - Scoped strictly to `Playlist.owner_id == current_user.id`, ordered deterministically by `Playlist.updated_at DESC, Playlist.id ASC`, paginated via `PaginatedResponse[PlaylistSummary]` (`page >= 1`, `1 <= page_size <= 50`).
  - `owner_display_name` is sourced from `current_user.display_name` (avoiding unnecessary `Playlist.owner` loading; `is_owner = True`), while `track_count` aggregates only `Track.status == "published"` rows in a single query (`LEFT OUTER JOIN` on `PlaylistTrack` + `Track` with `Track.status == "published"` or correlated aggregation for the listed playlists—zero N+1 queries) alongside a separate bounded total-count query (`WHERE owner_id = current_user.id`). Preserves `lazy="raise"` on `Playlist.owner` and `Playlist.tracks`.
  - Sets `Cache-Control: private, no-store` and `Pragma: no-cache` on `200 OK` responses (Option A).
- **Playlist Detail Loading (`GET /playlists/{playlist_id}`):**
  - Explicitly eager-loads `Playlist.owner` (via `selectinload`) and fetches visible published `PlaylistTrack` rows joined with `Track.status == "published"` ordered by `PlaylistTrack.position ASC`, chaining `selectinload` into `Track.album`, `Track.artist_credits -> TrackArtist.artist`, and `Track.track_genres -> TrackGenre.genre` so `map_track_summary` executes with zero lazy loads (`lazy="raise"`). Sets `Cache-Control: private, no-store` and `Pragma: no-cache` on both `200` and `404`.

#### Playback Events & History (`modules/playback/schemas.py`)
- `PlayEventSource = Literal["home", "album", "artist", "search", "playlist", "liked", "recently_played", "queue", "player"]`
- `PlayEventCreateRequest` (`extra="forbid"`):
  - `track_id: UUID`
  - `idempotency_key: str` (trimmed, `8 <= len <= 64`, regex `^[A-Za-z0-9_-]{8,64}$`)
  - `played_ms: int` (`ge=0`)
  - `started_at: datetime` (timezone-aware, normalized to UTC; validated not `> now_utc + 5m` and not `< now_utc - 7d`; stored as diagnostic metadata only, never used for ordering)
  - `source: PlayEventSource | None = None`
- `PlayEventRead`: `{ id: UUID, track_id: UUID, idempotency_key: str, started_at: datetime, played_ms: int, source: str | None, created_at: datetime }`
- `PlayEventRecordResponse`: `{ recorded: bool, reason: Literal["recorded", "deduplicated", "below_threshold"], event: PlayEventRead | None }`
- `RecentlyPlayedItem`: `{ track: TrackSummary, played_at: datetime, played_ms: int, source: str | None }` *(where `played_at` is server-generated `play_events.created_at`)*

---

## 5. Transaction-Safe Playlist Reordering & Concurrency Rules

### 5.1 Request-Scoped `AsyncSession` Transaction Pattern
- FastAPI injects a single request-scoped `AsyncSession` (`get_db_session` in `backend/app/core/database.py`, `expire_on_commit=False`) shared by `AuthService.resolve_session` (`auth/dependencies.py`) and downstream domain services.
- When `resolve_session` queries `sessions` and skips writing `last_seen_at` (`< 300s` throttle), SQLAlchemy's autobegin behavior leaves `db_session.in_transaction() == True` upon entry to `PlaylistsService`.
- **Mandatory `LibraryService` Pattern:** `PlaylistsService` MUST **never** blindly invoke `async with self._db.begin():` (which raises `InvalidRequestError` when a transaction is already begun) and MUST **never** open a second independent `AsyncSession` to work around it:
  - **Read-only operations** (`GET /me/playlists`, `GET /playlists/{playlist_id}`) execute inside the request session without committing.
  - **Write operations** (`POST /playlists`, `PATCH /playlists/{id}`, `DELETE /playlists/{id}`, `POST /playlists/{id}/tracks`, `DELETE /playlists/{id}/tracks/{track_id}`, `PUT /playlists/{id}/tracks/order`) reuse the existing autobegun request transaction, call `await self._db.rollback()` **before** raising any business `AppError` once a transaction/row lock is active (releasing `FOR UPDATE` locks immediately rather than holding them until request teardown) and on database exceptions, and call `await self._db.commit()` once all mutations succeed.
  - **Authoritative Returned Timestamps (`expire_on_commit=False`):** Core SQL updates to `playlist_tracks` do not trigger ORM `Playlist.updated_at` `onupdate=func.now()`, and `expire_on_commit=False` retains stale pre-commit attributes unless updated cleanly. Write methods explicitly bump `playlists.updated_at = func.now()` on actual mutations and use `RETURNING` / `refresh` / re-query after write/commit so returned `PlaylistDetail.updated_at` is authoritative (`PATCH`, reorder, and `POST /playlists`).

### 5.2 Positive-Offset Protocol (`PUT /playlists/{playlist_id}/tracks/order`)

PostgreSQL validates non-deferrable `UNIQUE (playlist_id, position)` constraints **row-by-row** during `UPDATE` execution, and `CHECK (position >= 0)` forbids temporary negative positions. Reordering therefore executes inside the active request database transaction as follows (rolling back explicitly before raising any `AppError` or on unexpected error):

1. **Enter mutation** using the active autobegun request `AsyncSession` (no nested `self._db.begin()`).
2. **Lock parent playlist row:**
   ```sql
   SELECT id, owner_id, visibility FROM playlists WHERE id = :playlist_id FOR UPDATE;
   ```
   - Missing or non-owner `private` -> `await self._db.rollback()` & raise `404 playlist_not_found`.
   - Non-owner `public` -> `await self._db.rollback()` & raise `403 playlist_forbidden`.
3. **Load existing playlist rows** (`SELECT pt.track_id, pt.position, t.status FROM playlist_tracks pt JOIN tracks t ON t.id = pt.track_id WHERE pt.playlist_id = :playlist_id ORDER BY pt.position ASC`).
   - Partition into `published_rows` (`status == 'published'`) and `hidden_rows` (`status != 'published'`, if any track was archived/unpublished after being added).
4. **Validate exact-set completeness:**
   - Reject duplicate IDs in `payload.track_ids` (`422 validation_error` in schema).
   - Compare `payload.track_ids` against `[row.track_id for row in published_rows]`:
     - If `len(payload.track_ids) != len(published_rows)` or `set(payload.track_ids) != {r.track_id for r in published_rows}` (missing IDs, extra IDs, hidden archived IDs, or unknown track IDs): `await self._db.rollback()` & raise **`409 Conflict`** (`code: "playlist_tracks_mismatch"`, `"Submitted track_ids do not match current playlist tracks"`).
5. **Empty / zero-visible-track shortcut:**
   - If `len(published_rows) == 0` and `len(hidden_rows) == 0`: return current empty `PlaylistDetail` (`200`) (`rollback()` / no write needed).
   - If `len(published_rows) == 0` and `len(hidden_rows) > 0`: return empty visible `PlaylistDetail` (`200`) without leaking hidden rows or modifying their positions.
6. **Compute safe positive offset & concrete `INT4` overflow guard:**
   - Let `PG_INT4_MAX = 2_147_483_647` and `MAX_SAFE_PLAYLIST_POSITION = (PG_INT4_MAX - 1) // 2` (`1_073_741_823`).
   - Let `max_pos = max(row.position for row in all_rows)`.
   - Compute `offset = max_pos + 1` in Python (always `>= 1`).
   - **Concrete overflow policy:** Verify all intermediate Phase 1 values (`max_pos + offset = 2 * max_pos + 1`) fit inside PostgreSQL `INTEGER` (`<= PG_INT4_MAX`, i.e., `max_pos <= MAX_SAFE_PLAYLIST_POSITION`). Reorder succeeds when `max_pos == 1_073_741_823`. If `max_pos > MAX_SAFE_PLAYLIST_POSITION`, **roll back and abort immediately before executing either position update phase** and raise **`409 Conflict`** (`code: "playlist_position_space_exhausted"`, `"Playlist position range exhausted"`).
   - **Equivalent append guard:** Before appending a new track in `POST /playlists/{id}/tracks` (under `SELECT ... FOR UPDATE`), query raw `SELECT MAX(position) FROM playlist_tracks WHERE playlist_id = :playlist_id` as `int | None` (never performing `COALESCE(MAX(position), -1) + 1` inside PostgreSQL `INTEGER` arithmetic, which would fail with `NumericValueOutOfRange` if an existing row sits near `INT4_MAX`), compute `next_pos = 0 if max_pos is None else max_pos + 1` in Python, and reject `next_pos > MAX_SAFE_PLAYLIST_POSITION` **before inserting** with rollback + **`409 Conflict`** (`code: "playlist_position_space_exhausted"`). This guarantees appends can allocate positions up to `1_073_741_823` and never create a position that cannot be safely reordered.
7. **Phase 1 — Shift all existing rows strictly above current range:**
   ```sql
   UPDATE playlist_tracks
   SET position = position + :offset
   WHERE playlist_id = :playlist_id;
   ```
   - *Invariant proof:* Every old position is in `[0, max_pos]`. Every new temporary position is `old_pos + (max_pos + 1) >= max_pos + 1 > max_pos`. Regardless of the physical row visit order inside PostgreSQL, no shifted value can ever collide with an unshifted row (`<= max_pos`) or another shifted row (since `+ offset` is strictly monotonic), and every value remains `>= 1 > 0`.
8. **Phase 2 — Assign dense final positions `0..N-1`:**
   - Build target position map: `0..K-1` for `payload.track_ids` in requested order, followed by `K..N-1` for any `hidden_rows` in their prior relative order (`N = K + len(hidden_rows)`).
   - Execute single atomic `CASE` update (parameterized by `track_id`, checking `result.rowcount < len(target_positions)` before committing; if lower, immediately `await self._db.rollback()` and raise **`409 Conflict`** (`code: "playlist_tracks_changed"`, `"Playlist membership changed while reordering; please retry"`) without committing partial position changes or mapping to `500`):
     ```sql
     UPDATE playlist_tracks
     SET position = CASE track_id
       WHEN :tid_0 THEN 0
       WHEN :tid_1 THEN 1
       ...
     END
     WHERE playlist_id = :playlist_id;
     ```
   - *Invariant proof:* Because `N` distinct non-negative integers fit inside `[0, max_pos]`, `N <= max_pos + 1 = offset`, so every final position `0..N-1` is strictly `< offset`. Thus no final position can ever collide with any not-yet-updated Phase 1 row (`>= offset`) or any other distinct final position, and every value is `>= 0`.
9. **Touch `playlists.updated_at = func.now()`, commit, and return authoritative `PlaylistDetail`.**

### 5.3 Concurrency, Quota Locking, Membership Mutations & Track Hard-Delete Behavior
- **Concurrent Playlist Creation Quota (`POST /playlists`, `MAX_PLAYLISTS_PER_USER = 100`):**
  1. Reuse the active request transaction (`AsyncSession`) and lock the owning user row: `SELECT id FROM users WHERE id = :user_id FOR UPDATE`.
  2. Count existing playlists: `SELECT count(*) FROM playlists WHERE owner_id = :user_id`.
  3. If `count >= settings.max_playlists_per_user`: `await self._db.rollback()` and raise **`409 Conflict`** (`code: "playlist_limit_exceeded"`).
  4. Insert the new `Playlist` row (`created_at`/`updated_at` populated cleanly), `commit()`, and return **`201 PlaylistDetail`** (`tracks: []`, `track_count: 0`).
- **Add-Track Mutation Order (`POST /playlists/{playlist_id}/tracks`):**
  1. Lock target playlist row (`SELECT ... FROM playlists WHERE id = :playlist_id FOR UPDATE`).
  2. Verify exists & `_authorize_write` (`404 playlist_not_found` for missing/private non-owner; `403 playlist_forbidden` for public non-owner — rolling back before raising).
  3. Verify `CatalogRepository.get_published_track(track_id)` is present and published (`rollback()` & raise `404 track_not_found` if not).
  4. Count physical `playlist_tracks` rows for `playlist_id` (`SELECT count(*) FROM playlist_tracks WHERE playlist_id = :playlist_id`): if `>= settings.max_playlist_tracks`, `rollback()` & raise `409 playlist_track_limit_exceeded`.
  5. Query raw `MAX(position)` as `int | None`, compute `next_pos = 0 if max_pos is None else max_pos + 1` in Python, and reject `next_pos > MAX_SAFE_PLAYLIST_POSITION` with `rollback()` + `409 playlist_position_space_exhausted`.
  6. Insert `PlaylistTrack(playlist_id=..., track_id=..., position=next_pos, added_by=current_user.id)` and `flush()`. On `IntegrityError`, roll back and inspect SQLSTATE / constraint name (matching `auth/repository.py`): map `23505` on `pk_playlist_tracks` to `409 playlist_track_exists`, while letting FK (`23503`) or unexpected integrity errors propagate cleanly instead of masking them as duplicate membership.
  7. Explicitly bump `playlists.updated_at = func.now()`, `commit()`, and return authoritative **`201 PlaylistTrackItem`**.
- **Remove-Track Mutation (`DELETE /playlists/{playlist_id}/tracks/{track_id}`):**
  1. Lock `playlists` row (`FOR UPDATE`), `_authorize_write` (`404`/`403` with `rollback()`).
  2. Execute `DELETE FROM playlist_tracks WHERE playlist_id = :playlist_id AND track_id = :track_id` (no `Track.status` requirement so stale archived tracks can be removed idempotently).
  3. Bump `playlists.updated_at = func.now()` **only when `result.rowcount > 0`** (a no-op idempotent delete must not alter `updated_at`), `commit()`, and return `204 No Content`.
- **Consistent Lock Ordering:**
  - `POST /playlists` locks only the `users` row (`FOR UPDATE`).
  - All playlist mutations (`PATCH /playlists/{id}`, `DELETE /playlists/{id}`, `POST /playlists/{id}/tracks`, `DELETE /playlists/{id}/tracks/{track_id}`, `PUT /playlists/{id}/tracks/order`) lock only the target `playlists` row (`SELECT ... FROM playlists WHERE id = :id FOR UPDATE`) **before** reading or mutating `playlist_tracks` (never acquiring a `users` lock after a `playlists` lock; if ever combined, strict lock order is `users` -> `playlists` -> `playlist_tracks`).
  - Locking the parent `playlists` row as a single-row mutex eliminates circular deadlocks between concurrent reorders and concurrent add/remove operations.
- **Isolation, Rollback & Concurrent `DELETE FROM tracks` (`ON DELETE CASCADE`):**
  - Under PostgreSQL default `READ COMMITTED`, a concurrent playlist writer blocked on `playlists FOR UPDATE` wakes up after the first transaction commits and sees the newly committed `playlist_tracks` rows—returning `409 playlist_tracks_mismatch` if a concurrent add/remove invalidated the second client's `track_ids` snapshot. Any exception between Phase 1 and Phase 2 rolls back atomically, restoring pre-reorder positions with zero partial state.
  - **Track hard-delete boundary:** The `playlist_tracks.track_id -> tracks.id ON DELETE CASCADE` foreign key deletes membership rows directly when a `tracks` row is hard-deleted without taking `playlists FOR UPDATE`, so `playlists FOR UPDATE` does **not** serialize unrelated `DELETE FROM tracks`. On `POST /playlists/{id}/tracks`, an unserialized concurrent track deletion triggers FK violation (`23503`), which must roll back and propagate through normal error handling rather than returning `409 playlist_track_exists`. On `PUT /playlists/{id}/tracks/order`, if a concurrent hard deletion removed membership rows mid-reorder (`result.rowcount < len(target_positions)` in Phase 2), the service rolls back the entire reorder transaction and raises **`409 Conflict`** (`code: "playlist_tracks_changed"`, `"Playlist membership changed while reordering; please retry"`), never committing partial changes or mapping that concurrency conflict to `500` while preserving distinct handling for unrelated DB integrity failures.

---

## 6. Playback Events Policy & Trust Boundary

### 6.1 Trust Boundary & Security Rules
1. **`played_ms`, `started_at`, and `source` are untrusted client telemetry.** The server validates structural sanity and never treats `play_events` as authoritative proof of listening, billing, royalties, or compliance. Server-generated `play_events.created_at` is the sole authoritative recording timestamp for recency and retention.
2. **`user_id` is derived strictly from `get_current_user`** (authenticated opaque cookie session), never from client payload.
3. **Anonymous playback preserved:** Anonymous visitors continue calling `POST /tracks/{track_id}/playback-url` (CSRF-exempt per ADR-003/ADR-010) and streaming audio uninterrupted. The frontend **only** calls `POST /playback/events` when `useAuthQuery()` has a resolved authenticated user (`user !== null`). Any unauthenticated call to `POST /playback/events` returns `401` (or `403` if missing CSRF).
4. **Published tracks only:** Draft, archived, or missing `track_id` values return `404 track_not_found`.
5. **Duration sanity bounds:** `0 <= played_ms <= track.duration_ms * 2` (since every published track satisfies `ck_tracks_published_complete` with `duration_ms > 0`). Values `< 0` or `> track.duration_ms * 2` fail with `422 validation_error`.
6. **Per-User Rate Limiting (`30 / 60s`):** Because `POST /playback/events` runs after `get_current_user`, the 7th sliding-window limiter (`playback_events`) is **strictly keyed by authenticated user ID** (`f"playback_events:user:{current_user.id}"`, no unreachable IP fallback) with default `PLAYBACK_EVENTS_RATE_LIMIT = 30` requests per `60s`.
   - It participates in the bounded `RATE_LIMIT_MAX_TOTAL_BUCKETS = 20_000` aggregate ceiling across all 7 limiters (`login_ip`, `login_acct`, `register_ip`, `logout_ip`, `csrf_ip`, `playback_ip`, `playback_events`) without changing any existing M4 production limiter thresholds or windows.
   - **Exceeded (`429 Too Many Requests`):** Returns `build_rate_limit_response(decision.retry_after_seconds)` (`code: "rate_limit_exceeded"`, `Retry-After` header >= 1).
   - **Capacity Exhausted (`503 Service Unavailable`):** When unseen-key capacity is full after stale pruning (preserving all active buckets), fails closed with `503` (`code: "playback_service_busy"`, `Retry-After` header >= 1) via a parameterized busy response helper (leaving existing M4 `auth_service_busy` intact).

### 6.2 Meaningful-Play Threshold Policy
- **Threshold formula (shared by frontend trigger and backend enforcement):**
  $$\text{threshold\_ms} = \begin{cases} d & \text{if } d < 1000 \\ \min\left(30\,000,\; \max\left(1\,000,\; \lfloor d / 2 \rfloor\right)\right) & \text{if } d \ge 1000 \end{cases}$$
  where $d = \text{track.duration\_ms}$.
  - Examples: 4-minute track (`240,000 ms`) -> `30,000 ms` (30s); 40s track (`40,000 ms`) -> `20,000 ms` (50%); 1.5s track (`1,500 ms`) -> `1,000 ms`; 0.8s track (`800 ms`) -> `800 ms`.
- If `0 <= played_ms < threshold_ms`, the backend returns `200 OK` (`recorded: false, reason: "below_threshold", event: null`) without inserting a row.

### 6.3 Complete Idempotency & Retry Contract
- Before dispatching `POST /playback/events`, the frontend freezes an **immutable canonical payload snapshot** `{ track_id, idempotency_key, played_ms, started_at, source }` (with `started_at` normalized to UTC). All bounded network/`5xx` retries reuse this exact frozen payload and `idempotency_key` (never recomputing `played_ms` or `started_at` across retries).
- The backend executes `INSERT INTO play_events (...) VALUES (...) ON CONFLICT (user_id, idempotency_key) DO NOTHING RETURNING *`:
  - **First valid request:** Inserts 1 row and returns `201 Created` (`recorded: true, reason: "recorded"`).
  - **Conflict (`ON CONFLICT DO NOTHING` returns no row):** `SELECT` existing row `WHERE user_id = current_user.id AND idempotency_key = payload.idempotency_key` and compare **all canonical immutable fields**:
    1. `existing.track_id == payload.track_id`
    2. `existing.played_ms == payload.played_ms`
    3. `existing.started_at.astimezone(UTC) == payload.started_at.astimezone(UTC)`
    4. `existing.source == payload.source`
  - **Identical canonical payload:** Returns `200 OK` (`recorded: true, reason: "deduplicated"`) with the existing event—concurrency-safe under parallel retries.
  - **Any field mismatch** (`track_id`, `played_ms`, `started_at`, or `source` differs, including same-track mutations): Returns **`409 Conflict`** (`code: "idempotency_key_conflict"`, `"Idempotency key already used with a different play event payload"`).
  - Uniqueness is scoped to `(user_id, idempotency_key)`, keeping User A and User B completely isolated.

### 6.4 Measuring Elapsed Listening Time, Concurrent Request Cancellation & Retry Policy in `useAudioController.ts`
Inspecting `frontend/src/features/player/useAudioController.ts` and `frontend/src/shared/api/client.ts` confirms `apiPost(path, body, { signal })` already forwards `AbortSignal` to `fetch` and `ApiClientError.retryAfterSeconds` already parses `Retry-After` on `429`/`503` responses (note: M5.5 Slice A must still audit `client.ts` for stale-`401` session invalidation races and apply the minimal necessary `client.ts` guard if needed—see §7.2). Because `audio.currentTime` jumps on seeks and resets on `repeatMode === "one"`, `useAudioController` uses an imperative `playSessionRef` bound to `userId: string | null` (from `useAuthQuery()`):

- **Playback Source Semantics:**
  - Preserve the originating playback context through queue advancement (e.g., tracks originating from a playlist continue reporting `"playlist"` when Next/Previous advances the queue).
  - Use `"queue"` for independently constructed queues without a more meaningful originating context.
  - Use `"player"` as the fallback when no originating context is supplied.

- **Session & Controller Tracking:**
  - `playSessionRef`: `{ userId, sessionKey, trackId, startedAtIso, accumulatedPlayMs, activeSegmentStartPerfMs, reported }`
  - `activeAuthUserIdRef`: synchronous ref mirroring `authUser?.id ?? null`.
  - `telemetryControllersRef`: `Map<string, Set<AbortController>>` mapping each authenticated `userId` to all outstanding play-event `AbortController` instances (supporting multiple concurrent sequential play sessions whose requests/retries overlap).
- **Per-Request Lifecycle & Same-User Track Switching:**
  1. When a play session becomes eligible (`userId !== null && accumulatedPlayMs >= thresholdMs`), freeze an immutable payload snapshot `{ track_id, idempotency_key, played_ms, started_at, source }` bound to `snapshotUserId = userId`.
  2. Before initial dispatch AND before every retry attempt, verify `activeAuthUserIdRef.current === snapshotUserId && !controller.signal.aborted`.
  3. Create a dedicated `AbortController` per request/retry lifecycle, register it in `telemetryControllersRef.current.get(snapshotUserId)` (creating the `Set` if needed), and pass `controller.signal` to `recordPlayEvent(frozenPayload, controller.signal)`.
  4. In `finally`, remove that `controller` from the `Set` (and delete the `Map` entry if the `Set` becomes empty).
  5. When switching from Track A to Track B under the **same** `userId`, Track A's pending/retrying `AbortController` is **preserved** so Track A completes independently while Track B starts a fresh `playSessionRef` (and registers its own `AbortController` once eligible).
- **Identity Change / Logout Safety:**
  - Whenever `authUser?.id ?? null` changes (logout, `401` expiry, or User A → User B transition while a track stays loaded):
    1. Immediately iterate over `telemetryControllersRef.current.get(prevUserId)` (if `prevUserId !== null`), call `.abort()` on **every** outstanding `AbortController` for `prevUserId`, and remove `prevUserId` from the `Map` (also canceling any abort-aware retry backoff sleeps).
    2. Discard `playSessionRef` (`accumulatedPlayMs = 0`, `activeSegmentStartPerfMs = null`, `reported = false`) and re-bind to `nextUserId`.
    3. Never submit User A's event under User B's identity and never transfer accumulated listening time across accounts (or from anonymous playback). If `audio` is actively playing for a newly authenticated `userId`, start a fresh segment timer from `0 ms` with a new `sessionKey`.
- **Telemetry Retry Policy:**
  - Reuses the **exact same frozen immutable payload snapshot and `idempotency_key`** across attempts (bounded to at most 2 retries after the initial attempt; 3 attempts total).
  - **Retryable failures:** Transient network errors and eligible `5xx` responses (`500`, `502`, `503`, `504`). When a retryable response carries a valid `Retry-After` value (`err.retryAfterSeconds`), respect delays from `0` through `10` seconds (aborting immediately if `controller.signal` fires); if `err.retryAfterSeconds > 10`, stop retrying that request immediately rather than clamping to `10` seconds or holding timers open. When no valid `Retry-After` value is present, use bounded exponential backoff (`1s`, `2s`).
  - **Non-retryable failures:** Never automatically retry permanent/client errors (`400`, `401`, `403`, `404`, `409`, `422`, or `429`). *(Note: `client.ts`'s existing single `403 csrf_invalid` refresh retry still runs inside `apiPost` transparently.)*
  - Always swallow telemetry errors silently so `<audio>` playback is never interrupted.
- **Excluded intervals & Triggers:**
  - `pause`, `waiting`, `seeking`, and `error` flush `performance.now() - activeSegmentStartPerfMs` into `accumulatedPlayMs` and clear `activeSegmentStartPerfMs = null` (`seek` jumps add `0 ms`; `playing` resumes the same `sessionKey` for the same `userId`).
  - `handleEnded` under `repeatMode === "one"` flushes/dispatches the completing play session first, then allocates a fresh `sessionKey` (`crypto.randomUUID()`) from `0 ms` for the next loop.
  - Checked on throttled `handleTimeUpdate` (`250ms`), `handleEnded`, track switch, and unmount—firing at most once per logical play session. On unmount, abort any active retry timers/controllers cleanly.

### 6.5 Recently Played Ordering, Collapsing & Retention
- **`GET /api/v1/me/recently-played`:** Collapses repeated plays of the same track to its **latest occurrence** using server-authoritative `created_at`:
  `ROW_NUMBER() OVER (PARTITION BY pe.track_id ORDER BY pe.created_at DESC, pe.id DESC) = 1`, joined with `tracks` (`WHERE tracks.status = 'published'`), ordered by `created_at DESC, id DESC`, paginated (`page`, `page_size <= 50`). Returns `played_at = play_events.created_at`. Untrusted `started_at` is never used for ordering. Meanwhile `play_events` preserves full raw rows for future Phase 2 recommendation signals.
- **Retention & DB growth (Risk R-10):** Addressed via (1) `POST /playback/events` per-user rate limit (`30/60s`), (2) single-event-per-play threshold gating, (3) `ix_play_events_created_at` index, and (4) a documented 90-day retention policy with an operator cleanup script (`scripts/cleanup_play_events.py`, planned for M5.4 under `backend/scripts/` alongside `create_admin.py` and `reindex_search.py`; note earlier M4 plans proposed `scripts/cleanup_sessions.py`, which has not been implemented) deleting rows older than `PLAY_EVENTS_RETENTION_DAYS=90` in bounded batches.

---

## 7. Frontend Integration Architecture

### 7.1 Routing & Shell (`routes.tsx`, `AppShell.tsx`)
| Route | Protection | Component | Notes |
|---|---|---|---|
| `/library` | `<ProtectedRoute>` | `LibraryPage` | Replaces M4 placeholder; shows user's playlists + create playlist form + quick links to `/liked` and `/recently-played` |
| `/liked` | `<ProtectedRoute>` | `LikedTracksPage` | Paginated liked tracks with Play & Unlike actions |
| `/recently-played` | `<ProtectedRoute>` | `RecentlyPlayedPage` | Paginated collapsed listening history with timestamps & Play/Like actions |
| `/playlist/:playlistId` | Public (`AppShell`) | `PlaylistDetailPage` | Anonymous visitors can view `public` playlists; owners see edit/visibility/remove/reorder controls; non-owners or missing/private playlists show clean not-found/forbidden state |

- **`AppShell.tsx`:** Desktop sidebar adds `Liked Tracks` (`/liked`) and `Recently Played` (`/recently-played`) under `Library` (`/library`). Mobile header retains compact navigation (`Home`, `Search`, `Library` + auth controls) so mobile viewports remain uncluttered while exposing all library sub-pages from `/library`. `<PlayerBar />` remains mounted in `<footer>` outside `<Outlet />`.
- **Persistence expectation:** Database-backed user state (session, likes, playlists, track order, recently played) rehydrates cleanly on full page reload via TanStack Query. Active DOM `<audio>` playback persists across **SPA route navigation** and stops on full browser reload per browser lifecycle (ADR-004).

### 7.2 TanStack Query Keys & Invalidation (`shared/api/library.ts`, `shared/api/playback.ts`)
```ts
export const libraryQueryKeys = {
  all: ["library"] as const,
  likedIds: ["library", "likedIds"] as const,
  likedTracks: (page: number, pageSize: number) =>
    ["library", "likedTracks", { page, pageSize }] as const,
  myPlaylists: (page: number, pageSize: number) =>
    ["library", "playlists", "mine", { page, pageSize }] as const,
  playlistDetail: (playlistId: string) =>
    ["library", "playlists", "detail", playlistId] as const,
  recentlyPlayed: (page: number, pageSize: number) =>
    ["library", "recentlyPlayed", { page, pageSize }] as const,
} as const;
```

- **Optimistic vs. Invalidation-Based Choice:** Use **invalidation-based updates** (paired with `setQueryData` from authoritative server responses where returned, e.g., `PATCH /playlists/{id}` and `PUT /playlists/{id}/tracks/order`, and disabling mutation buttons while `isPending`).
  - *Why:* Eliminates complex optimistic rollback logic on `401` expiry, `403`, `404` archived tracks, and `409` concurrent playlist edits, keeping TanStack Query as the single authoritative mirror of PostgreSQL (ADR-004).
- **Invalidation rules:**
  - `PUT`/`DELETE /me/liked-tracks/{id}` -> invalidate `["library", "likedIds"]` and `["library", "likedTracks"]`.
  - `POST /playlists` -> invalidate `["library", "playlists", "mine"]`.
  - `PATCH /playlists/{id}` -> `setQueryData(playlistDetail(id), updated)` + invalidate `["library", "playlists", "mine"]`.
  - `DELETE /playlists/{id}` -> remove `playlistDetail(id)` + invalidate `["library", "playlists", "mine"]`.
  - `POST` / `DELETE` playlist track & `PUT /playlists/{id}/tracks/order` -> `setQueryData` (on `PUT /order`) / invalidate `playlistDetail(id)` and `["library", "playlists", "mine"]` (updates `track_count` and `updated_at`).
  - `POST /playback/events` (`recorded: true`) -> invalidate `["library", "recentlyPlayed"]`.
  - **Auth boundary, Cache Privacy & Stale-`401` Protection (`clearAuthState`, `completeAuthSessionTransition`, `shared/api/client.ts`):**
    1. **Query `AbortSignal` forwarding:** Every private library query (`likedIds`, `likedTracks`, `playlists.mine`, `recentlyPlayed`, and viewer-scoped `playlists.detail`) must consume and forward TanStack Query's `AbortSignal` (`queryFn: ({ signal }) => ...`) to the underlying HTTP request.
    2. **Logout or `401` expiry (`clearAuthState`):** Clear CSRF token, **cancel in-flight `["library"]` queries first** (`queryClient.cancelQueries({ queryKey: ["library"] })`), set `["auth", "me"]` to `null`, remove `["users", "me"]`, **remove all private user-specific library queries** (`likedIds`, `likedTracks`, `playlists.mine`, `recentlyPlayed`, plus any `playlists.detail` entry whose `visibility !== "public"`), and **reset** remaining cached `playlists.detail` queries (`queryClient.resetQueries({ queryKey: ["library", "playlists", "detail"] })`) so inactive public entries are cleared and active mounted public playlist views immediately refetch without ever flashing stale `is_owner: true` controls.
    3. **Login/register (`completeAuthSessionTransition`):** Apply the same cancellation + private library cache purge + `playlists.detail` reset whenever transitioning into a new authenticated identity (or if a prior user's cache existed) so User B can never read User A's cached private playlists, likes, or history, and public playlist ownership controls refresh immediately for User B.
    4. **Late-response & session-generation guard:** Verify that a late response cannot repopulate private cache after logout or account switching. If query cancellation alone is insufficient (e.g., a response resolves just before abort settles), guard cache writes with a session-generation counter or equivalent check.
    5. **Stale-`401` session protection (mandatory M5.5 Slice A investigation):** Inspect `client.ts` and `registerAuthUnauthenticatedHandler` to determine whether a request initiated by User A can return `401` after User B has authenticated and erroneously clear User B's CSRF token or session cache. Do not assume `AbortController` alone eliminates this race. If `client.ts` cannot guarantee stale `401` responses from a prior session never invalidate a newer authenticated session, include the smallest necessary `client.ts` guard and tests in Slice A.
    6. **No browser token storage:** Never store authentication or CSRF tokens in `localStorage` or `sessionStorage`.
- **TrackRow, Add-to-Playlist Pagination & Destructive Confirmation UX:**
  - **`TrackRow` auth & liked state:** Reuse the shared `useAuthQuery()` query and one shared TanStack Query `libraryQueryKeys.likedIds` query enabled only when authenticated (`user !== null`). Never issue one liked-ID request per `TrackRow`, and ensure anonymous catalog browsing issues zero `/me/*` requests.
  - **Add-to-Playlist pagination:** Initially fetch up to `50` playlists (`page_size=50`) lazily when opened and support fetching additional pages whenever more playlists exist (`total > loaded`), never silently omitting playlists beyond page 1.
  - **Playlist deletion confirmation:** Use an accessible inline two-step confirmation or accessible dialog; do not depend on `window.confirm`.
- **Accessible Reordering UI:** Provide keyboard-accessible **Move Up** and **Move Down** controls on each row in `PlaylistDetailPage` (disabled at boundaries and while `reorderMutation.isPending`) calling `PUT /playlists/{id}/tracks/order` directly (operating on array indices rather than assuming sparse DB `position === index`). This avoids HTML5 drag-and-drop accessibility gaps and guarantees deterministic Playwright testing.

---

## 8. Operational & Security Considerations

- **CSRF & Origin Preservation:** Every unsafe M5 route (`PUT`/`DELETE /me/liked-tracks/*`, `POST`/`PATCH`/`DELETE /playlists*`, `POST /playback/events`) mounts `require_origin_and_referer` + `require_csrf` and integrates seamlessly with `client.ts`'s single-retry `403 csrf_invalid` recovery and `401` session-expiry redirect.
- **Logging Redaction:** `SensitiveDataFilter` continues scrubbing cookies/CSRF tokens/auth headers; M5 routes log only UUIDs (`user_id`, `playlist_id`, `track_id`) and outcomes, never raw cookies or user emails.
- **Single-Worker MVP Constraint (ADR-005):** The new per-user `playback_events` rate limiter shares `RATE_LIMIT_MAX_TOTAL_BUCKETS=20000` in process memory (`--workers 1`), leaving all M4 production rate-limit settings unchanged.
- **Resolved Decisions & Tunable Defaults:**
  - *Resolved (M5.1 / M5.2 / M5 Planning):* Migration numbering (`0004` M5 / `0005` M6); omit `playlists.cover_key` in M5; omit `play_events.ended_at` in M5; server `play_events.created_at` as authoritative recency timestamp; complete canonical payload `409` idempotency contract; `Map<userId, Set<AbortController>>` telemetry cancellation + bounded `5xx`/network retry policy (`Retry-After` on `503`, no retry on permanent `4xx`); `Cache-Control: private, no-store` + `Pragma: no-cache` on **every** `GET /playlists/{id}` response (both `200` and `404` via `AppError.headers`) and on `200 OK` responses of `GET /me/*` endpoints (Option A); strict `clearAuthState`/`completeAuthSessionTransition` cache privacy; `users` `FOR UPDATE` quota check; strictly per-user `30/60s` event rate limit across the 7-limiter M5 target; concrete `409 playlist_position_space_exhausted` overflow guard; `404` non-disclosing response for private playlists vs `403` for non-owner public writes; collapsed latest-occurrence `/me/recently-played`; invalidation-based cache updates + accessible Move Up/Down reorder buttons; `GET /me/liked-tracks/ids` helper for `TrackRow` heart state.
  - *Resolved & Published (M5.3 @ `58afb53afd6c1c05433259258d42d523f1dd2728`; M5.4 @ `775e495585dff971070640c3544356bf2f525210`):*
    - **`M5.3-01` (`AsyncSession` transaction pattern):** Reuse the autobegun request session via explicit `commit()`/`rollback()` (`LibraryService` pattern) and explicit `rollback()` before raising business `AppError`s after row locks; forbid nested `self._db.begin()` and second sessions.
    - **`M5.3-02` (Authz before track lookup):** `POST /playlists/{id}/tracks` locks `playlists` and enforces `_authorize_write` (`404`/`403`) before `get_published_track`.
    - **`M5.3-03` (Explicit endpoint contracts):** `POST /playlists` -> `201 PlaylistDetail`; `GET /me/playlists` -> `200 PaginatedResponse[PlaylistSummary]`; `GET /playlists/{id}`, `PATCH /playlists/{id}`, `PUT /playlists/{id}/tracks/order` -> `200 PlaylistDetail`; `POST /playlists/{id}/tracks` -> `201 PlaylistTrackItem`; `DELETE` endpoints -> `204 No Content`.
    - **`M5.3-04` (`PATCH` validation):** `PlaylistUpdateRequest` declares `name` and `visibility` non-nullable so explicit `{"name": null}` and `{"visibility": null}` are rejected directly by Pydantic field validation (`422`); `@field_validator("description", mode="before")` normalizes `None`, `""`, and whitespace-only strings to `None` and strips outer whitespace before field-level `max_length=1000`; and `@model_validator(mode="after")` inspects `model_fields_set` to reject empty `{}` payloads (`422`) while leaving omitted fields unchanged.
    - *P2 & Safe-Bound Clarifications:* `GET /me/playlists` aggregates `published` `track_count` (`ORDER BY updated_at DESC, id ASC`, no N+1); `MAX_PLAYLIST_TRACKS = 500` caps physical `playlist_tracks` rows with `>= 1` `Settings` validation and no extra config upper bound (authoritative `MAX_SAFE_PLAYLIST_POSITION = 1_073_741_823` checks guard append/reorder); `PlaylistDetail.tracks` preserves actual DB `position` ordered ascending; Python `MAX(position) + 1` avoids SQL `INT4` overflow; `23505` (`pk_playlist_tracks`) vs `23503` (FK) differentiation; explicit parent `updated_at` bump on actual mutations (not no-op deletes) + authoritative post-write refresh; `PUT /tracks/order` declared before `DELETE /tracks/{track_id}`; Phase 2 reorder `rowcount < len(target_positions)` rolls back and returns `409 playlist_tracks_changed` (distinguished from unrelated integrity errors).
  - *Open Parameter Tuning (recommended defaults provided):* `PLAY_EVENTS_RETENTION_DAYS=90`, `MAX_PLAYLISTS_PER_USER=100`, `MAX_PLAYLIST_TRACKS=500`, `PLAYBACK_EVENTS_RATE_LIMIT=30/60s`—configurable in `Settings` without schema changes.
