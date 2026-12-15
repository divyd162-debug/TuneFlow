# TuneFlow — Milestone M5 Implementation Plan: Library, Playlists & Listening History

**Milestone:** M5 — Library, Playlists & Listening History  
**Baseline:** `main` @ `39dd72cfe5c07ec60dacc1aa1aad89034559c8fc`  
**Status:** Planned (Awaiting Review & Approval; Zero Application Code Written)  
**Architecture Spec:** [m5-architecture.md](m5-architecture.md)  
**References:**
- [Implementation Roadmap](implementation-roadmap.md)
- [Risk Register](risk-register.md)
- [Architecture Decisions (ADRs)](architecture-decisions.md)
- [M4 Architecture](m4-architecture.md)
- [Technical Blueprint](TuneFlow_Technical_Blueprint.md)

---

## 1. Repository Inspection Baseline (`39dd72cfe5c07ec60dacc1aa1aad89034559c8fc`)

Verified directly against `/Users/divyadesai/Desktop/TuneFlow` prior to planning:

1. **Git & Remote State:**
   - Branch: `main`, tracking `origin/main` (`https://github.com/divyd162-debug/TuneFlow.git`), clean working tree (`nothing to commit`), up to date with `origin/main`.
   - `HEAD`: `39dd72cfe5c07ec60dacc1aa1aad89034559c8fc` (`docs(release): reconcile M4 security configuration and closure status`).
2. **Alembic & Models (`backend/alembic/`, `backend/app/models/`):**
   - Current linear Alembic chain: `0001_initial_catalog.py` -> `0002_search_vectors.py` -> `0003_auth_constraints.py` (`0003 (head)`).
   - `backend/alembic/env.py` imports `app.models` and compares against `Base.metadata` (`NAMING_CONVENTION` in `backend/app/core/database.py`).
   - `backend/app/models/__init__.py` exports `Album`, `AlbumArtist`, `Artist`, `Genre`, `Session`, `Track`, `TrackArtist`, `TrackGenre`, `User`. No M5 models exist yet.
   - `backend/tests/integration/test_migrations.py` verifies `upgrade("head") -> downgrade("base") -> upgrade("head")` from an empty `tuneflow_test` database and asserts `EXPECTED_TABLES`.
3. **Backend Modules (`backend/app/modules/`, `backend/app/core/`):**
   - `auth`: `dependencies.py` already provides `get_optional_auth_context`, `get_current_user`, `require_admin`, `require_origin_and_referer`, and `require_csrf`.
   - `catalog`: `CatalogRepository` provides `get_published_track`, `list_published_tracks`, and eager-loading patterns (`selectinload` for `album`, `artist_credits`, `track_genres`); `catalog/service.py` exports `map_track_summary`; `catalog/schemas.py` exports `PaginatedResponse[T]` and `TrackSummary`.
   - `playback`: `router.py` exposes `POST /tracks/{track_id}/playback-url` (CSRF-exempt, `validate_origin_and_referer`, `_validate_json_request_body`, `SlidingWindowRateLimiter`). `core/rate_limit.py` `compute_limiter_bucket_budgets()` partitions `RATE_LIMIT_MAX_TOTAL_BUCKETS = 20_000` across 6 limiters (`login_ip`, `login_acct`, `register_ip`, `logout_ip`, `csrf_ip`, `playback_ip`).
   - `api/v1/router.py` mounts `health`, `auth`, `users`, `catalog`, `media`, `playback`, `search`.
4. **Frontend (`frontend/src/`):**
   - `app/routes.tsx`: `/library` is currently a public `<PlaceholderRoute title="Your Library" />`; `/account` is wrapped in `<ProtectedRoute>`. No `/liked`, `/recently-played`, or `/playlist/:playlistId` routes exist.
   - `app/AppShell.tsx`: Desktop sidebar has Home (`/`), Search (`/search`), Library (`/library`); mobile header has Home, Search, and Auth controls; `<PlayerBar />` mounts in `<footer>` outside `<Outlet />`.
   - `shared/api/client.ts`: Exposes `apiGet`, `apiPost`, `apiPut`, `apiPatch`, `apiDelete`, in-memory CSRF token + single `403 csrf_invalid` retry, and `401` `onUnauthenticatedHandler`.
   - `shared/api/auth.ts`: `clearAuthState(queryClient)` resets `["auth", "me"]` and `["users", "me"]` (must be extended in M5 to clear `["library"]` caches).
   - `features/player/useAudioController.ts` & `stores/playerStore.ts`: Track selection, proactive URL refresh, `safePlay`, throttled `timeupdate` (`250ms`), `seeking`/`seeked`, `waiting`, `playing`, `pause`, `ended` (with `repeatMode === "one"` loop), and `error` recovery. Currently contains zero play-event reporting.
5. **CI & Tests (`.github/workflows/ci.yml`, `frontend/playwright.config.ts`):**
   - 4 CI jobs: `backend` (`ruff check`, `ruff format --check`, `mypy app`, `pytest`), `frontend` (`tsc --noEmit`, `eslint .`, `vitest run`, `vite build`), `e2e` (`127.0.0.1` `player.spec.ts` + `search.spec.ts`), and `e2e-subdomain` (`app.tuneflow.test:5173` <-> `api.tuneflow.test:8000` running full `npx playwright test`).
   - `frontend/e2e/helpers/db_fixture.py` supports isolated PostgreSQL fixture seeding/revocation for Playwright.

---

## 2. Migration Numbering Reconciliation & Unresolved Decisions

### 2.1 Migration Conflict Resolution
- `docs/implementation-roadmap.md` previously listed both M5 (`0004_library_playlists_history.py`) and M6 (`0004_uploads.py`) as revision `0004`.
- **Resolution:** M5 owns **`0004_library_playlists_history.py`** (`revision = "0004"`, `down_revision = "0003"`), and M6 is renumbered to **`0005_uploads.py`** (`revision = "0005"`, `down_revision = "0004"`). Linear sequence: `0001 -> 0002 -> 0003 -> 0004 -> 0005`. Neither migration file is created during planning.

### 2.2 Explicit Design Choices & Open Parameter Defaults
| Item | Status | Recommended Choice | Notes |
|---|---|---|---|
| **`playlists.cover_key`** | Resolved | **Omit in `0004`** | Blueprint/review drafts listed `cover_key`, but M5/M6 have no playlist cover upload. Can be added later if custom playlist art is built. |
| **`play_events.ended_at`** | Resolved | **Omit in `0004`** | Frontend submits a single event at meaningful-play threshold (playback may continue afterwards) without an update protocol. |
| **Recently played timestamp** | Resolved | **Use server `play_events.created_at`** | Authoritative `played_at` and `ORDER BY created_at DESC, id DESC`; untrusted `started_at` is diagnostic metadata only. |
| **Idempotency conflict semantics** | Resolved | **Full canonical field comparison (`409`)** | Same `(user_id, idempotency_key)` requires matching `track_id`, `played_ms`, UTC `started_at`, and `source` (`200` deduplicated), else `409`. |
| **`playlist_tracks.added_by`** | Resolved | **Keep nullable `UUID` (`ON DELETE SET NULL`)** | Aligns with `architecture-review.md` §6.1; populated with `current_user.id` in M5 without needing a future breaking migration. |
| **Private playlist non-owner response** | Resolved | **`404 playlist_not_found`** | Non-disclosing (identical to missing UUID). Public playlist non-owner writes return `403 playlist_forbidden`. |
| **Playlist overflow policy** | Resolved | **`409 playlist_position_space_exhausted`** | Pre-check `max_pos > (INT4_MAX - 1) // 2` (`1_073_741_823`) before reorder and `next_pos > 1_073_741_823` before append. |
| **`GET /me/liked-tracks/ids`** | Resolved | **Include lightweight ID endpoint** | Enables `TrackRow` heart buttons across Home, Search, Album, Artist, Playlist, and Recently Played without fetching full paginated pages. |
| **`GET /me/recently-played` duplicates** | Resolved | **Collapse to latest play per `track_id`** | Raw rows stay in `play_events` for analytics; UI shows distinct tracks ordered by server `created_at DESC, id DESC`. |
| **Like & playlist cache strategy** | Resolved | **Invalidation-based + `setQueryData` from responses** | Simpler and race-free on `401`/`403`/`404`/`409` vs optimistic rollback; buttons disabled while `isPending`. |
| **Playlist reorder UX** | Resolved | **Move Up / Move Down buttons per track** | Keyboard-accessible, ARIA-friendly, and deterministic in Playwright vs HTML5 drag-and-drop. |
| **Operational limits (`Settings`)** | Tunable defaults | `MAX_PLAYLISTS_PER_USER=100`, `MAX_PLAYLIST_TRACKS=500`, `PLAYBACK_EVENTS_RATE_LIMIT=30` (`/60s` per user), `PLAY_EVENTS_RETENTION_DAYS=90` | Exposed in `core/config.py` so tuning requires zero schema changes; existing M4 rate-limit settings remain unchanged. |

---

## 3. Sequential Implementation Stages (`M5.1` – `M5.6`)

Execute strictly one stage at a time. Each stage ends with passing checks, clean diff inspection, and a dedicated Git commit. No stage may introduce M6 upload or admin catalog features.

---

### Stage M5.1 — Database Architecture, Models & Migration (`0004`)
- **Objective:** Define SQLAlchemy 2.0 ORM models (`Playlist`, `PlaylistTrack`, `LikedTrack`, `PlayEvent`), create reversible Alembic migration `0004_library_playlists_history.py`, and verify all constraints, foreign keys, indexes, and `alembic check` against PostgreSQL 16.
- **Dependencies:** M4 baseline (`0003` head).
- **Files / Modules Affected:**
  - Create `backend/app/models/playlist.py` (`Playlist`, `PlaylistTrack`)
  - Create `backend/app/models/library.py` (`LikedTrack`)
  - Create `backend/app/models/playback.py` (`PlayEvent`)
  - Update `backend/app/models/__init__.py` (export `LikedTrack`, `PlayEvent`, `Playlist`, `PlaylistTrack`)
  - Update `backend/app/models/user.py` & `backend/app/models/catalog.py` (only if `TYPE_CHECKING` / optional relationships are added; keep `lazy="raise"` and zero schema changes to `users`/`tracks`)
  - Create `backend/alembic/versions/0004_library_playlists_history.py` (`revision = "0004"`, `down_revision = "0003"`, zero `app.*` imports)
  - Update `backend/tests/integration/test_migrations.py` (`EXPECTED_TABLES` includes `playlists`, `playlist_tracks`, `liked_tracks`, `play_events`)
  - Create `backend/tests/integration/test_m5_schema_constraints.py`
- **Implementation Order:**
  1. Author `models/playlist.py`, `models/library.py`, `models/playback.py` matching exact column types, `NAMING_CONVENTION`, `CHECK` constraints, `UNIQUE` constraints, `ON DELETE` rules, and indexes in `docs/m5-architecture.md` §3.3.
  2. Register all four models in `backend/app/models/__init__.py`.
  3. Write `0004_library_playlists_history.py` using pure `alembic.op` + `sqlalchemy` with full `upgrade()` and reverse-ordered `downgrade()`.
  4. Verify `alembic upgrade head`, `alembic check` (zero diff), `alembic downgrade base`, and `alembic upgrade head`.
  5. Add migration and DB constraint integration tests.
- **Tests Required:**
  - `test_migrations.py`: `base -> 0001 -> 0002 -> 0003 -> 0004 -> base -> 0004` on empty `tuneflow_test`, asserting all 4 tables, indexes, and constraints exist after upgrade and are removed after downgrade.
  - `test_m5_schema_constraints.py`:
    - `playlists`: rejects invalid `visibility` (`'unlisted'`) and blank/whitespace `name` (`""`, `"   "`) with `IntegrityError`; cascades on `users` delete.
    - `playlist_tracks`: rejects `position < 0` (`CHECK`), duplicate `(playlist_id, track_id)` (`PK`), and duplicate `(playlist_id, position)` (`UNIQUE`); cascades on `playlists` and `tracks` delete; sets `added_by = NULL` on `users` delete.
    - `liked_tracks`: rejects duplicate `(user_id, track_id)` (`PK`); cascades on `users` and `tracks` delete.
    - `play_events`: rejects `played_ms < 0` (`CHECK`), empty `idempotency_key` (`CHECK`), and duplicate `(user_id, idempotency_key)` (`UNIQUE`), while allowing the same `idempotency_key` for two different users; verifies `created_at` server default and indexes `(user_id, created_at)`, `(user_id, track_id, created_at)`, `(created_at)` (and confirms `ended_at` is absent); cascades on `users` and `tracks` delete.
- **Acceptance Criteria:**
  - `ruff check`, `ruff format --check`, `mypy app`, `alembic upgrade head && alembic check`, and `pytest` pass cleanly.
- **Failure & Rollback Considerations:**
  - Additive-only DDL on new tables (`0004` does not alter `users`, `sessions`, or catalog tables). Rollback is `alembic downgrade 0003` + `git revert`.
- **Commit Boundary:** `feat(db): add M5 library, playlist, and play_events models and migration 0004`

---

### Stage M5.2 — Liked Tracks & Personal Library Backend (`modules/library`)
- **Objective:** Implement idempotent track liking/unliking and paginated liked-tracks retrieval scoped strictly to the authenticated session user and published tracks.
- **Dependencies:** M5.1 (`liked_tracks` table), M4 (`auth/dependencies.py`), M1 (`catalog/repository.py`, `catalog/service.py`).
- **Files / Modules Affected:**
  - Create `backend/app/modules/library/__init__.py`
  - Create `backend/app/modules/library/schemas.py` (`LikedTrackItem`, `LikedTrackIdsResponse`)
  - Create `backend/app/modules/library/repository.py` (`LibraryRepository`)
  - Create `backend/app/modules/library/service.py` (`LibraryService`)
  - Create `backend/app/modules/library/router.py` (`GET /me/liked-tracks`, `GET /me/liked-tracks/ids`, `PUT /me/liked-tracks/{track_id}`, `DELETE /me/liked-tracks/{track_id}`)
  - Update `backend/app/api/v1/router.py` (mount `library_router`)
  - Create `backend/tests/api/test_library_likes.py`
- **Implementation Order:**
  1. Define Pydantic schemas reusing `TrackSummary` and `PaginatedResponse[LikedTrackItem]`.
  2. Implement `LibraryRepository`:
     - `like_track`: PostgreSQL `pg_insert(LikedTrack).values(...).on_conflict_do_nothing(index_elements=["user_id", "track_id"])`.
     - `unlike_track`: `delete(LikedTrack).where(LikedTrack.user_id == user_id, LikedTrack.track_id == track_id)`.
     - `list_liked_tracks`: join `Track` (`Track.status == "published"`) with `selectinload` for `album`, `artist_credits`, `track_genres`, ordered by `LikedTrack.created_at.desc(), LikedTrack.track_id.asc()`, returning `(rows, total)`.
     - `list_liked_track_ids`: `SELECT liked_tracks.track_id FROM liked_tracks JOIN tracks ON ... WHERE user_id = :uid AND tracks.status = 'published'`.
  3. Implement `LibraryService`: validate track is published via `CatalogRepository.get_published_track(track_id)` on `PUT` (`404 track_not_found` otherwise); map rows with `map_track_summary`.
  4. Implement `router.py` with `get_current_user` (setting `Cache-Control: private, no-store`) on `GET`s and `require_origin_and_referer` + `require_csrf` + `get_current_user` on `PUT`/`DELETE`. Declare `/me/liked-tracks/ids` before `/me/liked-tracks/{track_id}`.
  5. Mount `library_router` in `api/v1/router.py` and write API/concurrency tests.
- **Tests Required (`test_library_likes.py`):**
  - Unauthenticated `GET`/`PUT`/`DELETE` -> `401`.
  - Missing/invalid CSRF or untrusted `Origin` on `PUT`/`DELETE` -> `403`.
  - `PUT` valid published track -> `204`; repeated `PUT` -> `204` (idempotent, 1 row in DB).
  - Concurrent `PUT` (`asyncio.gather` across two requests for same user/track) -> both `204`, zero `500`, 1 row in DB.
  - `PUT` draft, archived, or nonexistent track -> `404 track_not_found`.
  - `DELETE` liked track -> `204`; repeated `DELETE` -> `204`; `DELETE` on archived/unpublished liked track still succeeds (`204`).
  - `GET /me/liked-tracks` pagination (`page`, `page_size`), ordering (`created_at DESC`), and exclusion of draft/archived tracks; cross-user isolation (User A's likes invisible to User B); client-supplied `user_id` ignored/rejected.
  - `GET /me/liked-tracks/ids` returns only current user's published liked track UUIDs.
- **Acceptance Criteria:**
  - `ruff`, `mypy app`, and full `pytest` suite pass on PostgreSQL 16.
- **Failure & Rollback Considerations:**
  - Self-contained `modules/library/` + single router line in `api/v1/router.py`. Safe to revert cleanly.
- **Commit Boundary:** `feat(library): implement liked tracks backend endpoints and tests`

---

### Stage M5.3 — Playlist CRUD, Visibility, Membership & Safe Reordering (`modules/playlists`)
- **Objective:** Implement playlist CRUD, private/public UUID-URL visibility enforcement, track membership management, and transaction-safe positive-offset track reordering.
- **Dependencies:** M5.1 (`playlists`, `playlist_tracks`), M4 (`auth/dependencies.py`), M1 (`catalog/repository.py`, `catalog/service.py`).
- **Files / Modules Affected:**
  - Update `backend/app/core/config.py` (add `max_playlists_per_user: int = 100`, `max_playlist_tracks: int = 500` with positive validators)
  - Create `backend/app/modules/playlists/__init__.py`
  - Create `backend/app/modules/playlists/schemas.py`
  - Create `backend/app/modules/playlists/repository.py` (`PlaylistsRepository`)
  - Create `backend/app/modules/playlists/service.py` (`PlaylistsService`)
  - Create `backend/app/modules/playlists/router.py`
  - Update `backend/app/api/v1/router.py` (mount `playlists_router`)
  - Create `backend/tests/integration/test_playlist_reorder_concurrency.py`
  - Create `backend/tests/api/test_playlists.py`
- **Implementation Order:**
  1. Add `max_playlists_per_user` and `max_playlist_tracks` to `Settings`.
  2. Implement Pydantic schemas (`PlaylistCreateRequest`, `PlaylistUpdateRequest`, `PlaylistTrackAddRequest`, `PlaylistReorderRequest` with duplicate-UUID rejection, `PlaylistSummary`, `PlaylistTrackItem`, `PlaylistDetail`).
  3. Implement `PlaylistsRepository` & `PlaylistsService`:
     - Enforce ownership/visibility uniformly via helper `_authorize_read` (`404` if missing or private non-owner) and `_authorize_write` (`404` if missing or private non-owner; `403 playlist_forbidden` if public non-owner).
     - **Create playlist (`POST /playlists`):** Inside a single transaction, acquire `SELECT id FROM users WHERE id = :user_id FOR UPDATE`, count existing playlists for `owner_id`, reject with `409 playlist_limit_exceeded` if `>= max_playlists_per_user`, and insert the playlist in the same transaction.
     - **Consistent lock ordering:** `POST /playlists` locks `users` (`FOR UPDATE`); all playlist write paths (`PATCH`, `DELETE`, `POST /tracks`, `DELETE /tracks/{tid}`, `PUT /tracks/order`) lock only the target `playlists` row (`SELECT ... FROM playlists WHERE id = :id FOR UPDATE`) before touching `playlist_tracks` (never locking `users` after `playlists`).
     - **Add track (`POST /playlists/{id}/tracks`):** Verify `Track.status == "published"` (`404`), check `count < max_playlist_tracks` (`409`), compute `next_pos = COALESCE(MAX(position), -1) + 1`, verify `next_pos <= 1_073_741_823` (`(INT4_MAX - 1) // 2`; else raise `409 playlist_position_space_exhausted`), insert, and catch `IntegrityError` (`23505` duplicate `(playlist_id, track_id)`) -> `409 playlist_track_exists`.
     - **Reorder (`PUT /playlists/{id}/tracks/order`):** Exact-set validation against published tracks (`409 playlist_tracks_mismatch` on missing/extra), empty shortcut, concrete `INT4` overflow check (`max_pos > 1_073_741_823` -> `409 playlist_position_space_exhausted` before any position update), Phase 1 positive-offset `position + offset`, Phase 2 `CASE` update `0..N-1` (preserving any hidden archived rows at `K..N-1`), bump `playlists.updated_at`, commit.
  4. Implement `router.py`: `GET /playlists/{id}` uses `get_optional_auth_context` and sets `Cache-Control: private, no-store` + `Pragma: no-cache` on **every** response (both `200` and `404`). Do **not** rely solely on FastAPI's injected `Response` object, because `handle_app_error` (`core/errors.py`) discards `Response` headers when `AppError` is raised; wrap `service.get_playlist(...)` in `router.py` to attach `{"Cache-Control": "private, no-store", "Pragma": "no-cache"}` to `exc.headers` before re-raising `AppError`, while setting `response.headers` for `200 OK`. `GET /me/playlists` also sets `Cache-Control: private, no-store` and `Pragma: no-cache`; all other routes require `get_current_user` (and `require_origin_and_referer` + `require_csrf` on unsafe methods).
  5. Write API, authorization, response-header (`200` and `404`), constraint-preservation, overflow boundary, and concurrency tests.
- **Tests Required:**
  - `test_playlists.py`:
    - Create playlist (`201`), blank name rejected (`422`), `owner_id` derived from session, `max_playlists_per_user` enforced (`409`).
    - `GET /me/playlists` pagination, owner isolation, and `Cache-Control: private, no-store`.
    - Private playlist: owner `GET` -> `200` with `Cache-Control: private, no-store` and `Pragma: no-cache`; owner `PATCH`/`DELETE` succeed; anonymous `GET` -> `404` with `Cache-Control: private, no-store` and `Pragma: no-cache`; User B `GET` -> `404` with `Cache-Control: private, no-store` and `Pragma: no-cache`; User B `PATCH`/`DELETE`/`POST tracks`/`PUT order` -> `404` (non-disclosing).
    - Missing playlist UUID: `GET` -> `404` with `Cache-Control: private, no-store` and `Pragma: no-cache`.
    - Public playlist: anonymous (`is_owner: false`), owner (`is_owner: true`), and User B (`is_owner: false`) `GET` -> `200` all returning `Cache-Control: private, no-store` and `Pragma: no-cache`; User B `PATCH`/`DELETE`/`POST tracks`/`DELETE tracks`/`PUT order` -> `403 playlist_forbidden`; anonymous write -> `401` (with CSRF) / `403` (missing CSRF).
    - Add/remove tracks: duplicate track rejected (`409`), draft/archived track rejected (`404`), `max_playlist_tracks` enforced (`409`), idempotent remove (`204`, including archived track), adding after delete uses `MAX(position)+1` without collision.
    - Reorder: valid permutation (`0..N-1`), empty playlist `[]`, rejection on duplicate IDs (`422`), missing IDs (`409`), extra/unknown IDs (`409`), hidden archived track preserved at trailing position while visible tracks reorder cleanly.
    - Overflow boundary tests: reorder succeeds at `max_pos = 1_073_741_823` and rejects with `409 playlist_position_space_exhausted` at `max_pos = 1_073_741_824` (leaving positions unchanged); append rejects with `409 playlist_position_space_exhausted` when `max_pos >= 1_073_741_823`.
  - `test_playlist_reorder_concurrency.py`:
    - Instrument/hook between Phase 1 and Phase 2 (or inspect intermediate DB state / raise simulated failure) proving `CHECK (position >= 0)` and `UNIQUE (playlist_id, position)` hold throughout the transaction and rollback restores original positions atomically.
    - Concurrent reorder + reorder and reorder + add/remove via separate `AsyncSession`s (`asyncio.gather`) verifying `FOR UPDATE` serialization causes zero deadlocks, zero `500`s, and consistent final ordering (or clean `409` when set changed).
    - Concurrent playlist creation quota test: with separate `AsyncSession`s / DB connections starting at `99` playlists (`MAX_PLAYLISTS_PER_USER = 100`), concurrent `POST /playlists` requests (`asyncio.gather`) allow exactly 1 `201` and reject the rest with `409 playlist_limit_exceeded` (DB count never exceeds `100`).
- **Acceptance Criteria:**
  - `ruff`, `mypy app`, and full `pytest` suite pass on PostgreSQL 16.
- **Failure & Rollback Considerations:**
  - Reorder transaction rolls back atomically on any validation or DB error. Module is isolated under `modules/playlists/`.
- **Commit Boundary:** `feat(playlists): implement playlist CRUD, visibility, membership, and safe reordering`

---

### Stage M5.4 — Playback Events & Recently Played Backend (`modules/playback`)
- **Objective:** Extend `modules/playback` with `POST /playback/events` (bounded untrusted telemetry + `(user_id, idempotency_key)` deduplication) and `GET /me/recently-played` (collapsed latest occurrence per track), plus a bounded retention cleanup script, without altering `POST /tracks/{id}/playback-url`.
- **Dependencies:** M5.1 (`play_events`), M2 (`modules/playback`), M4 (`auth/dependencies.py`, `core/rate_limit.py`).
- **Files / Modules Affected:**
  - Update `backend/app/core/config.py` (add `playback_events_rate_limit: int = 30`, `playback_events_window_seconds: int = 60`, `play_events_retention_days: int = 90`; keep all existing M4 limiter settings unchanged)
  - Update `backend/app/core/rate_limit.py` (add `"playback_events"` weight to `compute_limiter_bucket_budgets()` preserving the `20_000` aggregate ceiling across 7 limiters, e.g. `login_ip: 0.18, login_acct: 0.28, register_ip: 0.14, logout_ip: 0.05, csrf_ip: 0.14, playback_ip: 0.13, playback_events: 0.08`, and parameterize `build_rate_limit_busy_response` with optional `code`/`message` so M5 `503` returns `playback_service_busy` without altering M4 `auth_service_busy`)
  - Update `backend/app/modules/playback/schemas.py` (`PlayEventCreateRequest` without `ended_at`, `PlayEventRead`, `PlayEventRecordResponse`, `RecentlyPlayedItem` with `played_at = created_at`)
  - Create `backend/app/modules/playback/repository.py` (`PlaybackRepository`)
  - Update `backend/app/modules/playback/service.py` (add `record_play_event`, `list_recently_played`, `compute_meaningful_play_threshold_ms`)
  - Update `backend/app/modules/playback/router.py` (add `POST /playback/events` with strictly per-user `f"playback_events:user:{current_user.id}"` rate limiting and `GET /me/recently-played`, keeping `POST /tracks/{track_id}/playback-url` unchanged)
  - Create `backend/scripts/cleanup_play_events.py` (CLI pruning rows older than `PLAY_EVENTS_RETENTION_DAYS` based on `created_at`)
  - Update `backend/tests/unit/test_rate_limit.py` (assert 7-limiter budget sum & capacity exhaustion) & create `backend/tests/api/test_playback_events.py`
- **Implementation Order:**
  1. Add `Settings` config values and rebalance 7-limiter `compute_limiter_bucket_budgets()`.
  2. Implement `PlaybackRepository`:
     - `insert_play_event_idempotent`: `pg_insert(PlayEvent).values(...).on_conflict_do_nothing(index_elements=["user_id", "idempotency_key"]).returning(...)`; if none returned, select existing `(user_id, idempotency_key)`.
     - `list_recently_played`: window query `ROW_NUMBER() OVER (PARTITION BY pe.track_id ORDER BY pe.created_at DESC, pe.id DESC)` joined with `Track` (`Track.status == "published"`), ordered by `created_at DESC, id DESC`, paginated with total distinct published track count (`played_at = pe.created_at`).
  3. Implement `PlaybackService` threshold, duration sanity bounds (`played_ms <= track.duration_ms * 2`), and complete canonical idempotency verification (`track_id`, `played_ms`, UTC `started_at`, and `source` must all match existing row for `200 deduplicated`, else `409 idempotency_key_conflict`), plus `CatalogRepository` track hydration (`selectinload`).
  4. Wire `POST /playback/events` (`require_origin_and_referer` -> `require_csrf` -> `get_current_user` -> `require_playback_events_user_rate_limit`) and `GET /me/recently-played` (`get_current_user`, setting `Cache-Control: private, no-store`).
  5. Implement `scripts/cleanup_play_events.py` and write comprehensive API/security tests.
- **Tests Required (`test_playback_events.py`):**
  - Valid threshold-crossing event -> `201` (`recorded: true`), persisted in DB under session `user_id` (client `user_id` or `ended_at` rejected by `extra="forbid"`).
  - Short track (< 60s) 50% threshold and long track 30s threshold verified.
  - Below-threshold `played_ms` -> `200` (`recorded: false, reason: "below_threshold"`), 0 rows in DB.
  - Negative `played_ms` -> `422`; excessive `played_ms > duration_ms * 2` -> `422`.
  - Draft/archived/missing track -> `404 track_not_found`.
  - Unauthenticated `POST /playback/events` and `GET /me/recently-played` -> `401` (or `403` missing CSRF); untrusted Origin / missing CSRF -> `403`.
  - **Complete idempotency contract:**
    - Identical canonical payload retry -> `200` (`recorded: true, reason: "deduplicated"`), 1 row in DB; concurrent duplicate retries (`asyncio.gather`) yield 1 row.
    - Same `(user_id, idempotency_key)` with different `track_id` -> `409 idempotency_key_conflict`.
    - Same `(user_id, idempotency_key)` on the **same track** with different `played_ms` -> `409 idempotency_key_conflict`.
    - Same `(user_id, idempotency_key)` on the **same track** with different `started_at` or different `source` -> `409 idempotency_key_conflict`.
  - Cross-user idempotency-key isolation: User A and User B send identical `idempotency_key` -> both succeed (`201`), 2 isolated rows.
  - Rate limit (`429` + `Retry-After` + controllable-clock recovery) strictly keyed per authenticated `user_id` (User A hitting `429` does not block User B), AND `503` capacity-exhaustion test (`playback_service_busy` + `Retry-After` when unseen-key `max_buckets` is saturated while active buckets remain preserved).
  - `GET /me/recently-played`: collapsed to latest play per track using server `created_at DESC, id DESC` (ignoring spoofed/older/newer client `started_at` for ordering and returning `played_at == created_at`), paginated (`page`, `page_size`), excludes draft/archived tracks, user-isolated.
  - Existing M2 `test_playback_url.py` continues passing 100% (anonymous + CSRF-exempt).
- **Acceptance Criteria:**
  - `ruff`, `mypy app`, and full `pytest` suite pass on PostgreSQL 16.
- **Failure & Rollback Considerations:**
  - `POST /tracks/{track_id}/playback-url` remains untouched. Any failure in `POST /playback/events` is isolated from audio streaming.
- **Commit Boundary:** `feat(playback): add play events endpoint, recently played history, and retention CLI`

---

### Stage M5.5 — Frontend Library, Likes, Playlists & History
- **Objective:** Build `/library`, `/liked`, `/recently-played`, and `/playlist/:playlistId` views, integrate like/add-to-playlist actions on `TrackRow`, wire `useAudioController` active-segment play-event reporting, update `AppShell`/`routes.tsx`, and update `clearAuthState`.
- **Dependencies:** M5.2, M5.3, M5.4 backend APIs; M4 frontend auth (`client.ts`, `auth.ts`, `ProtectedRoute.tsx`).
- **Files / Modules Affected:**
  - Create `frontend/src/shared/api/library.ts` (`libraryQueryKeys`, typed API functions & TanStack Query hooks for likes, playlists, and recently played)
  - Update `frontend/src/shared/api/playback.ts` (add `recordPlayEvent(payload, signal)` forwarding `AbortSignal` to `apiPost` in `client.ts`—requiring zero changes to `client.ts`—and `computePlayThresholdMs`, keeping `requestPlaybackUrl` with `skipCsrf: true` unchanged)
  - Update `frontend/src/shared/api/auth.ts` (`clearAuthState` and `completeAuthSessionTransition` purge user-specific `["library"]` queries—`likedIds`, `likedTracks`, `playlists.mine`, `recentlyPlayed`, non-public `playlists.detail`—and `resetQueries` on `["library", "playlists", "detail"]` so public playlist `is_owner` controls refresh cleanly on logout/`401`/identity change)
  - Update `frontend/src/features/player/useAudioController.ts` (add user-bound `playSessionRef` with `userId` and `performance.now()` stopwatch excluding paused/buffering/seeking intervals, `Map<userId, Set<AbortController>>` tracking per-request controllers and deleting in `finally`, aborting all controllers for `prevUserId` on logout/`401`/account switch while preserving independent pending requests across same-user track switches, frozen immutable payload snapshots, bounded `5xx`/network retries respecting `Retry-After` on `503` and never retrying `400`/`401`/`403`/`404`/`409`/`422`/`429`, `sessionKey` rotation on `repeatMode === "one"` loop, and flush on track switch/ended/unmount)
  - Create `frontend/src/features/library/LikeTrackButton.tsx` & `AddToPlaylistMenu.tsx` (or modal/popover)
  - Create `frontend/src/features/library/LibraryPage.tsx` (owned playlists list, create playlist form, quick links to `/liked` and `/recently-played`)
  - Create `frontend/src/features/library/LikedTracksPage.tsx` (paginated liked tracks with Play & Unlike)
  - Create `frontend/src/features/library/PlaylistDetailPage.tsx` (public/private read handling, owner rename/description/visibility toggle/delete, remove track, accessible Move Up/Down reorder buttons, Play All)
  - Create `frontend/src/features/library/RecentlyPlayedPage.tsx` (paginated collapsed history with played timestamp & Play)
  - Update `frontend/src/features/catalog/TrackRow.tsx` (optional Like + Add-to-Playlist controls when authenticated, without breaking existing catalog/search tests)
  - Update `frontend/src/app/AppShell.tsx` (sidebar links for Library, Liked Tracks, Recently Played; mobile nav refinement keeping `<PlayerBar />` mounted outside `<Outlet />`)
  - Update `frontend/src/app/routes.tsx` (wrap `/library`, `/liked`, `/recently-played` in `<ProtectedRoute>`; mount public/owner `/playlist/:playlistId`)
  - Create/Update Vitest suites: `frontend/src/features/library/LibraryPages.test.tsx`, `frontend/src/features/player/useAudioController.events.test.tsx`, `frontend/src/shared/api/library.test.tsx`
- **Implementation Order:**
  1. Implement `shared/api/library.ts`, update `shared/api/playback.ts` and `shared/api/auth.ts`.
  2. Implement `useAudioController.ts` play-event stopwatch and unit-test pause/seek/repeat/track-switch/retry/anonymous-skip behavior thoroughly.
  3. Build `LikeTrackButton`, `AddToPlaylistMenu`, `LibraryPage`, `LikedTracksPage`, `PlaylistDetailPage`, and `RecentlyPlayedPage` with loading skeletons, empty states, error/retry states, and responsive Tailwind layouts.
  4. Integrate `TrackRow` actions, `AppShell` navigation, and `routes.tsx`.
  5. Run `tsc --noEmit`, `eslint .`, `vitest run`, and `vite build`.
- **Tests Required (Vitest + RTL):**
  - Like/unlike toggle & cache invalidation (`["library", "likedIds"]`, `["library", "likedTracks"]`).
  - `LibraryPage`, `LikedTracksPage`, `RecentlyPlayedPage`, `PlaylistDetailPage`: loading, empty, error/retry, and success states.
  - `PlaylistDetailPage`: public anonymous view (read-only, no edit/reorder buttons), owner edit/visibility/delete/remove/Move-Up-Down reorder, `404`/`403` error states.
  - `ProtectedRoute` redirects anonymous `/library`, `/liked`, `/recently-played` to `/login?next=...`.
  - **Cache privacy & ownership refresh:**
    - Owner viewing a private playlist -> logout (`clearAuthState`) -> verify previous private playlist contents are purged from cache and never rendered.
    - User A viewing private playlist, likes, owned playlists, and history -> logout (or session switch) -> User B logs in -> verify User A's private playlist contents and library data never appear from cache.
    - Public playlist ownership controls (`is_owner` edit/delete/reorder UI) refresh immediately on logout and on User A -> User B login (account-switch cache test).
  - `useAudioController` play-event reporting:
    - Excludes paused time and seek jumps; rotates `idempotency_key` on `repeatMode === "one"`.
    - Freezes immutable payload snapshot (`track_id`, `idempotency_key`, `played_ms`, `started_at`, `source`) and sends exact same payload across retries.
    - **Retry policy:** Retries transient network errors and `5xx` (respecting `Retry-After` on `503 playback_service_busy`, aborting sleep on `signal`); never automatically retries `400`, `401`, `403`, `404`, `409`, `422`, or `429`.
    - **Multi-request cancellation & identity binding:**
      1. Track A event retry remains pending under User A.
      2. User A switches to Track B, creating another pending event.
      3. Both `AbortController`s are registered under User A in `Map<userId, Set<AbortController>>` (same-user track switch does not cancel Track A).
      4. User A logs out.
      5. Both User A requests are aborted and cleaned up.
      6. User B logs in while Track B remains loaded.
      7. Neither User A event is submitted under User B, and User A's accumulated ms does not carry over to User B.
    - Skips reporting when anonymous and never interrupts audio on API error.
  - Existing M1–M4 Vitest regression (`playerStore.test.ts`, `PlayerBar.test.tsx`, `CatalogPages.test.tsx`, `AuthPages.test.tsx`, `client.test.ts`).
- **Acceptance Criteria:**
  - `npm run typecheck`, `npm run lint`, `npm test`, and `npm run build` pass with zero errors/warnings.
- **Failure & Rollback Considerations:**
  - Telemetry errors inside `useAudioController` are caught and ignored so playback never degrades. Frontend changes are cleanly scoped to `features/library/`, `shared/api/library.ts`, `useAudioController.ts`, `AppShell.tsx`, and `routes.tsx`.
- **Commit Boundary:** `feat(library): add frontend library, playlists, recently played, and play event tracking`

---

### Stage M5.6 — Integration, Playwright E2E & Milestone Release Verification
- **Objective:** Add full-stack Playwright E2E coverage for all M5 critical journeys across `app.tuneflow.test:5173` <-> `api.tuneflow.test:8000` (and verify `127.0.0.1` regression), confirm M0–M4 regression suites pass, and document M5 completion.
- **Dependencies:** M5.1–M5.5.
- **Files / Modules Affected:**
  - Update `frontend/e2e/helpers/db_fixture.py` (if helper needed to inspect/seed playlists or verify `play_events` / track archival in E2E)
  - Create `frontend/e2e/library.spec.ts`
  - Inspect `.github/workflows/ci.yml` (`e2e-subdomain` runs `npx playwright test`, automatically picking up `library.spec.ts`; verify rate limits in `ci.yml` accommodate the added requests cleanly)
  - Create `docs/releases/m5.md` (at implementation close-out) and update `docs/implementation-roadmap.md` status markers when complete
- **Implementation Order:**
  1. Write `frontend/e2e/library.spec.ts` covering all required M5 E2E journeys against real FastAPI + PostgreSQL 16 + demo MP3 audio.
  2. Run full backend checks (`ruff check .`, `ruff format --check .`, `mypy app`, `alembic upgrade head && alembic check`, `pytest`).
  3. Run full frontend checks (`npm run typecheck`, `npm run lint`, `npm test`, `npm run build`).
  4. Run Playwright E2E suites (`127.0.0.1` playback/search regression + `app.tuneflow.test` full suite including `auth.spec.ts`, `player.spec.ts`, `search.spec.ts`, `library.spec.ts`).
  5. Audit server logs (`SensitiveDataFilter`) and browser storage (`localStorage`/`sessionStorage` zero auth/CSRF secrets).
  6. Author `docs/releases/m5.md`.
- **Tests Required (`frontend/e2e/library.spec.ts`):**
  1. Register/login via `/register` or `/login`.
  2. Like a track, navigate to `/liked`, reload the browser (`page.reload()`), and verify persistence.
  3. Create a playlist on `/library`, add >= 2 tracks, reorder them with Move Down/Up, reload the browser, and verify persistent order.
  4. Switch playlist visibility to `public`, copy UUID URL, open `/playlist/:id` in a fresh anonymous browser context, and verify read-only playback works without edit controls.
  5. Verify another logged-in user (User B) cannot read User A's `private` playlist (receives clean not-found view / `404`), and cannot modify User A's `public` playlist (`403` / controls hidden & API denied).
  6. Play a published demo MP3 past the meaningful-play threshold, navigate to `/recently-played`, reload the browser, and verify the track appears in listening history.
  7. Verify `<PlayerBar />` audio playback continues uninterrupted (`!audio.paused`, advancing `currentTime`) across SPA navigation (`/`, `/library`, `/liked`, `/playlist/:id`, `/recently-played`).
- **Acceptance Criteria:**
  - All backend tests, frontend tests, `alembic check`, and Playwright E2E specs pass locally and across all 4 GitHub Actions CI jobs.
  - Zero M6 upload/admin scope leaked into M5.
- **Failure & Rollback Considerations:**
  - If CI `e2e-subdomain` hits rate limits across sequential specs, tune test env rate limits in `.github/workflows/ci.yml` (never relaxing production defaults in `config.py`).
- **Commit Boundary:** `test(e2e): add M5 library, playlist, and listening history E2E suite and release notes`

---

## 4. Verification & Test Matrix Summary

| Layer | Suite / Command | Scope Covered |
|---|---|---|
| **Backend Lint & Types** | `ruff check .`, `ruff format --check .`, `mypy app` | Strict typing & formatting across new `models/`, `modules/{library,playlists,playback}/`, `scripts/cleanup_play_events.py` |
| **Migrations & DB** | `alembic upgrade head && alembic check`, `test_migrations.py`, `test_m5_schema_constraints.py` | `base -> 0004 -> base -> 0004`, constraint `IntegrityError`s, FKs, `alembic check` clean |
| **Backend API & Security** | `pytest` (`test_library_likes.py`, `test_playlists.py`, `test_playlist_reorder_concurrency.py`, `test_playback_events.py`, + M0–M4 regression) | Idempotency (full canonical `409` conflict checks), concurrency (`users` quota `FOR UPDATE` + playlist `FOR UPDATE`), `409 playlist_position_space_exhausted` boundary, positive-offset invariants & rollback, private `404` vs public `403`, `Cache-Control: private, no-store` + `Pragma: no-cache` on every `GET /playlists/{id}` response (`200` and `404`) and `GET /me/*` responses, CSRF/Origin, untrusted `played_ms` bounds, per-user `429`/`503` rate limits, M2 `/playback-url` regression |
| **Frontend Static & Unit** | `npm run typecheck`, `npm run lint`, `npm test`, `npm run build` | Likes, library/playlist/history states, reorder UI, cache invalidation, `clearAuthState` cache privacy & account-switch public `is_owner` refresh, `useAudioController` `Map<userId, Set<AbortController>>` multi-request cancellation, `5xx`/`Retry-After` vs permanent `4xx` retry policy & User A -> logout -> User B isolation |
| **Browser E2E** | `npx playwright test` (`e2e` & `e2e-subdomain`) | Full persistence across reload, anonymous public UUID playlist, cross-user isolation, recently played, uninterrupted SPA audio |
