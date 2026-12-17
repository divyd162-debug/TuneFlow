# TuneFlow

TuneFlow is a self-hosted, modular-monolith music streaming platform built with FastAPI, PostgreSQL 16, React, TypeScript, and Vite. It delivers license-cleared MP3 audio streaming over HTTP Byte-Range requests, continuous SPA playback across route changes, and PostgreSQL Full-Text Search with weighted relevance ranking and transactional index synchronization.

> **Current Status:** Milestones **M0–M4** (Foundation, Catalog Browse, Persistent Audio Playback, PostgreSQL Full-Text Search, and Authentication, Sessions & Security Controls), **M5.1** (Library, Playlist & Play-Event Schema/`0004`), and **M5.2** (Liked-Tracks Backend API) are implemented on `main` (`13e009e`). **M5.3–M5.6** (Playlists CRUD/Reordering, Playback Events/Recently Played, Frontend Library/Telemetry UI, and Library E2E) and **M6–M8** (Cloudflare R2 Admin Uploads, Hardening, and Deployment) remain planned on the roadmap.

---

## Table of Contents
- [Problem & Capabilities](#problem--capabilities)
- [Technology Stack](#technology-stack)
- [Architecture Overview](#architecture-overview)
- [Search Architecture](#search-architecture)
- [Persistent Playback Architecture](#persistent-playback-architecture)
- [Local Development Setup](#local-development-setup)
- [Database Migrations, Seeding & Reindexing](#database-migrations-seeding--reindexing)
- [Running & Testing](#running--testing)
- [API Documentation](#api-documentation)
- [Deployment Considerations](#deployment-considerations)
- [Documentation Index & Roadmap](#documentation-index--roadmap)

---

## Problem & Capabilities

Independent and license-cleared music catalogs need reliable browser audio seeking, strict publication metadata guarantees, and fast multi-entity search without operating separate search clusters or leaking unpublished drafts.

### Implemented Capabilities (M0–M5.2)
- **Catalog & Visibility Rules (M1):** Public browsing across Home, Artists, Albums, Tracks, and Genres (`GET /api/v1/home`, `/tracks`, `/albums`, `/artists`, `/genres`). Multi-artist credits (`album_artists`, `track_artists`) are ordered and serialized. PostgreSQL `CHECK` constraints enforce complete licensing (`license_name`, `license_url`, `attribution`) and audio metadata (`duration_ms`, `size_bytes`, `audio_key`) before publishing. Draft and archived tracks—and albums/artists with zero published tracks—never appear in public endpoints.
- **Persistent Audio & Byte-Range Streaming (M2):** Anonymous playback of published tracks via HMAC-signed capability URLs (`POST /api/v1/tracks/{track_id}/playback-url` + `GET`/`HEAD /api/v1/media/stream`) with strict `Origin` checks, rate limiting, path-traversal/symlink protection, and RFC 9110 `200`/`206`/`416` byte-range streaming.
- **PostgreSQL Full-Text Search (M3):** Weighted `TSVECTOR` + `GIN` search across published tracks, albums, and artists (`GET /api/v1/search`), transactional search-vector updates, and a responsive `/search` UI with 300ms debouncing, URL sync, category tabs, and pagination.
- **Authentication, Sessions & Security Controls (M4):** Argon2id password hashing (`max_concurrency=4`, thread-lifetime semaphore protection), canonical email validation (`0003_auth_constraints.py`), opaque 256-bit `HttpOnly` SHA-256 cookie sessions, signed context-bound Double-Submit CSRF (`GET /api/v1/auth/csrf`, `tuneflow_csrf`, `tuneflow_preauth_nonce`), strict `Origin`/`Referer` & exact-origin credentialed CORS, bounded IPv6-`/64`-aware rate limiting, server-side RBAC (`listener`/`admin` + `scripts/create_admin.py`), sensitive log redaction, `/login`, `/register`, `/account`, and separate-subdomain Playwright E2E coverage.
- **Library Foundation & Liked Tracks API (M5.1–M5.2):** Additive M5 schema & models via `0004_library_playlists_history.py` (`playlists`, `playlist_tracks`, `liked_tracks`, `play_events`), plus authenticated session-scoped liked-tracks endpoints (`GET /api/v1/me/liked-tracks`, `GET /api/v1/me/liked-tracks/ids`, idempotent `PUT`/`DELETE /api/v1/me/liked-tracks/{track_id}` with `Origin`/CSRF checks, published-track enforcement, stale-like `DELETE` cleanup, and `Cache-Control: private, no-store` response headers).

---

## Technology Stack

| Layer | Technology |
|---|---|
| **Backend** | Python 3.13 (`>=3.12`), FastAPI, SQLAlchemy 2.0 (async), Alembic, Pydantic v2 / pydantic-settings, psycopg 3 |
| **Database** | PostgreSQL 16 (relational constraints, `TSVECTOR`, `GIN`, functional `text_pattern_ops` B-tree indexes) |
| **Frontend** | React 19, TypeScript (`strict: true`), Vite 5, Tailwind CSS v4, React Router v7, TanStack Query v5, Zustand v5, Lucide icons |
| **Testing & Quality** | Pytest (`pytest-asyncio`, `httpx`), Ruff, Mypy (`strict`), Vitest + React Testing Library, ESLint, Playwright (Chromium) |
| **CI & Containers** | GitHub Actions (`backend`, `frontend`, `e2e`, `e2e-subdomain` jobs), Docker Compose (`postgres:16-alpine`) |

---

## Architecture Overview

TuneFlow uses a **Modular Monolith** backend paired with a single-page React application:

```text
TuneFlow/
├── backend/
│   ├── alembic/versions/       # 0001_initial_catalog.py .. 0004_library_playlists_history.py
│   ├── app/
│   │   ├── api/v1/             # health.py, router.py
│   │   ├── core/               # config.py, database.py, errors.py, logging.py, rate_limit.py, security.py
│   │   ├── models/             # catalog.py, library.py, playback.py, playlist.py, session.py, user.py
│   │   └── modules/
│   │       ├── auth/           # Session auth, CSRF, rate-limit, and RBAC dependencies/routes
│   │       ├── catalog/        # Public catalog browsing repository, service, schemas, router
│   │       ├── library/        # Authenticated liked-tracks repository, service, schemas, router
│   │       ├── media/          # MediaStorage protocol, LocalStorage adapter, range streaming
│   │       ├── playback/       # Signed playback URL issuance
│   │       ├── search/         # indexer.py, query.py, repository.py, service.py, schemas.py, router.py
│   │       └── users/          # /users/me profile read/update
│   ├── scripts/                # create_admin.py, generate_demo_audio.py, seed.py, reindex_search.py
│   └── tests/                  # unit/, integration/, api/
├── docs/                       # Blueprint, ADRs, roadmap, risk register, M3–M5 plans, release notes
└── frontend/
    ├── e2e/                    # auth.spec.ts, player.spec.ts, search.spec.ts, helpers/db_fixture.py
    └── src/
        ├── app/                # App.tsx, AppShell.tsx, routes.tsx, ErrorBoundary.tsx
        ├── features/           # auth/, home/, catalog/, player/, search/
        ├── shared/             # api/ (auth, catalog, client, playback, search), ui/, lib/
        └── stores/             # playerStore.ts (Zustand client player & queue state)
```

- **Backend Architecture:** Every domain module follows a `router -> service -> repository` separation over request-scoped `AsyncSession` instances. Errors adhere to `{ "error": { "code", "message", "request_id" } }`.
- **Frontend Architecture:** TanStack Query owns server state (auth, profile, catalog, search results); Zustand (`playerStore`) owns client playback and queue state (ADR-004).
- **Database Architecture:** Implemented tables across `0001`–`0004` include `artists`, `albums`, `album_artists`, `tracks`, `track_artists`, `genres`, `track_genres`, `users`, `sessions`, plus M5 tables `playlists`, `playlist_tracks`, `liked_tracks`, and `play_events`.

---

## Search Architecture

TuneFlow implements search directly inside PostgreSQL 16 without external search engines:

- **Entity-Scoped `TSVECTOR` & Indexes (`0002_search_vectors.py`):**
  - `artists.search_vector`, `albums.search_vector`, and `tracks.search_vector` (`NOT NULL`, default `''::tsvector`) indexed with `GIN` (`ix_*_search_vector`).
  - Functional B-tree indexes (`ix_artists_name_lower_prefix`, `ix_albums_title_lower_prefix`, `ix_tracks_title_lower_prefix`) on `lower(name|title)` using `text_pattern_ops`.
- **PostgreSQL `'simple'` Configuration:** Preserves proper nouns and artist names without English stemming; prefix `:*` handles inflections (e.g., `light:*` matches `Lights`).
- **Weighted Search Documents:**
  - **Artists:** Weight `A` `name`, Weight `D` `bio`.
  - **Albums:** Weight `A` `title`, Weight `B` `album_artists` -> `artists.name`.
  - **Tracks:** Weight `A` `title`, Weight `B` `track_artists` -> `artists.name`, Weight `C` `albums.title` + `album_artists` -> `artists.name`, Weight `D` `track_genres` -> `genres.name`.
- **Four-Level Relevance Ranking (`SearchRepository`):**
  1. **Tier 4 — Exact primary-field match:** `lower(primary) = :exact_lower`
  2. **Tier 3 — Primary-field prefix match:** `lower(primary) LIKE :prefix_like ESCAPE '\'`
  3. **Tier 2 — Related metadata FTS match:** `ts_filter(search_vector, ...) @@ to_tsquery('simple', :tsq)` excluding Weight `A` (`'{b,c,d}'` for tracks, `'{b}'` for albums)
  4. **Tier 1 — General FTS match:** `search_vector @@ to_tsquery('simple', :tsq)` ordered by `ts_rank_cd('{0.1, 0.2, 0.4, 1.0}', ...)` and deterministic tie-breakers.
- **Query Safety (`query.py`):** NFKC Unicode normalization, whitespace collapsing, `[^\W_]+` token extraction capped at `MAX_SEARCH_TOKENS = 10`, AND-combined prefix `tsquery` generation, LIKE wildcard (`\`, `%`, `_`) escaping, and short-circuiting of empty or punctuation-only queries.
- **Transactional Indexer (`indexer.py`):** Application-layer helpers (`recompute_*` and `sync_after_{artist,album,track,genre}_change`) run inside the caller's `AsyncSession` transaction (no DB triggers).
- **Frontend Experience (`/search`):** `SearchPage` provides 300ms debounced input, URL query synchronization (`?q=&type=&page=`), browser Back/Forward support, category tabs (`All`, `Tracks`, `Albums`, `Artists`) with keyboard arrow navigation, `ArtistCard`, reused `AlbumCard` and `TrackRow`, loading/empty/no-results/error-retry states, and responsive desktop + mobile navigation.

---

## Persistent Playback Architecture

`PlayerBar` and the single HTML `<audio>` element are mounted **once** in `frontend/src/app/AppShell.tsx` inside `<footer>`, **outside** React Router's `<Outlet />`. Navigating between `/`, `/search`, `/album/:albumId`, and `/artist/:artistId` swaps only `<Outlet />`, keeping `<audio>` mounted and playback uninterrupted across SPA navigation (full browser page reloads stop active DOM audio per browser lifecycle).

---

## Local Development Setup

### Prerequisites
- **Required:**
  - Python `>=3.12` (tested on `3.13.1`)
  - Node.js `22+` and `npm`
  - PostgreSQL `16` (via Docker & Docker Compose, or a local PostgreSQL 16 installation)
- **Optional / Development-Only Tools:**
  - **FFmpeg & FFprobe** (used only by `scripts.generate_demo_audio` and `scripts.seed` to synthesize and verify local demo MP3s; the FastAPI runtime has zero FFmpeg dependency):
    - macOS: `brew install ffmpeg`
    - Ubuntu/Debian: `sudo apt-get install -y ffmpeg`
    - Verify: `ffmpeg -version && ffprobe -version`
  - **Chromium (Playwright):** Required only for running real-browser E2E tests (`npx playwright install chromium`).
- **External Services (Current Scope M0–M5.2):** None required. Audio files are served from `LOCAL_MEDIA_ROOT`. (Cloudflare R2 is planned for M6.)

### 1. Environment Configuration
Copy `.env.example` to `.env` at the repository root and adjust values if needed (never commit `.env` or real secrets):
```bash
cp .env.example .env
```

Key variables defined in `.env.example` and `backend/app/core/config.py`:
- `APP_ENV` (`development` | `test` | `production`), `FRONTEND_ORIGIN` (`http://localhost:5173`), `TRUSTED_PROXY_IPS` (`127.0.0.1,::1`)
- `DATABASE_URL` (default Docker URL: `postgresql+psycopg://tuneflow:tuneflow_dev@localhost:5433/tuneflow`)
- `MEDIA_BACKEND` (`local`), `LOCAL_MEDIA_ROOT` (`./data/media`), `MEDIA_URL_TTL_SECONDS` (`600`), `MEDIA_SIGNING_SECRET` (optional ephemeral in `development`/`test`; **must be >= 32 bytes in `production`**), `PLAYBACK_RATE_LIMIT_PER_MINUTE` (`30`)
- `VITE_API_BASE_URL` (`http://localhost:8000/api/v1`)

### 2. Start PostgreSQL 16

**Option A — Docker Compose (recommended):**
```bash
docker compose up -d
```
*(Maps host port `5433` -> container `5432` to avoid colliding with a local PostgreSQL on `5432`.)*

**Option B — Local PostgreSQL 16 (Homebrew / Linux):**
Ensure PostgreSQL 16 is running, create dedicated `tuneflow` and `tuneflow_test` databases (or your configured role/database), and set `DATABASE_URL` in `.env` (or export `DATABASE_URL` per shell command) to match your local port/user.

### 3. Backend & Frontend Installation
```bash
# Backend
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"

# Frontend (from repo root)
cd ../frontend
npm ci
```

---

## Database Migrations, Seeding & Reindexing

Run all backend CLI commands from `backend/` with your `.venv` activated (and `DATABASE_URL` pointing to your target dev/test database):

```bash
cd backend

# 1. Apply migrations (0001–0004: catalog, search vectors, auth constraints, library/playlists/play_events)
alembic upgrade head

# 2. Verify SQLAlchemy metadata matches database schema
alembic check

# 3. Generate synthetic license-free demo MP3s under LOCAL_MEDIA_ROOT/demo/
python -m scripts.generate_demo_audio

# 4. Seed deterministic catalog data and populate search vectors
python -m scripts.seed

# 5. Rebuild all artist, album, and track search vectors idempotently (operator/recovery CLI)
python -m scripts.reindex_search
```

---

## Running & Testing

### Start Development Servers
```bash
# Terminal 1 — Backend API (runs 1 process under --reload; never combine --reload with --workers)
cd backend
.venv/bin/uvicorn app.main:app --reload --port 8000

# Non-reload single-worker mode (E2E / production-like per ADR-005):
# .venv/bin/uvicorn app.main:app --port 8000 --workers 1

# Terminal 2 — Frontend SPA
cd frontend
npm run dev
```
Open `http://localhost:5173` (and `http://localhost:5173/search`).

### Backend Verification
```bash
cd backend
.venv/bin/ruff check .
.venv/bin/ruff format --check .
.venv/bin/mypy app
DATABASE_URL="postgresql+psycopg://tuneflow:tuneflow_dev@localhost:5433/tuneflow_test" .venv/bin/pytest -q
```
*(Note: `backend/tests/conftest.py` enforces that `DATABASE_URL` ends with `_test`, such as `tuneflow_test`, to prevent tests from touching non-test databases.)*

### Frontend Verification
```bash
cd frontend
npm run typecheck
npm run lint
npm test
npm run build
```

### Playwright End-to-End Verification
Ensure `tuneflow_test` (or your test DB) is migrated and seeded with demo audio generated (`python -m scripts.generate_demo_audio && python -m scripts.seed`):
```bash
cd frontend
npx playwright install chromium

# Localhost playback & search specs (auto-starts backend & Vite dev server)
DATABASE_URL="postgresql+psycopg://tuneflow:tuneflow_dev@localhost:5433/tuneflow_test" \
E2E_DATABASE_URL="postgresql+psycopg://tuneflow:tuneflow_dev@localhost:5433/tuneflow_test" \
FRONTEND_ORIGIN="http://127.0.0.1:5173" \
PLAYBACK_RATE_LIMIT_PER_MINUTE="100" \
VITE_API_BASE_URL="http://127.0.0.1:8000/api/v1" \
PLAYWRIGHT_BASE_URL="http://127.0.0.1:5173" \
npx playwright test e2e/player.spec.ts e2e/search.spec.ts
```
*(The full suite including `e2e/auth.spec.ts` runs over same-site subdomains `http://app.tuneflow.test:5173` <-> `http://api.tuneflow.test:8000`, matching CI's `e2e-subdomain` job in `.github/workflows/ci.yml`.)*

---

## API Documentation

- **Search API Reference:** [docs/api/search.md](docs/api/search.md)
- **Interactive OpenAPI / Swagger UI (when backend is running):**
  - `http://localhost:8000/docs`
  - `http://localhost:8000/redoc`
  - `http://localhost:8000/openapi.json`
- **Health Endpoints:**
  - `GET /api/v1/health/live`
  - `GET /api/v1/health/ready`

---

## Deployment Considerations

- **Single-Worker Rate Limiting (ADR-005):** The in-memory `SlidingWindowRateLimiter` requires `--workers 1` on a single instance until Redis is introduced post-MVP.
- **`MEDIA_SIGNING_SECRET`:** In `APP_ENV=production`, startup fails fast unless `MEDIA_SIGNING_SECRET` is configured and at least 32 UTF-8 bytes long.
- **Reverse Proxy & CORS:** Configure `TRUSTED_PROXY_IPS` accurately for client IP extraction on forwarded requests, and set `FRONTEND_ORIGIN` to the deployed SPA origin (`CORS` exposes `Content-Range`, `Accept-Ranges`, and `Content-Length` for browser `<audio>` seeking).

---

## Documentation Index & Roadmap

- [Search API Reference](docs/api/search.md)
- [M3 Architecture Specification](docs/m3-architecture.md)
- [M3 Implementation Plan](docs/m3-implementation-plan.md)
- [M3 Release Preparation Notes](docs/releases/m3.md)
- [M4 Architecture Specification](docs/m4-architecture.md)
- [M4 Release Notes](docs/releases/m4.md)
- [M4.1 Argon2id 512 MiB Benchmark Report](docs/m4.1-benchmark-report.md)
- [M5 Architecture Specification](docs/m5-architecture.md)
- [M5 Implementation Plan](docs/m5-implementation-plan.md)
- [Implementation Roadmap (M0–M8)](docs/implementation-roadmap.md)
- [Architecture Decisions (ADRs)](docs/architecture-decisions.md)
- [Architecture Review](docs/architecture-review.md)
- [Risk Register](docs/risk-register.md)
- [Technical Blueprint](docs/TuneFlow_Technical_Blueprint.md)

### Future Roadmap
- **M5.3–M5.6 (Remaining M5 Scope — M5.1 & M5.2 Complete):** Playlists CRUD/reordering (`M5.3`), playback events & recently played (`M5.4`), Library/Playlist/History frontend UI & telemetry (`M5.5`), and M5 Playwright E2E verification (`M5.6`).
- **M6:** Cloudflare R2 Storage & Admin Media Upload Pipeline (`FFprobe`/`FFmpeg` + `Pillow`)
- **M7–M8:** Full-Suite Hardening & Production Deployment
