# TuneFlow — Milestone M1 Implementation Plan

**Milestone:** M1 — Database Schema & Music Catalog  
**Phase:** Planning & Inspection (No M1 Code Written Yet)  
**Status:** Ready for Approval  
**References:**
- [architecture-review.md](file:///Users/divyadesai/Desktop/TuneFlow/docs/architecture-review.md)
- [architecture-decisions.md](file:///Users/divyadesai/Desktop/TuneFlow/docs/architecture-decisions.md)
- [implementation-roadmap.md](file:///Users/divyadesai/Desktop/TuneFlow/docs/implementation-roadmap.md)
- [risk-register.md](file:///Users/divyadesai/Desktop/TuneFlow/docs/risk-register.md)

---

## 0. M0 Inspection & Issues Affecting M1

After inspecting the completed M0 repository (`3d807bd`), the following M0 details must be addressed cleanly when implementing M1 (without breaking any M0 functionality):

1. **Alembic Model Discovery (`backend/alembic/env.py`):** Currently imports only `Base` from `app.core.database`. M1 must import `app.models` inside `alembic/env.py` so Alembic detects all 9 M1 tables.
2. **Deterministic Constraint Naming (`backend/app/core/database.py`):** `Base(DeclarativeBase)` currently has no `MetaData(naming_convention=...)`. Adding standard `pk_`, `fk_`, `uq_`, `ix_`, and `ck_` naming conventions before the first migration ensures deterministic Alembic upgrades and downgrades.
3. **Settings Cache & Test DB Isolation (`backend/app/core/config.py` / `tests/conftest.py`):** `get_settings()` uses `@lru_cache(maxsize=1)` and `engine` is instantiated at import time. M1 integration tests must clear/override settings or use a dedicated test engine/transaction rollback fixture so tests do not mutate seeded dev data in `tuneflow` (`localhost:5433` locally, `localhost:5432/tuneflow_test` in CI).
4. **Artwork Keys Before M2/M6 Media Delivery:** `artists.image_key`, `albums.cover_key`, and `tracks.artwork_key` exist in the M1 schema, but the media streaming/signed-URL subsystem is built in M2/M6. M1 schemas should return `cover_url: None` / `image_url: None` (or `null`) and the frontend must render clean fallback artwork icons rather than broken links.

---

## 1. Database Entity Relationships & SQLAlchemy Models

M1 creates SQLAlchemy 2.0 typed models (`Mapped[...]`, `mapped_column(...)`) for the **9 core foundation/catalog tables** (using `UUID` PKs and UTC `TIMESTAMPTZ` timestamps):

1. **`users`** (`backend/app/models/user.py`):
   - `id` (UUID PK), `email` (`VARCHAR(255)`, `UNIQUE`, lowercased), `password_hash` (`TEXT`), `display_name` (`VARCHAR(100)`), `role` (`VARCHAR(20)`, default `'listener'`, `CHECK (role IN ('listener', 'admin'))`), `is_active` (`BOOLEAN`, default `true`), `created_at`, `updated_at`.
2. **`sessions`** (`backend/app/models/session.py`):
   - `id` (UUID PK), `user_id` (UUID FK -> `users.id` `ON DELETE CASCADE`), `token_hash` (`CHAR(64)`, `UNIQUE`), `created_at`, `expires_at`, `last_seen_at`, `revoked_at` (`NULL`). Indexes on `user_id`, `expires_at`.
   - *(Note: `users` and `sessions` tables are created in M1 per the blueprint/roadmap, while auth endpoints remain M4.)*
3. **`artists`** (`backend/app/models/catalog.py`):
   - `id` (UUID PK), `name` (`VARCHAR(200)`), `bio` (`TEXT NULL`), `image_key` (`TEXT NULL`), `created_at`, `updated_at`. Index on `name`.
4. **`albums`** (`backend/app/models/catalog.py`):
   - `id` (UUID PK), `title` (`VARCHAR(200)`), `release_date` (`DATE NULL`), `cover_key` (`TEXT NULL`), `album_type` (`VARCHAR(20)`, default `'album'`, `CHECK (album_type IN ('album', 'single', 'ep'))`), `created_at`, `updated_at`. Index on `title`.
5. **`album_artists`** (`backend/app/models/catalog.py`):
   - Composite PK `(album_id, artist_id)`; FK `album_id -> albums.id ON DELETE CASCADE`; FK `artist_id -> artists.id ON DELETE RESTRICT`; `artist_order` (`INTEGER`, default `0`, `CHECK (artist_order >= 0)`); `credit_role` (`VARCHAR(30)`, default `'primary'`, `CHECK (credit_role IN ('primary', 'featured', 'compilation'))`). Index on `artist_id`.
6. **`tracks`** (`backend/app/models/catalog.py`):
   - `id` (UUID PK), `title` (`VARCHAR(200)`), `album_id` (UUID FK -> `albums.id ON DELETE RESTRICT`), `duration_ms` (`INTEGER NULL`), `track_number` (`INTEGER`, default `1`, `CHECK (track_number > 0)`), `disc_number` (`INTEGER`, default `1`, `CHECK (disc_number > 0)`), `audio_key` (`TEXT NULL`), `artwork_key` (`TEXT NULL`), `content_type` (`VARCHAR(100) NULL`), `size_bytes` (`BIGINT NULL`), `status` (`VARCHAR(20)`, default `'draft'`, `CHECK (status IN ('draft', 'published', 'archived'))`), `is_explicit` (`BOOLEAN`, default `false`), `license_name` (`VARCHAR(150) NULL`), `license_url` (`TEXT NULL`), `attribution` (`TEXT NULL`), `created_at`, `updated_at`. Indexes on `status`, `album_id`.
   - *(Note: `search_vector` `TSVECTOR` + GIN index are added in M3.)*
7. **`track_artists`** (`backend/app/models/catalog.py`):
   - Composite PK `(track_id, artist_id)`; FK `track_id -> tracks.id ON DELETE CASCADE`; FK `artist_id -> artists.id ON DELETE RESTRICT`; `artist_order` (`INTEGER`, default `0`, `CHECK (artist_order >= 0)`); `credit_role` (`VARCHAR(30)`, default `'primary'`, `CHECK (credit_role IN ('primary', 'featured', 'producer'))`). Index on `artist_id`.
8. **`genres`** (`backend/app/models/catalog.py`):
   - `id` (UUID PK), `name` (`VARCHAR(100)`, `UNIQUE`), `slug` (`VARCHAR(100)`, `UNIQUE`).
9. **`track_genres`** (`backend/app/models/catalog.py`):
   - Composite PK `(track_id, genre_id)`; FK `track_id -> tracks.id ON DELETE CASCADE`; FK `genre_id -> genres.id ON DELETE CASCADE`.

---

## 2. Alembic Initial Migration

- **File:** `backend/alembic/versions/0001_initial_catalog.py`
- Creates all 9 tables, PKs, FKs (`ON DELETE` rules), `UNIQUE` constraints, `CHECK` constraints, and indexes in dependency order (`users`, `sessions`, `artists`, `albums`, `album_artists`, `tracks`, `track_artists`, `genres`, `track_genres`).
- Implements a clean `downgrade()` dropping tables in reverse dependency order.
- Verified in tests by running `alembic upgrade head` and `alembic downgrade base` + `alembic upgrade head` against an empty PostgreSQL database.

---

## 3. `album_artists` & `track_artists` Relationships

- Both albums and tracks support **multiple ordered credited artists** (`ORDER BY artist_order ASC`) with explicit `credit_role` (`primary`, `featured`, `compilation`/`producer`).
- `albums` does **not** have a single `artist_id` column, preventing schema drift between a single column and `album_artists`.
- Catalog queries eager-load `album_artists -> artist` and `track_artists -> artist` using `selectinload` (avoiding N+1 queries and async lazy-load `MissingGreenlet` errors) and serialize ordered `artists: ArtistCredit[]` on every album and track DTO.

---

## 4. PostgreSQL Publication & License Constraints

Enforced at the database level on `tracks` (`ck_tracks_published_complete`) so SQL three-valued `NULL` (`UNKNOWN`) and whitespace-only strings cannot bypass publication rules:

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

---

## 5. Catalog Service & Repository Architecture

Following the modular monolith pattern under `backend/app/modules/catalog/`:
- **`repository.py`:** Async SQLAlchemy 2.0 queries strictly filtering `Track.status == "published"`. Parent `Album` and `Artist` queries **must** exclude albums/artists that have zero published tracks (`EXISTS` subquery on published tracks).
- **`service.py`:** Business logic for pagination clamping (`page >= 1`, `1 <= page_size <= 50`), DTO assembly, and raising `AppError(404, "not_found", ...)` when an entity does not exist or has no published content.
- **`schemas.py`:** Pydantic v2 response models (`PaginatedResponse[T]`, `ArtistCredit`, `GenreRead`, `TrackSummary`, `TrackDetail`, `AlbumSummary`, `AlbumDetail`, `ArtistSummary`, `ArtistDetail`, `HomeResponse`).
- **`router.py`:** Thin FastAPI routes mounted into `api_v1_router`.

---

## 6. Public Catalog REST APIs (`/api/v1`)

All list endpoints accept `page: int = 1` and `page_size: int = 20` (max `50`) and return `{ "items": [...], "page": 1, "page_size": 20, "total": N }`.

| Method | Endpoint | Behavior |
|---|---|---|
| `GET` | `/api/v1/home` | Featured published albums, recently added published tracks, and genres |
| `GET` | `/api/v1/tracks` | Paginated published tracks (optional `genre` slug filter) |
| `GET` | `/api/v1/tracks/{track_id}` | Published track detail (`404` if draft/archived/missing) |
| `GET` | `/api/v1/albums` | Paginated albums with >= 1 published track |
| `GET` | `/api/v1/albums/{album_id}` | Album detail + ordered published tracks (`disc_number`, `track_number`) |
| `GET` | `/api/v1/artists` | Paginated artists with >= 1 published track (via `track_artists` or `album_artists`) |
| `GET` | `/api/v1/artists/{artist_id}` | Artist detail + published albums & tracks |
| `GET` | `/api/v1/genres` | Ordered list of genres |

---

## 7. Deterministic, Idempotent Seed Data

- **File:** `backend/scripts/seed.py` (runnable via `python -m scripts.seed`).
- Uses deterministic UUIDs (`uuid5` namespace) and upsert/existence checks so running it multiple times produces the exact same catalog without duplicates.
- Seeds:
  - 4 original/synthetic demo artists (including a **collaborative multi-artist album** and a track with a **featured artist**).
  - 3–4 demo albums (`album`, `ep`, `single`) with 8–10 **published** tracks using valid CC0 / public-domain license metadata (`license_name`, `https://...` `license_url`, `attribution`, placeholder `audio_key`s, `duration_ms > 0`, `size_bytes > 0`).
  - **2 draft/archived tracks** (and 1 draft-only album/artist) so tests and manual inspection can verify draft exclusion!
  - Zero copyrighted commercial metadata or Spotify scraping.

---

## 8. Frontend Home, Album & Artist Pages

- **`shared/api/client.ts` & `shared/api/catalog.ts`:** Typed `fetch` wrapper reading `VITE_API_BASE_URL`, normalizing unified `ErrorResponse` payloads, and exposing TanStack Query hooks (`useHomeQuery`, `useAlbumQuery`, `useArtistQuery`).
- **`shared/ui/`:** Reusable `Skeleton`, `EmptyState`, and `ErrorState` (with Retry button) components.
- **`features/home/HomePage.tsx`:** Displays Featured Albums grid, Recent Tracks list, and Genres pills.
- **`features/catalog/AlbumPage.tsx` (`/album/:albumId`):** Displays album metadata, multi-artist credits (linked to `/artist/:id`), release date/type, and ordered tracklist with duration & license info.
- **`features/catalog/ArtistPage.tsx` (`/artist/:artistId`):** Displays artist bio, albums grid, and tracks list.
- **`app/routes.tsx`:** Adds `/album/:albumId` and `/artist/:artistId` routes inside `AppShell` (preserving the M0 player placeholder bar—no real audio player until M2).

---

## 9. Backend & Frontend Testing

### Backend (`backend/tests/`)
- **Migration tests (`integration/test_migrations.py`):** `alembic upgrade head` -> `downgrade base` -> `upgrade head` on clean test DB.
- **Constraint tests (`integration/test_catalog_constraints.py`):** `IntegrityError` when publishing a track with `NULL` or whitespace-only (`""`, `"   "`) `license_name`, `license_url`, `attribution`, `audio_key`, or `<= 0` `duration_ms`/`size_bytes`.
- **API & Service tests (`api/test_catalog.py`):**
  - `/home`, `/tracks`, `/albums`, `/artists`, `/genres` return published content only.
  - Draft/archived tracks, draft-only albums, and draft-only artists are excluded from lists and return `404` on detail routes.
  - Multi-artist credits (`album_artists` and `track_artists`) serialize in `artist_order`.
  - Pagination bounds (`page`, `page_size`) and `422` on invalid UUIDs.
  - Existing M0 `test_health.py` and `test_core.py` remain green.

### Frontend (`frontend/src/`)
- **Component tests:** Home, Album, and Artist views tested with mocked `catalog` API responses covering **loading skeleton**, **empty state**, **error + retry state**, and **success state** (including multi-artist links).

---

## 10. M1 Acceptance Criteria & Completion Conditions

1. `alembic upgrade head` succeeds from an empty PostgreSQL database.
2. PostgreSQL rejects `status = 'published'` rows with `NULL`, empty, whitespace-only, or `<= 0` required fields.
3. Multi-artist credits work at both album (`album_artists`) and track (`track_artists`) levels.
4. `python -m scripts.seed` is idempotent and populates published + draft/archived demo fixtures.
5. 100% of public catalog endpoints exclude draft/archived tracks and draft-only parent albums/artists.
6. Frontend Home, Album, and Artist pages render live API data with loading, empty, error/retry, and success states.
7. All M0 + M1 checks pass (`ruff format --check`, `ruff check`, `mypy app`, `pytest`, `tsc --noEmit`, `eslint .`, `vitest run`, `vite build`).

---

## 11. Proposed File Structure, Sequence, Dependencies & Risks

### Proposed Files
- **Backend:**
  - `backend/app/core/database.py` (add `MetaData` naming conventions)
  - `backend/alembic/env.py` (import `app.models`), `backend/alembic/versions/0001_initial_catalog.py`
  - `backend/app/models/{__init__,user,session,catalog}.py`
  - `backend/app/modules/catalog/{__init__,schemas,repository,service,router}.py`
  - `backend/app/api/v1/router.py` (mount `catalog_router`)
  - `backend/scripts/{__init__,seed}.py`
  - `backend/tests/conftest.py` (add DB session/test isolation fixtures), `backend/tests/integration/test_migrations.py`, `backend/tests/integration/test_catalog_constraints.py`, `backend/tests/api/test_catalog.py`
- **Frontend:**
  - `frontend/src/shared/api/{client,catalog}.ts`
  - `frontend/src/shared/ui/{Skeleton,ErrorState,EmptyState}.tsx`
  - `frontend/src/features/home/HomePage.tsx`
  - `frontend/src/features/catalog/{AlbumPage,ArtistPage,TrackRow,AlbumCard}.tsx`
  - `frontend/src/app/routes.tsx`
  - `frontend/src/features/home/HomePage.test.tsx`, `frontend/src/features/catalog/{AlbumPage,ArtistPage}.test.tsx`

### Implementation Sequence
1. Update `Base.metadata` naming conventions + create SQLAlchemy models (`users`, `sessions`, `catalog`).
2. Wire `alembic/env.py` -> generate & verify `0001_initial_catalog.py` -> write migration & DB constraint tests.
3. Implement `catalog` repository, service, Pydantic schemas, and routes -> write catalog API tests.
4. Implement deterministic `scripts/seed.py` -> run against `tuneflow-postgres` (`localhost:5433`).
5. Implement frontend API client, shared UI states, Home/Album/Artist pages, and routes -> write Vitest component tests.
6. Run full M0 + M1 verification suite and commit M1.

### Dependencies & Risks
- **Dependencies:** No new Python or npm packages are required for M1 (SQLAlchemy 2.0, Alembic, Pydantic, `psycopg`, TanStack Query, React Router, and Testing Library are already installed in M0).
- **Key Risks:**
  - *Async lazy-load errors (`MissingGreenlet`):* Mitigated by explicit `selectinload(...)` on `album_artists`, `track_artists`, and `track_genres`.
  - *Test DB colliding with seeded dev DB:* Mitigated by using a dedicated test database/schema or transactional rollback fixture in `conftest.py` (and clearing `get_settings` cache in test setup).
  - *Draft parent leakage:* Mitigated by `EXISTS` subqueries ensuring albums/artists with zero published tracks never appear in public responses.
