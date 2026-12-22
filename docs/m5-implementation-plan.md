# TuneFlow — Milestone M5 Implementation Plan: Library, Playlists & Listening History

- **Milestone:** M5 — Library, Playlists & Listening History
- **Published M5.2 Feature Commit:** `main` @ `13e009e346f59086961cae6c3b480eb9d46fc2f6` (`feat(library): add liked-tracks API and tests`)
- **Pre-Stage-0 Repository Audit Baseline:** `main` @ `f4e9190236274b177daf5a2ac099225991cf17a8` (CI run `50101948258`, `success` across all 4 jobs)
- **Published M5.3 Implementation Baseline:** `3c1b65e6228e86c4a90f28cc611ec7b524672b2d` (`docs(m5): finalize M5.3 architecture and implementation plan`; CI run `50328154628`, `success` across all 4 jobs)
- **Published M5.3 Feature Commit:** `58afb53afd6c1c05433259258d42d523f1dd2728` (`feat(playlists): add playlist API endpoints and tests`)
- **Published M5.4 Feature Commit (Verified Baseline):** `775e495585dff971070640c3544356bf2f525210` (`chore(playback): add event retention cleanup CLI`; CI run `50895856105`, `success` across all 4 jobs)
- **Status:** In Progress (`M5.1`–`M5.4` Complete & Published; `M5.5` Planning & Design Reconciliation Complete — Not Started; `M5.6` Pending)
- **Baseline & Stage 0 Finalization Note:** `13e009e346f59086961cae6c3b480eb9d46fc2f6` is the historical published M5.2 feature commit, and `f4e9190236274b177daf5a2ac099225991cf17a8` is the earlier pre-Stage-0 repository audit baseline (incorporating the three pre-`M5.3` audit commits `3b5a9a13024124139b696af399ccf38c0a8c73db`, `aab77ea2ada749c9ff5e257f32c1ff65bfa656aa`, and `f4e9190236274b177daf5a2ac099225991cf17a8`, verified by CI run `50101948258`). Stage 0 documentation changes were published in commit `3c1b65e6228e86c4a90f28cc611ec7b524672b2d` (parent `f4e9190236274b177daf5a2ac099225991cf17a8`), verified synchronized with `origin/main`, and passed GitHub Actions CI run `50328154628` across all four jobs (`Frontend Typecheck, Test & Build`, `Backend Lint, Typecheck & Tests`, `Real-Browser Playwright E2E`, and `Separate-Subdomain Auth & Playback E2E`). M5.3 (`modules/playlists`, `b520296`..`58afb53afd6c1c05433259258d42d523f1dd2728`) and M5.4 (`modules/playback` + `scripts/cleanup_play_events.py`, `bd1749d`..`775e495585dff971070640c3544356bf2f525210`, CI run `50895856105`) are complete and published. M5.5 has not started.
- **Architecture Spec:** [m5-architecture.md](m5-architecture.md)
- **References:**
- [Implementation Roadmap](implementation-roadmap.md)
- [Risk Register](risk-register.md)
- [Architecture Decisions (ADRs)](architecture-decisions.md)
- [M4 Architecture](m4-architecture.md)
- [Technical Blueprint](TuneFlow_Technical_Blueprint.md)

---

## 1. Repository Inspection Baseline (`3c1b65e6228e86c4a90f28cc611ec7b524672b2d` — Published M5.3 Implementation Baseline)

Distinguishes the historical published **M5.2** feature commit (`13e009e346f59086961cae6c3b480eb9d46fc2f6`), the earlier pre-Stage-0 repository audit baseline (`f4e9190236274b177daf5a2ac099225991cf17a8`), and the definitive published **M5.3** implementation baseline (`3c1b65e6228e86c4a90f28cc611ec7b524672b2d`, with `M5.1` & `M5.2` complete, Stage 0 approved/committed/pushed/CI-verified, and `M5.3`–`M5.6` implementation pending):

1. **Git & Remote State:**
   - Branch: `main`, tracking `origin/main` (`https://github.com/divyd162-debug/TuneFlow.git`).
   - **Historical M5.1 commit:** `f0c06f33e1a2117657529d637825ab54d37c5b8a` (`feat(db): add M5 library, playlist, and play_events models and migration 0004`; CI run `50032322345`).
   - **Historical published M5.2 feature commit:** `13e009e346f59086961cae6c3b480eb9d46fc2f6` (`feat(library): add liked-tracks API and tests`; CI run `50045588748`).
   - **Earlier pre-Stage-0 repository audit baseline:** `f4e9190236274b177daf5a2ac099225991cf17a8`. CI run `50101948258` completed successfully for that exact commit with all four jobs passing, incorporating the three pre-`M5.3` audit commits above `13e009e346f59086961cae6c3b480eb9d46fc2f6`:
     - `3b5a9a13024124139b696af399ccf38c0a8c73db` — playback IPv6 `/64` rate-limit normalization (`fix(rate-limit): normalize client IPs to IPv6 /64 in playback URL limiter`).
     - `aab77ea2ada749c9ff5e257f32c1ff65bfa656aa` — fail-closed E2E `*_test` database safety guard, 52 isolated tests, and CI execution (`fix(e2e): enforce *_test database guard in fixture helper and run tests in CI`).
     - `f4e9190236274b177daf5a2ac099225991cf17a8` — documentation reconciliation (`docs: reconcile M5.2 baseline, audit findings, and development commands`).
   - **Definitive published M5.3 implementation baseline:** `3c1b65e6228e86c4a90f28cc611ec7b524672b2d` (`docs(m5): finalize M5.3 architecture and implementation plan`, parent `f4e9190236274b177daf5a2ac099225991cf17a8`). Stage 0 documentation reconciliation was committed, pushed, verified synchronized with `origin/main`, and passed GitHub Actions CI run `50328154628` across all four jobs (`Frontend Typecheck, Test & Build`, `Backend Lint, Typecheck & Tests`, `Real-Browser Playwright E2E`, and `Separate-Subdomain Auth & Playback E2E`). No M5.3 application implementation has started.
2. **Alembic & Models (`backend/alembic/`, `backend/app/models/`):**
   - Current linear Alembic chain: `0001_initial_catalog.py` -> `0002_search_vectors.py` -> `0003_auth_constraints.py` -> `0004_library_playlists_history.py` (`0004 (head)`).
   - `backend/alembic/env.py` imports `app.models` and compares against `Base.metadata` (`NAMING_CONVENTION` in `backend/app/core/database.py`).
   - `backend/app/models/__init__.py` exports `Album`, `AlbumArtist`, `Artist`, `Genre`, `LikedTrack`, `PlayEvent`, `Playlist`, `PlaylistTrack`, `Session`, `Track`, `TrackArtist`, `TrackGenre`, `User` (with M5.1 models in `models/library.py`, `models/playlist.py`, and `models/playback.py`, all using `lazy="raise"`).
   - `backend/tests/integration/test_migrations.py` (`base -> 0001 -> 0002 -> 0003 -> 0004 -> 0003 -> 0004 -> base -> 0004`) and `backend/tests/integration/test_m5_schema_constraints.py` verify the `0004` tables, constraints, indexes, and cascades against PostgreSQL 16.
3. **Backend Modules (`backend/app/modules/`, `backend/app/core/`):**
   - `auth`: `dependencies.py` already provides `get_optional_auth_context`, `get_current_user`, `require_admin`, `require_origin_and_referer`, and `require_csrf` (which accepts both session-bound `"s"` tokens and pre-auth `tuneflow_preauth_nonce` `"p"` tokens).
   - `catalog`: `CatalogRepository` provides `get_published_track`, `list_published_tracks`, and eager-loading patterns (`selectinload` for `album`, `artist_credits -> artist`, `track_genres -> genre`); `catalog/service.py` exports `map_track_summary`; `catalog/schemas.py` exports `PaginatedResponse[T]` and `TrackSummary`.
   - `library` *(M5.2 Complete)*: `modules/library/{__init__,schemas,repository,service,router}.py` exposes `GET /me/liked-tracks`, `GET /me/liked-tracks/ids`, `PUT /me/liked-tracks/{track_id}`, and `DELETE /me/liked-tracks/{track_id}`, verified in `backend/tests/api/test_library_likes.py`.
   - `playback`: `router.py` exposes `POST /tracks/{track_id}/playback-url` (CSRF-exempt, `validate_origin_and_referer`, `_validate_json_request_body`, `normalize_rate_limit_ip(resolve_client_ip(...))`, `SlidingWindowRateLimiter`). `core/rate_limit.py` `compute_limiter_bucket_budgets()` partitions `RATE_LIMIT_MAX_TOTAL_BUCKETS = 20_000` across 6 limiters (`login_ip`, `login_acct`, `register_ip`, `logout_ip`, `csrf_ip`, `playback_ip`); adding the 7th limiter (`playback_events`) stays deferred to **M5.4**.
   - `api/v1/router.py` mounts `health`, `auth`, `users`, `catalog`, `library`, `media`, `playback`, `search` (`playlists` not yet implemented).
4. **Frontend (`frontend/src/`):**
   - `app/routes.tsx`: `/library` is currently a public `<PlaceholderRoute title="Your Library" />`; `/account` is wrapped in `<ProtectedRoute>`. No `/liked`, `/recently-played`, or `/playlist/:playlistId` routes exist.
   - `app/AppShell.tsx`: Desktop sidebar has Home (`/`), Search (`/search`), Library (`/library`); mobile header has Home, Search, and Auth controls; `<PlayerBar />` mounts in `<footer>` outside `<Outlet />`.
   - `shared/api/client.ts`: Exposes `apiGet`, `apiPost`, `apiPut`, `apiPatch`, `apiDelete`, in-memory CSRF token + single `403 csrf_invalid` retry, and `401` `onUnauthenticatedHandler`.
   - `shared/api/auth.ts`: `clearAuthState(queryClient)` resets `["auth", "me"]` and `["users", "me"]` (must be extended in M5 to clear `["library"]` caches).
   - `features/player/useAudioController.ts` & `stores/playerStore.ts`: Track selection, proactive URL refresh, `safePlay`, throttled `timeupdate` (`250ms`), `seeking`/`seeked`, `waiting`, `playing`, `pause`, `ended` (with `repeatMode === "one"` loop), and `error` recovery. Currently contains zero play-event reporting.
5. **CI & Tests (`.github/workflows/ci.yml`, `frontend/playwright.config.ts`):**
   - 4 CI jobs: `backend` (`ruff check`, `ruff format --check`, `mypy app`, `pytest`, `E2E database fixture safety tests`), `frontend` (`tsc --noEmit`, `eslint .`, `vitest run`, `vite build`), `e2e` (`127.0.0.1` `player.spec.ts` + `search.spec.ts`), and `e2e-subdomain` (`app.tuneflow.test:5173` <-> `api.tuneflow.test:8000` running full `npx playwright test`).
   - `frontend/e2e/helpers/db_fixture.py` (with fail-closed `*_test` DB validation verified by 52 tests in `frontend/e2e/helpers/test_db_fixture.py`) supports isolated PostgreSQL fixture seeding/revocation for Playwright.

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
| **Playlist overflow policy** | Resolved | **`409 playlist_position_space_exhausted`** | Query raw `MAX(position)` (`int \| None`), compute `next_pos` / `max_pos + 1` in Python, and reject `> 1_073_741_823` (`(INT4_MAX - 1) // 2`) before reorder or append. |
| **M5.3 endpoint response contracts (`M5.3-03`)** | Resolved & Implemented (`58afb53`) | **Explicit schemas per endpoint** | `POST /playlists` (`201 PlaylistDetail`, `tracks: []`), `GET /me/playlists` (`200 PaginatedResponse[PlaylistSummary]`), `GET /playlists/{id}` (`200 PlaylistDetail`), `PATCH /playlists/{id}` (`200 PlaylistDetail`), `POST /playlists/{id}/tracks` (`201 PlaylistTrackItem`), `PUT /playlists/{id}/tracks/order` (`200 PlaylistDetail`), `DELETE` routes (`204 No Content`). |
| **`PATCH` validation semantics (`M5.3-04`)** | Resolved & Implemented (`58afb53`) | **Reject `{}` & explicit non-null nulls (`422`)** | `PlaylistUpdateRequest` declares `name` and `visibility` non-nullable so explicit `{"name": null}` and `{"visibility": null}` are rejected by Pydantic field validation (`422`); `@field_validator("description", mode="before")` normalizes `None`/`""`/`"   "` to `None` and strips outer whitespace before field-level `max_length=1000` (allowing raw inputs `> 1000` whose stripped value is `<= 1000`); and `@model_validator(mode="after")` uses `model_fields_set` to reject empty `{}` payloads (`422`). |
| **M5.3 transaction handling (`M5.3-01`)** | Resolved & Implemented (`58afb53`) | **`LibraryService` `commit()` / `rollback()` pattern** | Reuse autobegun request `AsyncSession` (`AuthService.resolve_session`); never blindly call `self._db.begin()` or open a second session; roll back before business `AppError`s after row locks and on DB errors. |
| **Playlist track capacity & visible count** | Resolved & Implemented (`58afb53`) | **Physical slots vs published display** | `MAX_PLAYLIST_TRACKS = 500` caps total physical `playlist_tracks` rows (positive `>= 1` `Settings` validator, no extra config upper bound; `MAX_SAFE_PLAYLIST_POSITION` remains authoritative for append/reorder); `track_count` in summaries/details counts only `Track.status == "published"`; `PlaylistDetail.tracks` returns actual DB `position ASC`. |
| **`GET /me/liked-tracks/ids`** | Resolved | **Include lightweight ID endpoint (`track_id ASC`)** | Enables `TrackRow` heart buttons across Home, Search, Album, Artist, Playlist, and Recently Played without fetching full paginated pages; ordered by ascending UUID (`LikedTrack.track_id.asc()`) for deterministic responses and tests. |
| **`GET /me/recently-played` duplicates** | Resolved | **Collapse to latest play per `track_id`** | Raw rows stay in `play_events` for analytics; UI shows distinct tracks ordered by server `created_at DESC, id DESC`. |
| **Like & playlist cache strategy** | Resolved | **Invalidation-based + `setQueryData` from responses** | Simpler and race-free on `401`/`403`/`404`/`409` vs optimistic rollback; buttons disabled while `isPending`. |
| **Playlist reorder UX** | Resolved | **Move Up / Move Down buttons per track** | Keyboard-accessible, ARIA-friendly, and deterministic in Playwright vs HTML5 drag-and-drop. |
| **M5.5 playback source semantics** | Resolved (Preflight Design Decision) | **Preserve originating context across queue** | Originating view (e.g., `"playlist"`, `"album"`, `"liked"`) persists through Next/Previous queue advancement; use `"queue"` for independently constructed queues without a more meaningful context; `"player"` is the fallback. |
| **M5.5 `TrackRow` liked-state fetching** | Resolved (Preflight Design Decision) | **Shared auth + single shared `likedIds` query** | Reuse shared `useAuthQuery()` and one shared `libraryQueryKeys.likedIds` TanStack Query enabled only when authenticated; never fetch per `TrackRow`; anonymous browsing issues zero `/me/*` requests. |
| **M5.5 anonymous `player.spec.ts` Test 6** | Resolved (Preflight Design Decision) | **Update navigation target to `/search`** | Once `/library` becomes protected in Slice D, update anonymous Test 6 from `/library` to `/search` while preserving the existing audio-persistence assertions (`sameElement`, `!s.paused && s.currentTime > t0`). |
| **M5.5 Add-to-Playlist pagination** | Resolved (Preflight Design Decision) | **Initial `page_size=50` + load more** | Fetch up to 50 playlists lazily on open and allow loading additional pages when `total > loaded`; never silently omit playlists beyond page 1. |
| **M5.5 playlist deletion confirmation** | Resolved (Preflight Design Decision) | **Accessible inline or dialog confirmation** | Use an accessible inline two-step confirmation or accessible dialog; do not depend on `window.confirm`. |
| **Operational limits (`Settings`)** | Tunable defaults | `MAX_PLAYLISTS_PER_USER=100`, `MAX_PLAYLIST_TRACKS=500`, `PLAYBACK_EVENTS_RATE_LIMIT=30` (`/60s` per user), `PLAY_EVENTS_RETENTION_DAYS=90` | Exposed in `core/config.py` so tuning requires zero schema changes; existing M4 rate-limit settings remain unchanged. |

---

## 3. Sequential Implementation Stages (`M5.1` – `M5.6`)

Execute strictly one stage at a time. Each stage ends with passing checks, clean diff inspection, and a dedicated Git commit. No stage may introduce M6 upload or admin catalog features.

---

### Stage M5.1 — Database Architecture, Models & Migration (`0004`) *(Completed & Published @ `f0c06f3`)*
- **Status:** **Completed & Published** in commit `f0c06f33e1a2117657529d637825ab54d37c5b8a` (CI run `50032322345` green across all 4 jobs).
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

### Stage M5.2 — Liked Tracks & Personal Library Backend (`modules/library`) *(Completed & Published @ `13e009e`)*
- **Status:** **Completed & Published** in commit `13e009e346f59086961cae6c3b480eb9d46fc2f6` (CI run `50045588748` green across all 4 jobs).
- **Objective:** Implement idempotent track liking/unliking and paginated liked-tracks retrieval scoped strictly to the authenticated session user and published tracks, without touching playlists, playback events, rate limiters, migrations, or frontend code.
- **Dependencies:** M5.1 (`liked_tracks` table in `models/library.py` & migration `0004`), M4 (`auth/dependencies.py`), M1 (`catalog/repository.py`, `catalog/service.py`, `catalog/schemas.py`).
- **Files / Modules Affected:**
  - Create `backend/app/modules/library/__init__.py`
  - Create `backend/app/modules/library/schemas.py` (`LikedTrackItem`, `LikedTrackIdsResponse`)
  - Create `backend/app/modules/library/repository.py` (`LibraryRepository`)
  - Create `backend/app/modules/library/service.py` (`LibraryService`)
  - Create `backend/app/modules/library/router.py` (`GET /me/liked-tracks`, `GET /me/liked-tracks/ids`, `PUT /me/liked-tracks/{track_id}`, `DELETE /me/liked-tracks/{track_id}`)
  - Update `backend/app/api/v1/router.py` (mount `library_router` only)
  - Create `backend/tests/api/test_library_likes.py`
- **Implementation Order:**
  1. Define Pydantic schemas in `modules/library/schemas.py`: `LikedTrackItem(track: TrackSummary, liked_at: datetime)` (reusing `PaginatedResponse[LikedTrackItem]` and `TrackSummary` from `catalog/schemas.py`) and `LikedTrackIdsResponse(track_ids: list[uuid.UUID])`.
  2. Implement `LibraryRepository`:
     - `like_track(user_id, track_id)`: PostgreSQL `pg_insert(LikedTrack).values(user_id=user_id, track_id=track_id).on_conflict_do_nothing(index_elements=["user_id", "track_id"])`.
     - `unlike_track(user_id, track_id)`: `delete(LikedTrack).where(LikedTrack.user_id == user_id, LikedTrack.track_id == track_id)` (no track status check so stale likes on archived/unpublished tracks can be removed cleanly).
     - `list_liked_tracks(user_id, page, page_size)`: select `LikedTrack` joined with `LikedTrack.track`, filtered by `LikedTrack.user_id == user_id` and `Track.status == "published"`. Because `LikedTrack.track` and nested `Track` relationships (`album`, `artist_credits -> artist`, `track_genres -> genre`) enforce `lazy="raise"`, chain eager loads through `LikedTrack.track`:
       - `selectinload(LikedTrack.track).selectinload(Track.album)`
       - `selectinload(LikedTrack.track).selectinload(Track.artist_credits).selectinload(TrackArtist.artist)`
       - `selectinload(LikedTrack.track).selectinload(Track.track_genres).selectinload(TrackGenre.genre)`
       Order by `LikedTrack.created_at.desc(), LikedTrack.track_id.asc()`, paginate via `(page - 1) * page_size` / `.limit(page_size)`, and run the `SELECT count(*)` query with the **exact same** `(LikedTrack.user_id == user_id, Track.status == "published")` join filters, returning `(rows: list[LikedTrack], total: int)`.
     - `list_liked_track_ids(user_id)`: `select(LikedTrack.track_id).join(LikedTrack.track).where(LikedTrack.user_id == user_id, Track.status == "published").order_by(LikedTrack.track_id.asc())` (deterministic ascending UUID order; zero `TrackSummary` joins/serialization).
  3. Implement `LibraryService`:
     - Inject `session`, `LibraryRepository`, and `CatalogRepository`.
     - On `like_track`: validate target via `CatalogRepository.get_published_track(track_id)`; raise `AppError(404, "track_not_found", "Track not found")` if absent, draft, or archived; otherwise call `repository.like_track(user_id, track_id)` and commit.
     - On `unlike_track`: call `repository.unlike_track(user_id, track_id)` directly and commit.
     - On `list_liked_tracks`: map each loaded `LikedTrack` via `LikedTrackItem(track=map_track_summary(row.track), liked_at=row.created_at)` into `PaginatedResponse[LikedTrackItem]`.
     - On `list_liked_track_ids`: return `LikedTrackIdsResponse(track_ids=await repository.list_liked_track_ids(user_id))`.
  4. Implement `router.py`:
     - `GET /me/liked-tracks` (`page: Annotated[int, Query(ge=1)] = 1`, `page_size: Annotated[int, Query(ge=1, le=50)] = 20`) and `GET /me/liked-tracks/ids`: depend on `get_current_user`, derive `user_id` exclusively from `current_user.id`, and set `Cache-Control: private, no-store` and `Pragma: no-cache` directly on the injected `Response` inside each route handler (**Option A: `200 OK` responses only**). Because FastAPI evaluates `get_current_user` (`401 AppError`) and query validation (`422 RequestValidationError`) prior to the handler and `core/errors.py` builds a fresh `JSONResponse` on exceptions, `401` and `422` retain standard non-disclosing error responses without modifying `main.py`, `core/errors.py`, shared `get_current_user`, or any unrelated route. Declare `/me/liked-tracks/ids` before `/me/liked-tracks/{track_id}`.
     - `PUT /me/liked-tracks/{track_id}` and `DELETE /me/liked-tracks/{track_id}`: return `204 No Content`, derive `user_id` exclusively from `current_user.id`, and list dependencies in exact order `require_origin_and_referer`, `require_csrf`, `get_current_user` (missing/bad `Origin` or missing/invalid CSRF -> `403`; anonymous request with valid pre-auth CSRF context -> `401`; authenticated + valid Origin/CSRF -> proceeds).
  5. Mount `library_router` in `backend/app/api/v1/router.py` and write `backend/tests/api/test_library_likes.py`.
- **Tests Required (`backend/tests/api/test_library_likes.py`):**
  - **Authentication, Security & Response Caching Headers:**
    - Anonymous `GET /me/liked-tracks` and `GET /me/liked-tracks/ids` -> `401` (`ErrorResponse` with `code == "unauthenticated"`, standard error response; `Cache-Control: private, no-store` / `Pragma: no-cache` not required on `401` under Option A).
    - Anonymous `PUT`/`DELETE` with valid `Origin` + pre-auth CSRF headers (`_csrf_headers`) but no authenticated session -> `401`.
    - Missing/invalid CSRF header/cookie or untrusted `Origin` on `PUT`/`DELETE` -> `403` (even with or without session).
    - Authenticated `200 OK` on **both** `GET /me/liked-tracks` and `GET /me/liked-tracks/ids` explicitly asserts exact header values `headers["cache-control"] == "private, no-store"` and `headers["pragma"] == "no-cache"`.
    - Invalid pagination query parameters on `GET /me/liked-tracks` (`page=0`, `page_size=0`, `page_size=51`) -> `422` (`ErrorResponse` with `code == "validation_error"`, standard error response without requiring Option A `200`-only no-store headers; verify error contract and request ID remain intact).
    - Neither mutations nor list endpoints trust a caller-supplied `user_id` (e.g., `?user_id=<other_uuid>` leaves session scope intact; no request body accepted on `PUT`/`DELETE`).
  - **Like Behavior (`PUT`):**
    - First `PUT` on published track -> `204`; repeated `PUT` -> `204` (idempotent, exactly 1 `liked_tracks` row).
    - Concurrent duplicate `PUT` via `asyncio.gather` using separate `create_app()` + `async_sessionmaker(db_engine)` + `httpx.AsyncClient` instances (matching `test_auth_and_users.py`; never sharing a single `AsyncSession` concurrently) -> both `204`, zero `500`, exactly 1 row in DB.
    - `PUT` on draft, archived, or nonexistent track -> `404 track_not_found`.
  - **Unlike Behavior (`DELETE`):**
    - Existing like deleted -> `204`; repeated `DELETE` -> `204`.
    - `DELETE` on a stale like whose track has since become `archived` or `draft` still returns `204` and deletes the row.
    - Deleting another user's liked `track_id` returns `204` and leaves the other user's row intact.
  - **List Behavior (`GET /me/liked-tracks`):**
    - Default `page=1`, `page_size=20`; validation errors (`page=0`, `page_size=0`, `page_size=51`) -> `422 validation_error` (asserting `ErrorResponse` body + `request_id`).
    - Accurate paginated `items` and `total` count with draft/archived liked tracks excluded from both rows and `total`.
    - Deterministic ordering (`created_at DESC, track_id ASC`), including explicit equal-timestamp tie-breaking.
    - Cross-user isolation (User A's likes invisible to User B; `?user_id=<UserA>` ignored).
    - Empty library (`items=[]`, `total=0`) and out-of-range page (`page=99` -> `items=[]` with accurate `total`, consistent with catalog/search pagination).
  - **IDs Endpoint (`GET /me/liked-tracks/ids`):**
    - Returns only `current_user.id`'s published track UUIDs in deterministic ascending UUID order (`track_id ASC`), excluding draft/archived tracks.
- **Acceptance Criteria:**
  - `ruff check .`, `ruff format --check .`, `mypy app`, and full PostgreSQL 16 `pytest` suite (including M0–M4 and M5.1 suites) pass cleanly.
  - Zero playlist, playback-event, frontend, rate-limit, or migration `0004` changes introduced.
- **Failure & Rollback Considerations:**
  - Self-contained `modules/library/` + single router line in `api/v1/router.py`. Safe to revert cleanly.
- **Commit Boundary:** `feat(library): implement liked tracks backend endpoints and tests`

---

### Stage M5.3 — Playlist CRUD, Visibility, Membership & Safe Reordering (`modules/playlists`) *(Completed & Published @ `58afb53`)*
- **Status:** **Completed & Published** (`b520296`..`58afb53afd6c1c05433259258d42d523f1dd2728`).
- **Objective:** Implement playlist CRUD, private/public UUID-URL visibility enforcement, track membership management, and transaction-safe positive-offset track reordering.
- **Dependencies:** M5.1 (`playlists`, `playlist_tracks`), M4 (`auth/dependencies.py`), M1 (`catalog/repository.py`, `catalog/service.py`).
- **Stage 0 Specification Blockers Status:** `M5.3-01` (request-scoped `AsyncSession` `commit()`/`rollback()`), `M5.3-02` (playlist lock & authz before track lookup), `M5.3-03` (explicit endpoint response models), and `M5.3-04` (`PATCH` null/empty validation) were specified in commit `3c1b65e6228e86c4a90f28cc611ec7b524672b2d` and implemented in M5.3 (`b520296`..`58afb53afd6c1c05433259258d42d523f1dd2728`).
- **Files / Modules Affected:**
  - Update `backend/app/core/config.py` (add `max_playlists_per_user: int = 100`, `max_playlist_tracks: int = 500` with `>= 1` positive validators and no extra upper bound on `max_playlist_tracks` — service-layer `MAX_SAFE_PLAYLIST_POSITION` checks remain authoritative for safe append/reorder positions)
  - Create `backend/app/modules/playlists/__init__.py`
  - Create `backend/app/modules/playlists/schemas.py`
  - Create `backend/app/modules/playlists/repository.py` (`PlaylistsRepository`)
  - Create `backend/app/modules/playlists/service.py` (`PlaylistsService`)
  - Create `backend/app/modules/playlists/router.py`
  - Update `backend/app/api/v1/router.py` (mount `playlists_router`)
  - Update `backend/tests/unit/test_core.py` (positive validator tests for `max_playlists_per_user` & `max_playlist_tracks`)
  - Create `backend/tests/unit/test_playlists_schemas.py` (schema validation & `PlaylistUpdateRequest` matrix unit tests)
  - Create `backend/tests/integration/test_playlist_reorder_concurrency.py`
  - Create `backend/tests/api/test_playlists.py`
- **Implementation Order:**
  1. Add `max_playlists_per_user = 100` and `max_playlist_tracks = 500` with positive (`>= 1`) validators to `Settings` (with no additional configuration upper bound; service-layer `MAX_SAFE_PLAYLIST_POSITION` checks remain authoritative for position safety, independent of physical row quota).
  2. Implement Pydantic schemas (`extra="forbid"`):
     - `PlaylistCreateRequest` (`name` stripped `1..150` chars, `description` normalized via `@field_validator("description", mode="before")` before field-level `max_length=1000` check so outer whitespace is stripped and `""`/`"   "`/`None` -> `None` prior to length enforcement, `visibility` default `"private"`).
     - `PlaylistUpdateRequest`: declare `name` (`str`, `1..150` chars) and `visibility` (`Literal["private", "public"]`) as **non-nullable** fields so explicit `{"name": null}` and `{"visibility": null}` are rejected directly by **Pydantic field validation** (`422`), normalize `description` via `@field_validator("description", mode="before")` **before** field-level `max_length=1000` validation (normalizing `None`, `""`, and whitespace-only strings to `None` and stripping outer whitespace from non-empty descriptions prior to checking `<= 1,000`, so raw padded inputs `> 1,000` whose stripped value is `<= 1,000` pass while stripped values `> 1,000` fail `422`), and use `@model_validator(mode="after")` with `model_fields_set` to reject an empty PATCH payload `{}` (`len(model_fields_set) == 0` -> `422`) while leaving omitted fields untouched.
     - `PlaylistTrackAddRequest` (`track_id: UUID`), `PlaylistReorderRequest` (`track_ids: list[UUID]` rejecting duplicate UUIDs with `422`).
     - Response models: `PlaylistSummary` (`owner_display_name`, published `track_count`), `PlaylistTrackItem` (`track: TrackSummary`, actual DB `position`, `added_at`), `PlaylistDetail(PlaylistSummary)` (`tracks: list[PlaylistTrackItem]` filtered to `Track.status == "published"` ordered by `PlaylistTrack.position ASC`).
  3. Implement `PlaylistsRepository` & `PlaylistsService`:
     - **Transaction management (`M5.3-01`):** Follow the established `LibraryService` pattern on the shared request-scoped `AsyncSession` (which `AuthService.resolve_session` may leave with `in_transaction() == True`). Never blindly call `async with self._db.begin():` and never open a second independent `AsyncSession`. Read-only operations (`GET /me/playlists`, `GET /playlists/{id}`) do not commit. All mutations reuse the autobegun request transaction, explicitly call `await self._db.rollback()` **before** raising business `AppError` exceptions after acquiring row locks (and on DB errors) so `FOR UPDATE` locks are released promptly, explicitly call `await self._db.commit()` on success, and re-query/refresh/`RETURNING` under `expire_on_commit=False` so returned `PlaylistDetail.updated_at` is authoritative.
     - **Authorization helpers:** `_authorize_read` (`404 playlist_not_found` if missing or private non-owner) and `_authorize_write` (`404 playlist_not_found` if missing or private non-owner; `403 playlist_forbidden` if public non-owner). Apply playlist-first authorization across all playlist mutations.
     - **Create playlist (`POST /playlists` -> `201 PlaylistDetail`):** Lock `SELECT id FROM users WHERE id = :user_id FOR UPDATE`, count existing playlists for `owner_id`, rollback & raise `409 playlist_limit_exceeded` if `>= max_playlists_per_user`, insert playlist (duplicate names allowed), bump/read authoritative timestamps, commit, and return `PlaylistDetail` (`tracks: []`, `track_count: 0`).
     - **List owned playlists (`GET /me/playlists` -> `200 PaginatedResponse[PlaylistSummary]`):** Scope exclusively to `Playlist.owner_id == current_user.id`, order deterministically by `updated_at DESC, id ASC`, source `owner_display_name` from `current_user.display_name` (`is_owner = True`), aggregate `track_count` strictly over `Track.status == "published"` rows in a single listing query (zero N+1 queries) alongside a separate bounded total-count query, preserving `lazy="raise"` on `Playlist.owner` and `Playlist.tracks`.
     - **Read playlist detail (`GET /playlists/{id}` -> `200 PlaylistDetail`):** Eager-load `Playlist.owner` (`selectinload`) and visible `Track.status == "published"` membership rows ordered by `PlaylistTrack.position ASC` with nested `selectinload` (`album`, `artist_credits -> artist`, `track_genres -> genre`) and actual DB `position` values (`lazy="raise"` safe).
     - **Update / delete playlist (`PATCH /playlists/{id}` -> `200 PlaylistDetail`; `DELETE /playlists/{id}` -> `204`):** Lock `playlists` `FOR UPDATE`, `_authorize_write`, update only fields present in `model_fields_set` (with explicit `updated_at = func.now()` + authoritative refresh) or delete, commit.
     - **Consistent lock ordering:** `POST /playlists` locks `users`; all playlist write paths (`PATCH`, `DELETE`, `POST /tracks`, `DELETE /tracks/{tid}`, `PUT /tracks/order`) lock only the target `playlists` row (`SELECT ... FROM playlists WHERE id = :id FOR UPDATE`) before touching `playlist_tracks` (never locking `users` after `playlists`).
     - **Add track (`POST /playlists/{id}/tracks` -> `201 PlaylistTrackItem`, exact order `M5.3-02`):**
       1. Lock `playlists` row (`SELECT ... FROM playlists WHERE id = :id FOR UPDATE`).
       2. Verify exists & `_authorize_write` (`404` missing/private non-owner; `403` public non-owner — rolling back before raising).
       3. Verify `CatalogRepository.get_published_track(track_id)` (`rollback()` + `404 track_not_found` if absent/draft/archived).
       4. Count **physical `playlist_tracks` rows** (`>= max_playlist_tracks` -> `rollback()` + `409 playlist_track_limit_exceeded`).
       5. Query raw `MAX(position)` as `int | None` (never `+ 1` inside PostgreSQL `INTEGER` SQL), compute `next_pos = 0 if max_pos is None else max_pos + 1` in Python, and reject `next_pos > 1_073_741_823` (`(INT4_MAX - 1) // 2`) with `rollback()` + `409 playlist_position_space_exhausted`.
       6. Insert `PlaylistTrack` (`added_by=current_user.id`) and flush; on `IntegrityError`, rollback and inspect SQLSTATE / constraint name (matching `auth/repository.py`): map `23505` on `pk_playlist_tracks` to `409 playlist_track_exists`, while letting `23503` (FK violation, e.g., concurrent track hard-delete) and unexpected failures propagate.
       7. Explicitly update `playlists.updated_at = func.now()`, commit, and return `PlaylistTrackItem`.
     - **Remove track (`DELETE /playlists/{id}/tracks/{track_id}` -> `204`):** Lock `playlists` `FOR UPDATE`, `_authorize_write`, delete `(playlist_id, track_id)` without requiring `Track.status == "published"` (allowing archived/draft cleanup), bump `playlists.updated_at = func.now()` **only when `rowcount > 0`** (no-op delete leaves `updated_at` untouched), commit.
     - **Reorder (`PUT /playlists/{id}/tracks/order` -> `200 PlaylistDetail`):** Lock `playlists` `FOR UPDATE`, `_authorize_write`, exact-set validation against published tracks (`409 playlist_tracks_mismatch` on missing/extra/hidden/unknown IDs), zero-visible-track shortcut, concrete `INT4` overflow check (`max_pos > 1_073_741_823` -> `rollback()` + `409 playlist_position_space_exhausted` before either update phase), Phase 1 positive-offset `position + offset`, Phase 2 `CASE` update `0..K-1` published + `K..N-1` hidden preserving relative order (if `result.rowcount < len(target_positions)` due to a concurrent `ON DELETE CASCADE` track hard-delete, immediately `await self._db.rollback()` and raise **`409 Conflict`** with code **`playlist_tracks_changed`** and message `"Playlist membership changed while reordering; please retry"`, never committing partial positions or mapping this to `500` while preserving distinct handling for unrelated integrity errors), explicitly bump `playlists.updated_at`, commit, and return authoritative `PlaylistDetail`.
  4. Implement `router.py`: declare `PUT /playlists/{playlist_id}/tracks/order` **before** `DELETE /playlists/{playlist_id}/tracks/{track_id}`. Bind exact response models (`PlaylistDetail`, `PaginatedResponse[PlaylistSummary]`, `PlaylistTrackItem`, `204` empty body). `GET /playlists/{id}` uses `get_optional_auth_context` and sets `Cache-Control: private, no-store` + `Pragma: no-cache` on **every** response (both `200` and `404`). Do **not** rely solely on FastAPI's injected `Response` object, because `handle_app_error` (`core/errors.py`) discards `Response` headers when `AppError` is raised; wrap `service.get_playlist(...)` in `router.py` to attach `{"Cache-Control": "private, no-store", "Pragma": "no-cache"}` to `exc.headers` before re-raising `AppError`, while setting `response.headers` for `200 OK`. `GET /me/playlists` sets `Cache-Control: private, no-store` and `Pragma: no-cache` on `200`; all 6 unsafe routes enforce `dependencies=[Depends(require_origin_and_referer), Depends(require_csrf)]` + `get_current_user`.
  5. Write unit, API, authorization, caching, overflow boundary, and isolated multi-session concurrency tests.
- **Tests Required:**
  - `test_core.py`: `Settings` rejects `MAX_PLAYLISTS_PER_USER <= 0` and `MAX_PLAYLIST_TRACKS <= 0` (retaining no extra upper bound on `max_playlist_tracks`).
  - `test_playlists_schemas.py`: Full matrix unit tests for `PlaylistUpdateRequest` (`{}`, `{"name": null}`, `{"visibility": null}`, `{"description": null}`, `{"description": ""}`, `{"description": "   "}`, omitted fields, unknown `extra="forbid"` fields, invalid visibility, `name` `1..150` bounds, `description` raw input `> 1,000` chars whose stripped value is `<= 1,000` accepted, and `description` whose stripped value is `> 1,000` chars rejected `422`) and `PlaylistReorderRequest` duplicate UUID rejection.
  - `test_playlists.py`:
    - Dependency order & auth: anonymous `GET /me/playlists` and all 6 unsafe endpoints (`401` with valid Origin/pre-auth CSRF; `403` without Origin or CSRF, never leaking private `404` before auth/CSRF); authenticated request works cleanly even when `AuthService.resolve_session` leaves the shared `AsyncSession` `in_transaction() == True` (`last_seen_at` < 300s).
    - Create & list: `POST /playlists` returns `201 PlaylistDetail` (`tracks: []`, `track_count: 0`), blank name rejected (`422`), duplicate names allowed, `owner_id` derived solely from session (`extra="forbid"` rejects body `owner_id`, `?user_id=`/`?owner_id=` ignored), `max_playlists_per_user` enforced (`409`); `GET /me/playlists` returns `200 PaginatedResponse[PlaylistSummary]` with `updated_at DESC, id ASC` (including equal-timestamp tie-breaking), `published`-only `track_count`, pagination bounds (`page=0`, `page_size=0`, `page_size=51` -> `422`), zero N+1 / `lazy="raise"` compliance, `Cache-Control: private, no-store` + `Pragma: no-cache` on `200`, and owner isolation.
    - Visibility & non-disclosure: private playlist owner `GET` (`200`), `PATCH` (`200 PlaylistDetail`), `DELETE` (`204`, leaving `404` + caching headers and zero orphan `playlist_tracks`); anonymous `GET` (`404`); User B `GET` (`404`) and User B `PATCH`/`DELETE`/`POST tracks`/`DELETE tracks/{id}`/`PUT order` (`404 playlist_not_found`); missing UUID `GET` (`404`). Public playlist anonymous (`is_owner: false`), owner (`is_owner: true`), and User B (`is_owner: false`) `GET` (`200`), User B writes (`403 playlist_forbidden`), and visibility transitions (`private -> public -> private`) taking effect immediately. Every `200` and `404` on `GET /playlists/{id}` explicitly asserts `Cache-Control: private, no-store` and `Pragma: no-cache`.
    - Authorization-before-track-lookup (`M5.3-02`): User B calling `POST /playlists/{public_id}/tracks` with a **draft**, **archived**, or **nonexistent** track UUID returns `403 playlist_forbidden` (not `404 track_not_found`), and returns `404 playlist_not_found` on a private playlist.
    - Membership & PATCH: `PATCH` null/empty/omission behaviors matching `test_playlists_schemas.py` end-to-end; `POST /playlists/{id}/tracks` returns `201 PlaylistTrackItem` (bumping parent `updated_at`), rejects duplicate published track (`409 playlist_track_exists`), draft/archived/missing track (`404 track_not_found`), and `max_playlist_tracks` physical count (including archived tracks occupying slots); `DELETE /playlists/{id}/tracks/{track_id}` returns `204` empty body, removes archived/draft tracks, leaves `updated_at` unchanged on no-op deletes, preserves sparse positions in `PlaylistDetail.tracks` (`position ASC`), and uses `MAX(position) + 1` (never `COUNT(*)`) on subsequent append.
    - Reorder & overflow: valid permutation (`200 PlaylistDetail` with `0..N-1`), single-track compaction, empty `[]`, duplicate IDs (`422`), missing/extra/unknown/hidden-archived IDs (`409 playlist_tracks_mismatch`), hidden archived tracks retained at `K..N-1` in relative order; reorder succeeds at `max_pos = 1_073_741_823` and rejects pre-write at `max_pos = 1_073_741_824` (`409 playlist_position_space_exhausted`); append succeeds up to `next_pos = 1_073_741_823` and rejects at `next_pos = 1_073_741_824` (and when an existing row sits at `INT4_MAX`, without SQL `NumericValueOutOfRange`).
    - Route order: `DELETE /playlists/{id}/tracks/order` (or wrong method) resolves cleanly without UUID-parsing `"order"` as `422` when declared after `PUT /tracks/order`.
  - `test_playlist_reorder_concurrency.py`:
    - Instrument/hook between Phase 1 and Phase 2 proving `CHECK (position >= 0)` and `UNIQUE (playlist_id, position)` hold mid-transaction and rollback on simulated failure restores original positions atomically while releasing locks.
    - Separate `AsyncSession` / DB connection concurrency (`asyncio.gather`, never sharing one `AsyncSession`): concurrent `PUT /order + PUT /order`, `PUT /order + POST /tracks`, `PUT /order + DELETE /tracks/{id}`, and `POST /playlists` at `99` playlists (`MAX_PLAYLISTS_PER_USER = 100`, exactly one `201` and `409` for the rest) — zero deadlocks, zero `500`s, consistent ordering or clean `409`.
    - Concurrent track hard-delete (`DELETE FROM tracks` via separate session) interaction tests verifying FK `23503` propagation (never `409 playlist_track_exists`) on `POST /tracks`, and verifying that a concurrent track deletion lowering Phase 2 affected rows (`result.rowcount < len(target_positions)`) during `PUT /order` rolls back all position changes cleanly and returns `409 playlist_tracks_changed` (not `500` or partial writes).
- **Acceptance Criteria:**
  - *API & authorization:* All 8 endpoints return their exact specified response models/status codes; all 6 unsafe endpoints enforce Origin -> CSRF -> authenticated user checks before exposing playlist data; private playlists return `404` for reads and writes by non-owners; public playlists return `403` on non-owner writes (including when submitting draft/archived/nonexistent track IDs); ownership is always session-derived; visibility toggles apply immediately.
  - *Validation & capacity:* Every `PlaylistUpdateRequest` null/empty/omission/unknown-field case matches the contract (`{}` -> `422`, `{"name": null}` -> `422`, `{"visibility": null}` -> `422`, `null`/`""`/`"   "` descriptions clear the field, padded `description` > `1,000` raw chars with `<= 1,000` stripped chars is accepted, stripped `description` > `1,000` chars -> `422`); blank and overlong names (`> 150`) fail `422`; `MAX_PLAYLISTS_PER_USER = 100` and physical `MAX_PLAYLIST_TRACKS = 500` (`>= 1` `Settings` validators) reject overflow with `409`; duplicate `(playlist_id, track_id)` returns `409 playlist_track_exists` while `23503` FK errors are not masked; draft/archived tracks cannot be newly added.
  - *Caching & responses:* `GET /playlists/{id}` sets `Cache-Control: private, no-store` and `Pragma: no-cache` on both `200` and `404` (via `AppError.headers`); `GET /me/playlists` sets both headers on `200`; `204` endpoints return empty bodies.
  - *Ordering & integrity:* Appends after deletes allocate via Python `MAX(position) + 1`; reorder succeeds at `max_pos = 1_073_741_823` and rejects pre-write above it without SQL `INT4` overflow; duplicate IDs return `422` and missing/extra/hidden/unknown IDs return `409`; positive-offset two-phase updates preserve `CHECK (position >= 0)` and `UNIQUE (playlist_id, position)` at every step and roll back cleanly on failure; parent `updated_at` bumps on actual mutations, stays unchanged on no-op deletes, and returns authoritative non-stale values.
  - *Concurrency & request transaction safety:* Authenticated writes execute cleanly atop `AuthService.resolve_session`'s autobegun request `AsyncSession` (`< 300s` path) without `InvalidRequestError`; concurrent creation at `99` playlists permits exactly 1; concurrent reorder/add/remove operations serialize or conflict cleanly with zero deadlocks or `500`s; concurrent `DELETE FROM tracks` causing Phase 2 `rowcount < len(target_positions)` rolls back the reorder transaction completely and returns `409 playlist_tracks_changed` (never `500` or partial writes), while `POST /tracks` propagates `23503` without misclassifying as `409 playlist_track_exists`.
  - *Tooling:* `ruff check .`, `ruff format --check .`, `mypy app`, `alembic check`, and the full PostgreSQL 16 `pytest` suite (including `test_core.py`, `test_playlists_schemas.py`, `test_playlists.py`, `test_playlist_reorder_concurrency.py`, and M0–M5.2 regressions) pass cleanly.
- **Failure & Rollback Considerations:**
  - Reorder and quota transactions explicitly call `await self._db.rollback()` before raising business `AppError`s or on DB exceptions so `FOR UPDATE` locks are released immediately rather than held until session teardown. Because `ON DELETE CASCADE` on `tracks` does not take `playlists FOR UPDATE`, Phase 2 validates `result.rowcount == len(target_positions)` (rolling back and raising `409 playlist_tracks_changed` if lower) and `add_track` distinguishes `23505` vs `23503` so concurrent track deletion never commits partial state or misclassifies errors. Module remains isolated under `modules/playlists/`.
- **Commit Boundary:** `feat(playlists): implement playlist CRUD, visibility, membership, and safe reordering`

---

### Stage M5.4 — Playback Events & Recently Played Backend (`modules/playback`) *(Completed & Published @ `775e495`)*
- **Status:** **Completed & Published** (`bd1749d`..`775e495585dff971070640c3544356bf2f525210`; CI run `50895856105` green across all 4 jobs).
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

### Stage M5.5 — Frontend Library, Likes, Playlists & History *(Planning Complete — Not Started)*
- **Status:** **Pending / Not Started** (preflight and design reconciliation completed against baseline `775e495585dff971070640c3544356bf2f525210`).
- **Objective:** Build `/library`, `/liked`, `/recently-played`, and `/playlist/:playlistId` views, integrate like/add-to-playlist actions on `TrackRow`, wire `useAudioController` active-segment play-event reporting, update `AppShell`/`routes.tsx`, and harden `clearAuthState` / `completeAuthSessionTransition` (plus stale-`401` handling if required).
- **Dependencies:** M5.2, M5.3 (`58afb53`), M5.4 (`775e495`) backend APIs; M4 frontend auth (`client.ts`, `auth.ts`, `ProtectedRoute.tsx`).
- **Approved Five-Slice Implementation Sequence (execute strictly in order):**
  1. **Slice A — API clients, query keys, auth cache privacy, threshold helper:**
     - Create `frontend/src/shared/api/library.ts` (exact §7.2 `libraryQueryKeys`, reusing `PaginatedResponse<T>` from `search.ts`, zero circular import with `auth.ts`, bodyless `PUT`/`DELETE` passing `undefined`, **forwarding TanStack Query's `AbortSignal`** on every private library query).
     - Update `frontend/src/shared/api/playback.ts` (`recordPlayEvent(payload, signal)` forwarding `AbortSignal` to `apiPost`, `computePlayThresholdMs`, keeping `requestPlaybackUrl` with `skipCsrf: true` unchanged).
     - Update `frontend/src/shared/api/auth.ts` (`clearAuthState` & `completeAuthSessionTransition`): **cancel in-flight `["library"]` queries before** removing `likedIds`, `likedTracks`, `playlists.mine`, `recentlyPlayed`, and non-public `playlists.detail` entries, then `resetQueries({ queryKey: ["library", "playlists", "detail"] })`; add a session-generation or equivalent guard if cancellation alone cannot prevent late responses from repopulating private cache. Keep zero auth/CSRF tokens in `localStorage`/`sessionStorage`.
     - **Mandatory stale-`401` investigation (`client.ts`):** Inspect `frontend/src/shared/api/client.ts` and `registerAuthUnauthenticatedHandler` to verify whether a request initiated by User A returning `401` after User B authenticates can clear User B's CSRF/session cache. Do not assume `AbortController` alone solves this race; if `client.ts` cannot prevent it, include the smallest necessary `client.ts` guard and tests in Slice A.
     - Tests: `frontend/src/shared/api/library.test.tsx` + updated `frontend/src/shared/api/auth.test.tsx` (and `client.test.ts` if `client.ts` changes).
  2. **Slice B — Playback source context and event telemetry:**
     - Update `frontend/src/stores/playerStore.ts` to track optional `PlayEventSource | null` (`playTrack(track, queue?, source?)`), **preserving originating context across Next/Previous queue advancement**, using `"queue"` for independently constructed queues without a more meaningful context, and `"player"` as fallback.
     - Update `frontend/src/features/player/useAudioController.ts` (user-bound `playSessionRef` with `userId` and `performance.now()` stopwatch excluding paused/buffering/seeking/error intervals and flushing on programmatic `isPlaying -> false`, safe `QueryClientContext` handling so `PlayerBar.test.tsx` stays safe, `Map<userId, Set<AbortController>>` tracking per-request controllers deleted in `finally`, aborting all controllers for `prevUserId` on logout/`401`/account switch while preserving independent pending requests across same-user track switches, frozen immutable payload snapshots, bounded `5xx`/network retries respecting `Retry-After` on `503` and never retrying `400`/`401`/`403`/`404`/`409`/`422`/`429`, `sessionKey` rotation on `repeatMode === "one"` loop, flush on track switch/ended/unmount, invalidating `recentlyPlayed` only if `activeAuthUserIdRef.current === snapshotUserId`).
     - Tests: `frontend/src/features/player/useAudioController.events.test.tsx` + `playerStore.test.ts` updates.
  3. **Slice C — Like and Add-to-Playlist actions:**
     - Create `frontend/src/features/library/LikeTrackButton.tsx` & `AddToPlaylistMenu.tsx`.
     - Reuse the shared `useAuthQuery()` query and **one shared `libraryQueryKeys.likedIds` query** enabled only when authenticated (never one liked-ID request per `TrackRow`; zero `/me/*` requests during anonymous catalog browsing).
     - Add-to-Playlist loads playlists lazily on open with initial `page_size=50` and **supports fetching additional pages** whenever `total > loaded` (never silently omitting playlists beyond page 1).
     - Update `frontend/src/features/catalog/TrackRow.tsx` (optional authenticated actions + `playSource` forwarded to `playTrack` + optional row-actions slot) and callers (`HomePage.tsx`, `AlbumPage.tsx`, `ArtistPage.tsx`, `SearchPage.tsx`), adjusting standalone unit-test `fetch` stubs as needed.
     - Tests: component tests covering authenticated/anonymous rendering, pending-disabled states, `409` duplicate errors, multi-page playlist loading, and keyboard dismissal.
  4. **Slice D — Library, Liked Tracks, Recently Played pages, routing and navigation:**
     - Create `frontend/src/features/library/{LibraryPage,LikedTracksPage,RecentlyPlayedPage}.tsx` with loading skeletons, empty states, error/retry states, pagination, create-playlist form, and quick links to `/liked` and `/recently-played`.
     - Update `frontend/src/app/routes.tsx` (wrap `/library`, `/liked`, `/recently-played` in `<ProtectedRoute>`).
     - Update `frontend/src/app/AppShell.tsx` (desktop sidebar `Liked Tracks` & `Recently Played`; mobile header compact `Home`, `Search`, **`Library`** + auth controls; keep `<PlayerBar />` outside `<Outlet />`).
     - Update `frontend/e2e/player.spec.ts` **Test 6** (anonymous navigation target changed from protected `/library` to `/search`, preserving the existing single-`<audio>` and active-playback persistence assertions without weakening the test).
     - Tests: `LibraryPages.test.tsx` coverage for all 3 pages, `ProtectedRoute` redirects, and `AppShell` nav.
  5. **Slice E — Playlist detail, editing, visibility, membership and accessible reordering:**
     - Create `frontend/src/features/library/PlaylistDetailPage.tsx` and mount public/owner `/playlist/:playlistId` in `frontend/src/app/routes.tsx`.
     - Gate mutating controls strictly on `is_owner === true`; non-disclosing not-found UI on `404`; send only changed fields on `PATCH` (never `{}` or explicit `name: null`/`visibility: null`; `description: null` clears description); handle `409 playlist_tracks_mismatch` / `playlist_tracks_changed` by refetching detail.
     - Use **accessible inline two-step confirmation or accessible dialog** for playlist deletion (never `window.confirm`).
     - Accessible Move Up / Move Down buttons operating on array indices (handling sparse DB `position` values) calling `PUT /playlists/{id}/tracks/order`.
     - Tests: extend `LibraryPages.test.tsx` for anonymous public read, owner CRUD/visibility/delete/remove/reorder, `404`/`403`/`409`, logout & User A → User B cache privacy, and public `is_owner` refresh.
- **Files / Modules Affected:**
  - Create `frontend/src/shared/api/library.ts`
  - Update `frontend/src/shared/api/playback.ts`, `frontend/src/shared/api/auth.ts` (and minimal `frontend/src/shared/api/client.ts` change if Slice A's stale-`401` audit requires it)
  - Update `frontend/src/stores/playerStore.ts` & `frontend/src/features/player/useAudioController.ts`
  - Create `frontend/src/features/library/{LikeTrackButton,AddToPlaylistMenu,LibraryPage,LikedTracksPage,RecentlyPlayedPage,PlaylistDetailPage}.tsx`
  - Update `frontend/src/features/catalog/TrackRow.tsx` (and `HomePage.tsx`, `AlbumPage.tsx`, `ArtistPage.tsx`, `SearchPage.tsx` for `playSource`), `frontend/src/app/AppShell.tsx`, `frontend/src/app/routes.tsx`, and `frontend/e2e/player.spec.ts` (Test 6 anonymous target `/library` -> `/search`)
  - Create/Update Vitest suites: `frontend/src/shared/api/library.test.tsx`, `frontend/src/shared/api/auth.test.tsx` (and `client.test.ts` if changed), `frontend/src/features/player/useAudioController.events.test.tsx`, `frontend/src/stores/playerStore.test.ts`, `frontend/src/features/library/LibraryPages.test.tsx` (plus affected catalog/home/search test stubs)
- **Implementation Order:** Execute strictly Slices A -> B -> C -> D -> E, running `tsc --noEmit`, `eslint .`, `vitest run`, and `vite build` after each slice (and verifying `player.spec.ts` when Slice D protects `/library`).
- **Tests Required (Vitest + RTL):**
  - Like/unlike toggle & cache invalidation (`["library", "likedIds"]`, `["library", "likedTracks"]`), shared single `likedIds` query (never per-`TrackRow`), zero `/me/*` calls when anonymous.
  - Add-to-Playlist lazy fetch (`page_size=50`) + pagination for `total > 50` + `409` error handling.
  - `LibraryPage`, `LikedTracksPage`, `RecentlyPlayedPage`, `PlaylistDetailPage`: loading, empty, error/retry, pagination, and success states.
  - `PlaylistDetailPage`: public anonymous view (read-only, no edit/reorder buttons), owner edit/visibility/accessible delete confirmation (no `window.confirm`)/remove/Move-Up-Down reorder (including sparse DB `position`), `404`/`403`/`409` error states.
  - `ProtectedRoute` redirects anonymous `/library`, `/liked`, `/recently-played` to `/login?next=...`; `AppShell` renders mobile `Library` link.
  - **Cache privacy, cancellation, stale-`401` & ownership refresh:**
    - Private library queries forward TanStack Query's `AbortSignal`; logout/`401`/login transitions call `cancelQueries({ queryKey: ["library"] })` before removing private cache entries.
    - Late in-flight User A response cannot repopulate private cache after logout or User A → User B transition (via cancellation plus session-generation guard if needed).
    - Stale `401` from User A cannot clear User B's CSRF/session state after User B authenticates.
    - Owner viewing a private playlist -> logout (`clearAuthState`) -> previous private playlist contents are purged and never rendered.
    - User A viewing private playlist, likes, owned playlists, and history -> logout (or session switch) -> User B logs in -> User A's data never appears from cache; public playlist `is_owner` controls refresh immediately.
  - `useAudioController` play-event reporting:
    - Excludes paused time and seek jumps; preserves originating `source` across queue advancement (`"queue"` fallback for independent queues, `"player"` default); rotates `idempotency_key` on `repeatMode === "one"`.
    - Freezes immutable payload snapshot (`track_id`, `idempotency_key`, `played_ms`, `started_at`, `source`) and sends exact same payload across retries.
    - **Retry policy:** Retries transient network errors and `5xx` (respecting `Retry-After` on `503 playback_service_busy`, aborting sleep on `signal`); never automatically retries `400`, `401`, `403`, `404`, `409`, `422`, or `429`.
    - **Multi-request cancellation & identity binding:** Track A + Track B concurrent same-user pending requests stay alive across track switch; User A logout aborts both and carries `0 ms` to User B.
    - Skips reporting when anonymous and never interrupts audio on API error.
  - Existing M1–M4 Vitest regression (`playerStore.test.ts`, `PlayerBar.test.tsx`, `CatalogPages.test.tsx`, `HomePage.test.tsx`, `SearchPage.test.tsx`, `AuthPages.test.tsx`, `client.test.ts`).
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
| **Backend API & Security** | `pytest` (`test_library_likes.py`, `test_playlists_schemas.py`, `test_playlists.py`, `test_playlist_reorder_concurrency.py`, `test_playback_events.py`, `test_core.py`, + M0–M4 regression) | Idempotency (full canonical `409` conflict checks), concurrency (`users` quota `FOR UPDATE` + playlist `FOR UPDATE` + track hard-delete `409 playlist_tracks_changed` / `23503` races), `409 playlist_position_space_exhausted` boundary, positive-offset invariants & rollback, `AsyncSession` autobegin `commit()`/`rollback()`, authz-before-track-lookup, `PATCH` pre-length normalization & null/empty validation, private `404` vs public `403`, `Cache-Control: private, no-store` + `Pragma: no-cache` on every `GET /playlists/{id}` response (`200` and `404`) and on `200 OK` responses of `GET /me/*` endpoints (plus `401`/`422` standard error assertions), CSRF/Origin, untrusted `played_ms` bounds, per-user `429`/`503` rate limits, M2 `/playback-url` regression |
| **Frontend Static & Unit** | `npm run typecheck`, `npm run lint`, `npm test`, `npm run build` | Likes, library/playlist/history states, reorder UI, cache invalidation, `clearAuthState` cache privacy & account-switch public `is_owner` refresh, `useAudioController` `Map<userId, Set<AbortController>>` multi-request cancellation, `5xx`/`Retry-After` vs permanent `4xx` retry policy & User A -> logout -> User B isolation |
| **Browser E2E** | `npx playwright test` (`e2e` & `e2e-subdomain`) | Full persistence across reload, anonymous public UUID playlist, cross-user isolation, recently played, uninterrupted SPA audio |
