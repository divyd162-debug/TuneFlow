# TuneFlow — Milestone M3 Implementation Plan: PostgreSQL Full-Text Music Search

**Milestone:** M3 — PostgreSQL Full-Text Search  
**Baseline:** Branch `main`, commit `05e0a67` *(M3 implemented in `2686afe`–`7be8c1a`; current repo baseline `13e009e`)*  
**Phase:** Historical Plan — M3.1–M3.5 Implemented & Published *(See [implementation-roadmap.md](implementation-roadmap.md))*
**Architecture Spec:** [m3-architecture.md](m3-architecture.md)
**API Reference:** [Search API Reference](api/search.md)
**Release Notes:** [M3 Release Preparation Notes](releases/m3.md)

---

## 1. Repository Inspection Baseline (`05e0a67`)

Verified directly against the codebase:

1. **Models & Migrations (`backend/app/models/catalog.py`, `backend/alembic/versions/0001_initial_catalog.py`):**
   - Core catalog tables: `artists`, `albums`, `album_artists`, `tracks`, `track_artists`, `genres`, `track_genres`.
   - `tracks.status` is `'draft' | 'published' | 'archived'`.
   - `CatalogRepository` (`backend/app/modules/catalog/repository.py`) enforces public visibility via `Track.status == "published"`, `_album_has_published_track()`, and `_artist_has_published_track()`.
   - `alembic/versions/` currently has only `0001_initial_catalog.py` (revision `"0001"`).
   - `backend/tests/integration/test_migrations.py` tests full `upgrade("head")` → `downgrade("base")` → `upgrade("head")` on `tuneflow_test`.
2. **API & Schemas (`backend/app/api/v1/router.py`, `backend/app/modules/catalog/schemas.py`, `backend/app/core/errors.py`):**
   - `api_v1_router` mounts `health_router`, `catalog_router`, `media_router`, `playback_router` under `/api/v1`.
   - `PaginatedResponse[T]`, `TrackSummary`, `AlbumSummary`, and `ArtistSummary` already exist in `catalog/schemas.py`.
   - `page >= 1`, `1 <= page_size <= 50` is the established pagination bound.
   - Global exception handlers in `app/core/errors.py` return `{ "error": { "code", "message", "request_id" } }`.
3. **Seed Data (`backend/scripts/seed.py`):**
   - Seeds 4 genres, 4 artists (3 published + 1 `Draft Studio Collective`), albums, and tracks (8 published + 1 archived).
   - Currently does not populate any `search_vector` columns.
4. **Frontend (`frontend/src/app/AppShell.tsx`, `routes.tsx`, `shared/api/catalog.ts`, `features/catalog/`):**
   - `AppShell.tsx` already has a `<NavLink to="/search">` in the desktop sidebar and mounts `<PlayerBar />` in `<footer>` outside `<Outlet />`.
   - `routes.tsx` currently renders `<PlaceholderRoute title="Search" />` at `/search`.
   - `TrackRow.tsx` and `AlbumCard.tsx` already exist and integrate with `playerStore` and `/album/:albumId`, `/artist/:artistId`.
   - Mobile `<header>` in `AppShell.tsx` currently has no navigation links.
5. **CI (`.github/workflows/ci.yml`):**
   - Runs `ruff check .`, `ruff format --check .`, `mypy app`, `pytest` (against PostgreSQL 16), `npm run typecheck`, `npm run lint`, `npm test` (Vitest), `npm run build`, and Playwright E2E (`frontend/e2e/`).

---

## 2. Proposed Database Changes

### 2.1 SQLAlchemy Models (`backend/app/models/catalog.py`)

Add `TSVECTOR` (`from sqlalchemy.dialects.postgresql import TSVECTOR`) nullable-false (with server default `''::tsvector` or populated on insert/backfill) column + GIN index + functional `lower(...)` `text_pattern_ops` index on each entity:

- **`Artist`**:
  - `search_vector: Mapped[Any]` (`TSVECTOR`, `nullable=False`, `server_default=text("''::tsvector")`)
  - Index: `Index("ix_artists_search_vector", "search_vector", postgresql_using="gin")`
  - Index: `Index("ix_artists_name_lower_prefix", text("lower(name) text_pattern_ops"))` (verified against PostgreSQL DDL so `Base.metadata` matches Alembic `0002`)
- **`Album`**:
  - `search_vector: Mapped[Any]` (`TSVECTOR`, `nullable=False`, `server_default=text("''::tsvector")`)
  - Index: `Index("ix_albums_search_vector", "search_vector", postgresql_using="gin")`
  - Index: `Index("ix_albums_title_lower_prefix", text("lower(title) text_pattern_ops"))`
- **`Track`**:
  - `search_vector: Mapped[Any]` (`TSVECTOR`, `nullable=False`, `server_default=text("''::tsvector")`)
  - Index: `Index("ix_tracks_search_vector", "search_vector", postgresql_using="gin")`
  - Index: `Index("ix_tracks_title_lower_prefix", text("lower(title) text_pattern_ops"))`

### 2.2 Alembic Migration (`backend/alembic/versions/0002_search_vectors.py`)

- `revision = "0002"`, `down_revision = "0001"`.
- **`upgrade()`:**
  1. Add `search_vector` (`TSVECTOR`, `nullable=False`, `server_default=sa.text("''::tsvector")`) to `artists`, `albums`, `tracks`.
  2. Run SQL backfill `UPDATE` statements inside the migration to populate `search_vector` for any existing rows in `artists`, `albums`, and `tracks`.
  3. Create GIN indexes (`ix_artists_search_vector`, `ix_albums_search_vector`, `ix_tracks_search_vector`).
  4. Create B-tree `text_pattern_ops` indexes on `lower(name)` / `lower(title)` for exact & prefix tiering.
- **`downgrade()`:**
  1. Drop the 6 indexes in reverse order.
  2. Drop `search_vector` columns from `tracks`, `albums`, `artists`.

---

## 3. Implementation Sequence

### M3.1 — Database Schema & Indexer Foundation (Completed)
1. **Updated `backend/app/models/catalog.py`** with `search_vector` columns and index definitions (`'simple'` PostgreSQL FTS config; track documents include both `track_artists` Weight `B` and `album_artists` Weight `C`).
2. **Created `backend/alembic/versions/0002_search_vectors.py`** with schema changes, SQL backfill, and clean `downgrade()`.
3. **Created `backend/app/modules/search/indexer.py`**:
   - Implemented `recompute_artists_search_vectors`, `recompute_albums_search_vectors`, `recompute_tracks_search_vectors`, plus cascade helpers (`sync_after_artist_change`, `sync_after_album_change`, `sync_after_track_change`, `sync_after_genre_change`).
   - All functions accept `AsyncSession` and run inside the caller's transaction.
4. **Created `backend/scripts/reindex_search.py`** CLI script and **updated `backend/scripts/seed.py`** to invoke the indexer within the seed transaction.

### M3.2 — Backend Search Module & API (Completed)
5. **Created `backend/app/modules/search/query.py`**:
   - Unicode NFKC normalization, whitespace collapse, token extraction (`[^\W_]+`), 10-token cap, safe `prefix_tsquery` builder (`tok1:* & tok2:*` using `'simple'` config—no English stemming), and `LIKE` wildcard escaping (`\`, `%`, `_`).
6. **Created `backend/app/modules/search/schemas.py`**:
   - `SearchType = Literal["all", "tracks", "albums", "artists"]`
   - `SearchResponse` containing `query`, `type`, `tracks: PaginatedResponse[TrackSummary]`, `albums: PaginatedResponse[AlbumSummary]`, `artists: PaginatedResponse[ArtistSummary]`.
7. **Created `backend/app/modules/search/repository.py`**:
   - `SearchRepository` with `search_tracks`, `search_albums`, `search_artists` implementing 4-tier ranking (Tier 4 Exact > Tier 3 Prefix > Tier 2 Metadata via `ts_filter` > Tier 1 General FTS via `ts_rank_cd`), reusing `album_has_published_track()` / `artist_has_published_track()`, `selectinload`, and `COUNT(*)` short-circuiting.
8. **Created `backend/app/modules/search/service.py` & `router.py`**:
   - `GET /api/v1/search` registered in `backend/app/api/v1/router.py`, reusing `map_track_summary`, `map_album_summary`, and `map_artist_summary` from `catalog/service.py`.

### M3.3 — Frontend Search UI (Completed)
9. **Created `frontend/src/shared/api/search.ts`**:
   - TypeScript types (`SearchType`, `ArtistSummary`, `PaginatedResponse<T>`, `SearchResponse`) and `useSearchQuery` hook (`["catalog", "search", { q, type, page, pageSize }]`, `keepPreviousData`).
10. **Created `frontend/src/features/search/ArtistCard.tsx` & `SearchPage.tsx`**:
    - Debounced search input (300ms) synced with `?q=&type=&page=`, category tabs (`All`, `Tracks`, `Albums`, `Artists`), loading skeletons, empty-query state, no-results & category-empty states, error/retry state, pagination controls, `"View all"` actions, and reuse of `TrackRow` + `AlbumCard` + `States`.
11. **Updated `frontend/src/app/routes.tsx` & `AppShell.tsx`**:
    - Wired `/search` to `<SearchPage />`.
    - Added mobile `<NavLink to="/search">` in `AppShell.tsx` mobile header while preserving `<PlayerBar />` and `<audio>` outside `<Outlet />`.

### M3.4 — Testing & Hardening (Completed)
12. **Backend regression & hardening (`tests/unit/test_search_query.py`, `tests/integration/test_search_indexer.py`, `tests/api/test_search.py`)**:
    - Added case-insensitivity, Unicode NFKC fullwidth/accented matching, and service-level empty-query short-circuit verification.
13. **Frontend component & E2E hardening (`src/features/search/SearchPage.test.tsx`, `e2e/search.spec.ts`)**:
    - Fixed `useSearchQuery` `placeholderData` to scope only to matching `(q, type)` pagination transitions; added `ArrowRight`/`ArrowLeft`/`Home`/`End` keyboard tab navigation.
    - Added Vitest tests for unmount debounce cleanup, stale/in-flight handling, clear during in-flight request, and keyboard tabs.
    - Created dedicated `frontend/e2e/search.spec.ts` covering real backend search, category tabs, debounce, Back/Forward, error/retry, `SEARCH -> PLAY -> ALBUM -> SEARCH -> ARTIST` audio DOM continuity, `375px`/`768px`/`1280px` responsive checks, and keyboard accessibility.
    - Verified `.github/workflows/ci.yml` runs `npx playwright test` against `postgres:16-alpine`, discovering both `player.spec.ts` and `search.spec.ts`.

### M3.5 — Documentation & Release Preparation (Completed)
14. **Documentation & Release Artifacts:**
    - Updated `README.md` with architecture, search, persistent playback, local setup, database/seed/reindex CLI, testing, and deployment guidance.
    - Finalized `docs/m3-architecture.md`, `docs/m3-implementation-plan.md`, and `docs/implementation-roadmap.md` to match the implemented code.
    - Created `docs/api/search.md` and `docs/releases/m3.md`.
15. **Release Verification (2026-12-09 — Local Environment: Python 3.13.1, PostgreSQL 16.15, Node.js v22.19.0, Playwright 1.65.2):**
    - Fresh-install PostgreSQL 16.15 verification (`alembic upgrade head`, `alembic check`, `scripts.generate_demo_audio`, `scripts.seed`, `scripts.reindex_search`).
    - Full regression suites, security/hygiene audit, and `git diff --check`.
    - **Scope Boundaries:** M3.1–M3.5 implemented & verified locally; `pg_trgm` typo tolerance and M4–M8 remain deferred; remote GitHub Actions CI is not triggered until commit/push approval.

---

## 4. Risks & Mitigations

| Risk | Impact | Mitigation |
|---|---|---|
| **Missed indexer call on future writes (M6)** | Stale search results after admin edits | Centralize cascade helpers in `search/indexer.py`; document required hook in M6 admin service; provide `scripts/reindex_search.py` backfill. |
| **PostgreSQL `to_tsquery` syntax errors on special chars** | `500` error on queries like `foo:bar`, `a & (b` | Strip all non-word chars via `re.findall(r"[^\W_]+", ...)` before building `tok:*` query; unit test adversarial payloads. |
| **Multi-word prefix queries with stop words or hyphens** | `"lo-fi"` or `"a"` behaving unexpectedly | `'simple'` config has no stop-word removal; `"lo-fi"` splits to `["lo", "fi"]` → `"lo:* & fi:*"` matching `lo-fi` tokens. |
| **Concurrent catalog updates causing stale `search_vector`** | Temporary index/data mismatch | Single-statement `UPDATE ... FROM (...)` inside the mutating transaction locks target rows and reads current-tx state; test concurrent updates in Pytest. |
| **Mobile users unable to reach `/search`** | Poor mobile UX | Add `/search` link to `AppShell.tsx` mobile header. |

---

## 5. Test Strategy

### 5.1 Backend Tests (Pytest + PostgreSQL `tuneflow_test`)
- **Migration test (`test_migrations.py`):** Update `upgrade("head")` → `downgrade("base")` → `upgrade("head")` to verify `0002_search_vectors` columns and indexes cleanly apply and roll back.
- **Query parser unit tests:** Normalization, whitespace, Unicode, >10 tokens truncation, punctuation-only → empty, `LIKE` wildcard escaping (`%`, `_`, `\`), SQL injection payloads (`'; DROP TABLE tracks; --`, `1' OR '1'='1`).
- **Transactional indexer integration tests:**
  - Track title update immediately reflected in search.
  - Album title update immediately reflected in both album and child track search.
  - Artist name update immediately reflected in artist, album, and track search.
  - Genre name update immediately refreshes all associated tracks while leaving unassociated tracks unchanged.
  - `track_artists` / `album_artists` / `track_genres` link add/remove immediately reflected.
  - Transaction rollback leaves `search_vector` unchanged.
  - Concurrent updates (two async sessions updating different tracks/artists) both reflect accurately without deadlock or lost updates.
- **API tests (`GET /api/v1/search`):**
  - Exact match ranks above prefix match, which ranks above FTS body/credit match.
  - Prefix matching (`"harb"` matches `"Harbor Lights"`, `"mir"` matches `"Mira Solis"`).
  - Track match via artist name, album title, and genre name.
  - Draft/archived tracks and draft-only artists/albums excluded.
  - Empty/whitespace/punctuation queries return `200` with empty lists.
  - Invalid params (`q` > 100 chars, `page=0`, `page_size=51`, `type=invalid`) return `422`.
  - Pagination (`page`, `page_size`, `total`) accuracy across `type=all` and single-category `type`.

### 5.2 Frontend Tests (Vitest + Playwright)
- **Vitest (`SearchPage.test.tsx`):**
  - Debounced input (300ms) updates URL `?q=` and triggers fetch once.
  - Hydrates input and fires query from initial URL `?q=mira&type=tracks&page=2`.
  - Renders initial empty-query state, loading skeletons, categorized results, no-results state, and error/retry state.
  - Tab switching (`All` / `Tracks` / `Albums` / `Artists`) and pagination controls update URL and query.
- **Playwright E2E (`e2e/search.spec.ts`):**
  - Real browser search against seeded FastAPI + Postgres: search `"Mira"`, verify Artist/Album/Track results, click Play on a track, verify `<audio>` plays, navigate to `/album/:id` or `/artist/:id` from results, and verify `<audio>` continues playing uninterrupted.

---

## 6. Measurable Acceptance Criteria

1. **Exact & Prefix Ranking:** `GET /api/v1/search?q=<exact_title>` returns the exact-matching track/album/artist at index `0` of its category; prefix queries (`len >= 2`) return matching published entities.
2. **Draft/Archived Exclusion:** Zero `draft` or `archived` tracks (and zero artists/albums with 0 published tracks) appear in any search response.
3. **Transactional Synchronization:** Updating a track title, album title, artist name, genre name, or `track_artists`/`album_artists`/`track_genres` link inside a committed transaction is reflected in `GET /api/v1/search` on the very next request with zero manual reindexing.
4. **Concurrency Safety:** Concurrent catalog updates across separate sessions complete without deadlocks or lost `search_vector` updates.
5. **Input Safety:** Empty/whitespace/punctuation-only queries return `200 OK` with `total: 0`; SQL-injection and malformed `tsquery` payloads never cause `500` errors; invalid query params return `422` using the standard error envelope.
6. **Pagination:** `page` and `page_size` (`1..50`) return non-overlapping slices and accurate `total` counts.
7. **Frontend States & URL Sync:** `/search` syncs `q`, `type`, and `page` with the URL (300ms debounce), renders loading, empty-query, no-results, error/retry, and categorized result states, and links to `/album/:albumId` and `/artist/:artistId`.
8. **Playback Regression:** Playing a track from `/search` and navigating to `/album/:id` or `/artist/:id` preserves the single `<audio>` element and uninterrupted playback; all existing M0–M2 CI checks (`ruff`, `mypy`, `pytest`, `tsc`, `eslint`, `vitest`, `playwright`) pass.
