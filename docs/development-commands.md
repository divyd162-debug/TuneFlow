# TuneFlow — Development Commands Reference

A copy-paste-ready reference for setting up, running, testing, and troubleshooting TuneFlow locally. Every command, file path, script, port, service name, and environment variable in this guide is derived directly from the repository configuration (`docker-compose.yml`, `.env.example`, `backend/pyproject.toml`, `backend/alembic.ini`, `backend/scripts/`, `frontend/package.json`, `frontend/playwright.config.ts`, `frontend/vite.config.ts`, and `.github/workflows/ci.yml`).

> **Scope & Status:** Reflects TuneFlow at `13e009e346f59086961cae6c3b480eb9d46fc2f6` (**M0–M5.2** implemented). M5.3–M8 modules and scripts are not yet implemented.

---

## Table of Contents

1. [Purpose and Project Prerequisites](#1-purpose-and-project-prerequisites)
2. [Quick Start — Run TuneFlow Locally](#2-quick-start--run-tuneflow-locally)
3. [First-Time Setup](#3-first-time-setup)
4. [Environment Configuration](#4-environment-configuration)
5. [Database Commands](#5-database-commands)
6. [Backend Commands](#6-backend-commands)
7. [Frontend Commands](#7-frontend-commands)
8. [Demo Media and Seeding](#8-demo-media-and-seeding)
9. [Testing and Quality Checks](#9-testing-and-quality-checks)
10. [Playwright and E2E Commands](#10-playwright-and-e2e-commands)
11. [Troubleshooting](#11-troubleshooting)
12. [Shutdown and Cleanup](#12-shutdown-and-cleanup)
13. [Destructive Optional Operations](#13-destructive-optional-operations)
14. [Command Reference Summary](#14-command-reference-summary)

---

## 1. Purpose and Project Prerequisites

### Command Classification Legend
- **First-time setup:** Run once when initializing a machine or fresh clone.
- **Routine:** Normal day-to-day commands; safe and non-destructive.
- **Optional:** Needed only for specific workflows (demo audio generation, admin provisioning, browser E2E).
- **CI-only:** Configured specifically for GitHub Actions (`.github/workflows/ci.yml`), custom local hostnames, or Linux container packages.
- **Destructive:** Modifies or deletes database state/volumes or rewrites source files; requires explicit caution.

### Verified Versions & Stack Configuration

| Component | Repository Specification | Source |
|---|---|---|
| **Python** | `>=3.12` (CI & tested locally on `3.13`) | `backend/pyproject.toml`, `.github/workflows/ci.yml` |
| **Backend Package Manager** | `pip` + Python `venv` (`backend/.venv`) | `README.md`, `.github/workflows/ci.yml` |
| **Node.js & Package Manager** | Node.js `22` + `npm` (`package-lock.json`) | `.github/workflows/ci.yml`, `frontend/package.json` |
| **PostgreSQL** | `postgres:16-alpine` (Docker service `postgres`, container `tuneflow-postgres`) | `docker-compose.yml`, `.github/workflows/ci.yml` |
| **Default Dev Database** | `tuneflow` on host port `5433` (`tuneflow_pgdata` volume) | `docker-compose.yml`, `.env.example` |
| **Test Database** | Must end with `_test` (default `tuneflow_test` on port `5433` locally, `5432` in CI) | `backend/tests/conftest.py`, `.github/workflows/ci.yml` |
| **Backend Server** | FastAPI + Uvicorn on `http://localhost:8000` (single-worker MVP process) | `README.md`, `backend/app/main.py` |
| **Frontend Server** | Vite dev server / preview on `http://localhost:5173` | `frontend/vite.config.ts`, `frontend/package.json` |
| **Optional Media Tooling** | `ffmpeg` & `ffprobe` (fixture generation/verification only; not used at FastAPI runtime) | `backend/scripts/generate_demo_audio.py`, `backend/scripts/seed.py` |
| **Optional Browser E2E** | Playwright Chromium (`@playwright/test`) | `frontend/package.json`, `frontend/playwright.config.ts` |

### macOS Prerequisites Check *(First-time setup / Routine)*

Run from any directory to verify installed tooling before setup:

```bash
python3 --version
node --version
npm --version
docker --version
docker compose version
```

- **Docker Desktop (macOS):** Must be installed and running for `docker compose` PostgreSQL 16 commands.
- **Optional FFmpeg (macOS via Homebrew):** Required only if generating synthetic demo MP3s and running default verified seeding (`python -m scripts.generate_demo_audio` and `python -m scripts.seed`).

```bash
brew install ffmpeg
ffmpeg -version && ffprobe -version
```

---

## 2. Quick Start — Run TuneFlow Locally

Use three separate terminals after [First-Time Setup](#3-first-time-setup) is complete, starting inside your TuneFlow repository root. Start services in order: **Database -> Backend -> Frontend**. Keep all three running while using the app.

### Terminal 1 — Database *(Routine)*

- **Working directory:** Repository root
- **Prerequisites:** Docker Desktop running.
- **Safety:** Safe and non-destructive; uses the same bounded `pg_isready` check as [First-Time Setup §3 Step 2](#step-2--start-postgresql-16-and-create-test-database-first-time-setup). Do **not** start Terminal 2 until this check succeeds and PostgreSQL is accepting connections.

```bash
# Run from the TuneFlow repository root
docker compose up -d
(
  for _ in $(seq 1 20); do
    if docker compose exec -T postgres pg_isready -U tuneflow -d tuneflow >/dev/null 2>&1; then
      exit 0
    fi
    sleep 1
  done
  echo "Error: PostgreSQL did not become ready in time. Check logs: docker compose logs -n 50 postgres" >&2
  exit 1
) && docker compose ps && docker compose logs -n 20 postgres
```

- **Expected output:** Container `tuneflow-postgres` reports status `Up` and `(healthy)` on `0.0.0.0:5433->5432/tcp`.
- Leave PostgreSQL running in Docker (it runs detached in the background).

### Terminal 2 — Backend API *(Routine)*

- **Working directory:** `backend/` (from the repository root, run `cd backend`)
- **Prerequisites:** Database healthy, `.env` configured, `backend/.venv` installed, migrations applied (`alembic upgrade head`).
- **Safety:** Safe. Uvicorn uses one worker process by default when running with `--reload`, satisfying TuneFlow's single-worker requirement (`SlidingWindowRateLimiter` stores state in process memory per ADR-005). Do **not** combine `--reload` and `--workers 1` (they are mutually exclusive in Uvicorn).

```bash
# From the TuneFlow repository root:
cd backend
.venv/bin/alembic upgrade head
.venv/bin/uvicorn app.main:app --reload --port 8000
```

- **Backend URLs:**
  - API base: `http://localhost:8000/api/v1`
  - Liveness check: `GET http://localhost:8000/api/v1/health/live` -> `{"status":"ok"}`
  - Readiness check: `GET http://localhost:8000/api/v1/health/ready` -> `{"status":"ready","database":"ok"}`
  - OpenAPI docs: `http://localhost:8000/docs`, `http://localhost:8000/redoc`, `http://localhost:8000/openapi.json`
- Keep this terminal open while developing.

### Terminal 3 — Frontend SPA *(Routine)*

- **Working directory:** `frontend/` (from the repository root, run `cd frontend`)
- **Prerequisites:** `npm ci` completed; Backend API running on port `8000`.
- **Safety:** Safe and non-destructive.

```bash
# From the TuneFlow repository root:
cd frontend
npm run dev
```

- **Frontend URL:** `http://localhost:5173`
- **Backend connection:** `frontend/src/shared/api/client.ts` reads `import.meta.env.VITE_API_BASE_URL` and falls back to `http://localhost:8000/api/v1` with `credentials: "include"`. Keep `FRONTEND_ORIGIN` on the backend aligned with `http://localhost:5173` so CORS and `Origin` checks pass.
- Keep this terminal open while developing.

---

## 3. First-Time Setup

Run these commands once on a new machine or fresh clone, starting from your TuneFlow repository root.

### Step 1 — Create Environment File *(First-time setup)*

- **Working directory:** Repository root
- **Safety:** Safe if `.env` does not already exist.

```bash
# Run from the TuneFlow repository root
cp .env.example .env
```

Review `.env` and adjust values if needed (see [Environment Configuration](#4-environment-configuration)).

### Step 2 — Start PostgreSQL 16 and Create Test Database *(First-time setup)*

- **Working directory:** Repository root
- **Prerequisites:** Docker Desktop running.
- **Safety:** Safe; waits until PostgreSQL accepts connections before creating `tuneflow_test`, without modifying or deleting existing database data.

```bash
# Run from the TuneFlow repository root
docker compose up -d
(
  for _ in $(seq 1 20); do
    if docker compose exec -T postgres pg_isready -U tuneflow -d tuneflow >/dev/null 2>&1; then
      exit 0
    fi
    sleep 1
  done
  echo "Error: PostgreSQL did not become ready in time. Check logs: docker compose logs -n 50 postgres" >&2
  exit 1
) && docker compose exec -T postgres psql -U tuneflow -d tuneflow -c "CREATE DATABASE tuneflow_test;"
```

- **Note:** `docker-compose.yml` creates the `tuneflow` database automatically on first boot. Creating `tuneflow_test` prepares the dedicated `_test` database required by `pytest`. If `tuneflow_test` already exists, PostgreSQL returns `ERROR: database "tuneflow_test" already exists` without harming data.

### Step 3 — Create Backend Virtual Environment & Install Dependencies *(First-time setup)*

- **Working directory:** `backend/`
- **Prerequisites:** Python `>=3.12` (`python3 --version`).

```bash
# From the TuneFlow repository root:
cd backend
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
pip install -e ".[dev]"
```

- **Expected result:** Creates `backend/.venv` and installs FastAPI, SQLAlchemy, Alembic, psycopg, Argon2, plus dev tools (`pytest`, `pytest-asyncio`, `httpx`, `ruff`, `mypy`).

### Step 4 — Apply Database Migrations *(First-time setup)*

- **Working directory:** `backend/`

```bash
# Run from backend/
.venv/bin/alembic upgrade head
.venv/bin/alembic check
```

- **Expected output:** Migrations `0001` through `0004` apply cleanly and `alembic check` prints `No new upgrade operations detected.`

### Step 5 — Install Frontend Dependencies *(First-time setup)*

- **Working directory:** `frontend/` (from `backend/`, run `cd ../frontend`; from repository root, run `cd frontend`)
- **Prerequisites:** Node.js `22` and `npm`.

```bash
# From the TuneFlow repository root:
cd frontend
npm ci
```

- **Optional (Demo Audio & Seed Data):** See [Demo Media and Seeding](#8-demo-media-and-seeding) if you want playable demo tracks in your dev catalog.
- **Optional (Playwright Browser Binaries):** See [Playwright and E2E Commands](#10-playwright-and-e2e-commands) if running real-browser E2E tests.

---

## 4. Environment Configuration

- **Template:** `.env.example` at the repository root (`.env` and `.env.*` are gitignored in `.gitignore`).
- **How Backend Loads Env (`backend/app/core/config.py`):** `Settings` reads `env_file=(".env", "../.env")`, so running commands inside `backend/` automatically loads the repository-root `.env` file unless overridden by shell environment variables or a `backend/.env` file.
- **How Frontend Loads Env (`frontend/vite.config.ts`, `frontend/src/shared/api/client.ts`):** Vite reads `VITE_API_BASE_URL` from `frontend/.env*` or the shell environment, defaulting to `http://localhost:8000/api/v1` when unset (there is no separate `frontend/.env.example`).

### Key Variables to Configure (Reference `.env.example`)

| Variable | Default / Example Value | Requirement & Notes |
|---|---|---|
| `APP_ENV` | `development` | `development`, `test`, or `production`. `production` enforces strict secret/HTTPS checks. |
| `FRONTEND_ORIGIN` | `http://localhost:5173` | Must be an explicit `scheme://host[:port]` without `*`, `null`, or trailing slash (`https://` required in `production`). |
| `TRUSTED_PROXY_IPS` | `127.0.0.1,::1` | Comma-separated IPs allowed to forward client IP headers. |
| `POSTGRES_DB` / `POSTGRES_USER` / `POSTGRES_PASSWORD` / `POSTGRES_HOST_PORT` | `tuneflow` / `tuneflow` / `tuneflow_dev` (local placeholder) / `5433` | Used by `docker-compose.yml` and `.env.example` to initialize PostgreSQL and bind host port `5433` (replace password in shared/production environments). |
| `DATABASE_URL` | `postgresql+psycopg://tuneflow:tuneflow_dev@localhost:5433/tuneflow` | Matches `.env.example` and Docker Compose defaults; normalized automatically to `postgresql+psycopg://` if `postgresql://` is given. Tests require a `*_test` database name (`backend/tests/conftest.py`). |
| `MEDIA_BACKEND` | `local` | Local filesystem media adapter (`./data/media` via `LOCAL_MEDIA_ROOT`). |
| `LOCAL_MEDIA_ROOT` | `./data/media` | Relative paths resolve from the current working directory (`backend/data/media` when run inside `backend/`). Use an absolute path or consistent working directory across backend & seed scripts. |
| `MEDIA_SIGNING_SECRET` | *(unset in dev)* | **Required in `production` (`>= 32` UTF-8 bytes)**. In `development`/`test`, an ephemeral per-process secret is generated with a warning if left blank. |
| `CSRF_SECRET` | *(placeholder in `.env.example`)* | **Required in `production` (`>= 32` UTF-8 bytes, non-placeholder)**. In `development`/`test`, ephemeral per-process secret is generated if unset/placeholder. |
| `RATE_LIMIT_KEY_SECRET` | *(placeholder in `.env.example`)* | **Required in `production` (`>= 32` UTF-8 bytes, must differ from `CSRF_SECRET`)**. Ephemeral in `development`/`test` if unset/placeholder. |
| `SESSION_COOKIE_SECURE` | `false` | `false` for local HTTP `localhost`; `Settings` forces `true` in `production`. |
| `VITE_API_BASE_URL` | `http://localhost:8000/api/v1` | Backend API base URL used by Vite/frontend fetches (`client.ts`). |

> **Security note:** Never commit `.env` files, database passwords, signing secrets, or session tokens. To generate strong local/production secrets without exposing values in git:
> ```bash
> python3 -c "import secrets; print(secrets.token_urlsafe(32))"
> ```

---

## 5. Database Commands

### Container Lifecycle & Inspection *(Routine)*

- **Working directory:** Repository root
- **Service / Container:** Service `postgres`, container `tuneflow-postgres` (`postgres:16-alpine`)

```bash
# Run from repository root
# Start PostgreSQL container in background (safe, keeps existing tuneflow_pgdata volume)
docker compose up -d

# Check container status and healthcheck state
docker compose ps

# Follow recent PostgreSQL logs
docker compose logs -n 50 -f postgres

# Stop PostgreSQL container safely WITHOUT deleting database data
docker compose stop postgres
```

- **`docker compose stop` / `docker compose down` vs `docker compose down -v`:**
  - `docker compose stop` or `docker compose down` stops/removes containers while **preserving** the `tuneflow_pgdata` volume.
  - `docker compose down -v` deletes the `tuneflow_pgdata` volume permanently (see [Destructive Optional Operations](#13-destructive-optional-operations)).

### Inspect PostgreSQL Readiness & Version *(Routine)*

- **Working directory:** Repository root

```bash
# Run from repository root
docker compose exec -T postgres pg_isready -U tuneflow -d tuneflow
docker compose exec -T postgres psql -U tuneflow -d tuneflow -c "SELECT version();"
```

### Alembic Migration Commands *(Routine unless noted)*

- **Working directory:** `backend/`
- **Prerequisites:** PostgreSQL running and `DATABASE_URL` pointing to target DB (reads `.env` / `../.env` by default).

```bash
# Run from backend/
# Apply all pending migrations up to head (currently 0004_library_playlists_history.py) [Routine]
.venv/bin/alembic upgrade head

# Show current applied Alembic revision [Routine]
.venv/bin/alembic current

# Show full linear migration history (0001 -> 0002 -> 0003 -> 0004) [Routine]
.venv/bin/alembic history --verbose

# Verify SQLAlchemy models (app.models) match the live database schema [Routine]
.venv/bin/alembic check
```

- **Expected `alembic current` output:** `0004 (head)`
- **Expected `alembic check` output:** `No new upgrade operations detected.`

#### Creating or Downgrading Migrations *(Destructive / Development-Authoring Only)*

> **WARNING — Development Only:** Creating a migration modifies `backend/alembic/versions/` and requires architectural review to preserve linear numbering (`0004 -> 0005`), zero `app.*` imports in migration files, and complete `downgrade()` support. Do **not** run during normal usage or M5.2 review.

```bash
# [Development Authoring Only — run from backend/; requires architectural review]
.venv/bin/alembic revision -m "describe_schema_change"
```

> **WARNING — Destructive:** `alembic downgrade` executes DDL `DROP` statements and **permanently destroys data** in the reverted tables/columns. Never run against a database containing data you need without a backup.

```bash
# [Destructive — run from backend/; reverts one revision and drops its tables/constraints]
.venv/bin/alembic downgrade -1
```

---

## 6. Backend Commands

All backend commands below run from `backend/` using `.venv/bin/...` (or with `source .venv/bin/activate`).

### Start Development Server *(Routine)*

- **Working directory:** `backend/`
- **Prerequisites:** PostgreSQL running, `alembic upgrade head` applied.

```bash
# Run from backend/ (interactive development with auto-reload; runs 1 process by default)
.venv/bin/uvicorn app.main:app --reload --port 8000
```

- **Single-worker MVP rule (ADR-005):** Uvicorn with `--reload` runs one worker process by default, which satisfies TuneFlow's single-worker requirement for in-memory rate limiting (`SlidingWindowRateLimiter`) and Argon2 concurrency controls. Do **not** pass `--workers` alongside `--reload`.
- **Without `--reload` (production/E2E mode):** When running without auto-reload (such as Playwright E2E or staging), explicitly enforce a single worker process:

```bash
# Run from backend/ (non-reload single-worker server)
.venv/bin/uvicorn app.main:app --port 8000 --workers 1
```

### Verify Health Endpoints *(Routine)*

- **Working directory:** Any directory (while backend is running on port `8000`)

```bash
curl -fsS http://localhost:8000/api/v1/health/live
curl -fsS http://localhost:8000/api/v1/health/ready
```

- **Expected outputs:** `{"status":"ok"}` and `{"status":"ready","database":"ok"}` (returns HTTP `503` if PostgreSQL is unreachable).

### Provision or Promote an Admin Account *(Optional)*

- **Working directory:** `backend/`
- **Prerequisites:** Database migrated (`alembic upgrade head`). Interactive prompt reads password securely without shell history exposure (`getpass`).

```bash
# Run from backend/
# Create a new admin user (prompts interactively for password)
.venv/bin/python -m scripts.create_admin --email admin@example.com --display-name "TuneFlow Admin"

# Promote an existing registered user to role="admin" without changing password
.venv/bin/python -m scripts.create_admin --email existing@example.com --promote-existing
```

---

## 7. Frontend Commands

All frontend commands run from `frontend/` (`package.json` scripts).

### Install Dependencies *(First-time setup / Routine clean install)*

```bash
# Run from frontend/
npm ci
```

### Start Vite Development Server *(Routine)*

```bash
# Run from frontend/
npm run dev
```

- Runs `vite` on `http://localhost:5173` (hot module replacement enabled, reads `VITE_API_BASE_URL` or defaults to `http://localhost:8000/api/v1`).

### Typecheck, Lint, and Build *(Routine)*

```bash
# Run from frontend/
# TypeScript strict check (tsc --noEmit) [Routine]
npm run typecheck

# ESLint across frontend/ [Routine]
npm run lint

# Typecheck + production Vite bundle into frontend/dist/ [Routine]
npm run build
```

### Preview Production Build *(Optional / Routine)*

```bash
# Run from frontend/
npm run preview
```

- **Development server (`npm run dev`) vs. Production preview (`npm run preview`):**
  - `npm run dev` compiles modules on demand with Vite HMR for active code editing.
  - `npm run preview` serves the already-built static production bundle from `frontend/dist/` (requires `npm run build` first), matching CI E2E behavior without HMR. Both use port `5173` (`frontend/vite.config.ts`).

---

## 8. Demo Media and Seeding

All seeding and media scripts live in `backend/scripts/` and run from `backend/` using `.venv/bin/python`.

### Generate Synthetic Demo Audio *(Optional / First-time dev media setup)*

- **Working directory:** `backend/`
- **Prerequisites:** `ffmpeg` and `ffprobe` installed (`brew install ffmpeg` on macOS).
- **Safety:** Safe; writes deterministic tone MP3s (`demo/*.mp3`) under `LOCAL_MEDIA_ROOT` (default `./data/media` -> `backend/data/media/`).

```bash
# Run from backend/
.venv/bin/python -m scripts.generate_demo_audio
```

- **Expected output:** Prints `Generated demo/<name>.mp3: <ms> ms, <bytes> bytes` for 9 demo MP3 files.

### Seed Deterministic Demo Catalog *(Routine / Idempotent)*

- **Working directory:** `backend/`
- **Prerequisites:** Migrations applied (`alembic upgrade head`) and demo MP3 files present in `LOCAL_MEDIA_ROOT` (`generate_demo_audio` already run, because `seed_catalog(..., verify_media=True)` verifies audio files via `ffprobe` by default).
- **Safety:** Idempotent (`ON CONFLICT DO NOTHING` / updates search vectors cleanly).

```bash
# Run from backend/
.venv/bin/python -m scripts.seed
```

- **Note:** To ensure backend serving and seeding share the exact same media directory regardless of working directory, set an absolute `LOCAL_MEDIA_ROOT` in `.env` or run both from `backend/`.

### Rebuild Full-Text Search Vectors *(Optional / Operator recovery)*

- **Working directory:** `backend/`
- **Prerequisites:** Database migrated.
- **Safety:** Safe and idempotent; recomputes `search_vector` columns in batches of `500` across `artists`, `albums`, and `tracks`.

```bash
# Run from backend/
.venv/bin/python -m scripts.reindex_search
```

---

## 9. Testing and Quality Checks

### Backend Lint, Formatting, and Type Checks *(Routine / Destructive format noted)*

- **Working directory:** `backend/`

```bash
# Run from backend/
# Lint check (does not modify files) [Routine]
.venv/bin/ruff check .

# Format check (does not modify files) [Routine]
.venv/bin/ruff format --check .

# Auto-format backend files IN PLACE [Destructive — modifies files]
.venv/bin/ruff format .

# Strict static type checking [Routine]
.venv/bin/mypy app
```

- **Expected outputs:**
  - `ruff check .` -> `All checks passed!`
  - `ruff format --check .` -> `<N> files already formatted`
  - `mypy app` -> `Success: no issues found in <N> source files`

### Backend Pytest Suite *(Routine)*

- **Working directory:** `backend/`
- **Prerequisites:**
  - A running PostgreSQL server (use `postgres:16-alpine` via `docker compose up -d` on port `5433` for PostgreSQL 16 compatibility; CI runs `postgres:16-alpine` on port `5432`).
  - `DATABASE_URL` **must** end with `_test` (e.g., `tuneflow_test`); `backend/tests/conftest.py` refuses to run against non-test databases such as `tuneflow`.
  - **Safety warning:** `db_engine` in `backend/tests/conftest.py` runs `Base.metadata.drop_all` and `create_all` on the configured `_test` database for test isolation. Never point `DATABASE_URL` at any database containing data you want to keep.

```bash
# Run from backend/ against Docker PG16 tuneflow_test
# Run the entire backend suite (unit + integration + API) [Routine]
DATABASE_URL="postgresql+psycopg://tuneflow:tuneflow_dev@localhost:5433/tuneflow_test" .venv/bin/pytest

# Verbose output [Routine]
DATABASE_URL="postgresql+psycopg://tuneflow:tuneflow_dev@localhost:5433/tuneflow_test" .venv/bin/pytest -v

# Quiet summary [Routine]
DATABASE_URL="postgresql+psycopg://tuneflow:tuneflow_dev@localhost:5433/tuneflow_test" .venv/bin/pytest -q

# List collected test node IDs without executing them [Routine]
.venv/bin/pytest --collect-only -q
```

*(If running against a non-Docker local PostgreSQL instance on port `5432`, set `DATABASE_URL` to that local `_test` database and note the local PostgreSQL server version—only `docker compose` / CI `postgres:16-alpine` validates PostgreSQL 16.)*

#### Run Specific TuneFlow Module Tests *(Routine)*

Run from `backend/` with `DATABASE_URL` pointing to your `_test` database (Docker PG16 example shown):

```bash
# Run from backend/
# Authentication & user profile
DATABASE_URL="postgresql+psycopg://tuneflow:tuneflow_dev@localhost:5433/tuneflow_test" .venv/bin/pytest tests/api/test_auth_and_users.py tests/api/test_csrf_origin_cors.py tests/api/test_security_auth_controls.py -v

# Catalog & Full-Text Search
DATABASE_URL="postgresql+psycopg://tuneflow:tuneflow_dev@localhost:5433/tuneflow_test" .venv/bin/pytest tests/api/test_catalog.py tests/api/test_search.py tests/integration/test_search_indexer.py -v

# Library liked tracks (M5.2)
DATABASE_URL="postgresql+psycopg://tuneflow:tuneflow_dev@localhost:5433/tuneflow_test" .venv/bin/pytest tests/api/test_library_likes.py -v

# Playback URLs & HTTP Byte-Range media streaming
DATABASE_URL="postgresql+psycopg://tuneflow:tuneflow_dev@localhost:5433/tuneflow_test" .venv/bin/pytest tests/api/test_playback_url.py tests/api/test_media_range.py -v

# Database migrations & M5 schema constraints
DATABASE_URL="postgresql+psycopg://tuneflow:tuneflow_dev@localhost:5433/tuneflow_test" .venv/bin/pytest tests/integration/test_migrations.py tests/integration/test_m5_schema_constraints.py -v

# Unit tests only (no DB connection needed for pure unit tests)
.venv/bin/pytest tests/unit/ -v

# Single specific test by node ID
DATABASE_URL="postgresql+psycopg://tuneflow:tuneflow_dev@localhost:5433/tuneflow_test" .venv/bin/pytest tests/api/test_library_likes.py::test_liked_tracks_auth_csrf_origin_and_cache_headers -v
```

### Frontend Vitest Suite *(Routine)*

- **Working directory:** `frontend/`

```bash
# Run from frontend/
# Run all Vitest unit and component tests [Routine]
npm test

# Run a single Vitest test file [Routine]
npm test -- src/features/player/PlayerBar.test.tsx

# Run tests matching a test name pattern [Routine]
npm test -- -t "renders playback controls"
```

---

## 10. Playwright and E2E Commands

Playwright config lives in `frontend/playwright.config.ts` and tests live in `frontend/e2e/` (`auth.spec.ts`, `player.spec.ts`, `search.spec.ts`).

### Browser Installation *(First-time setup / Optional)*

- **Working directory:** `frontend/`

```bash
# Run from frontend/
# Install Chromium for local macOS/Windows/Linux
npx playwright install chromium

# Install Chromium + OS dependencies (used in Ubuntu CI) [CI-only / Linux]
npx playwright install --with-deps chromium
```

### Prepare Backend Test Database & Demo Audio for E2E *(Routine before E2E)*

- **Working directory:** `backend/`
- **Prerequisites:** PostgreSQL `tuneflow_test` running, FFmpeg installed (`brew install ffmpeg`).
- **Note:** `frontend/playwright.config.ts` uses `http://127.0.0.1:8000` / `5173` automatically when `CI` and `PLAYWRIGHT_SKIP_WEBSERVER` are unset, unless an existing server is already listening (`reuseExistingServer: true`). Stop any dev server pointed at the non-test `tuneflow` DB first, or run against `tuneflow_test`.

```bash
# Run from backend/
DATABASE_URL="postgresql+psycopg://tuneflow:tuneflow_dev@localhost:5433/tuneflow_test" .venv/bin/alembic upgrade head
.venv/bin/python -m scripts.generate_demo_audio
DATABASE_URL="postgresql+psycopg://tuneflow:tuneflow_dev@localhost:5433/tuneflow_test" .venv/bin/python -m scripts.seed
```

### Run Local Standard Playwright Specs (`player` & `search`) *(Optional)*

- **Working directory:** `frontend/`
- **Prerequisites:** `tuneflow_test` migrated/seeded, demo audio generated under `LOCAL_MEDIA_ROOT` matching what the backend uses (`backend/data/media` when `playwright.config.ts` starts `.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1` from `backend/`), and `PLAYBACK_RATE_LIMIT_PER_MINUTE` high enough (CI sets `100`).
- **Build vs. Dev Env Note:** `frontend/src/shared/api/client.ts` reads `import.meta.env.VITE_API_BASE_URL` (defaulting to `http://localhost:8000/api/v1` when unset). Passing `VITE_API_BASE_URL="http://127.0.0.1:8000/api/v1"` below feeds Vite when Playwright auto-starts `npm run dev`; if instead serving a built preview bundle as CI's `e2e` job does, supply `VITE_API_BASE_URL` to `npm run build` **before** running `vite preview` + `PLAYWRIGHT_SKIP_WEBSERVER=1`.

```bash
# Run from frontend/
# Run player and search E2E specs against auto-started local servers
DATABASE_URL="postgresql+psycopg://tuneflow:tuneflow_dev@localhost:5433/tuneflow_test" \
E2E_DATABASE_URL="postgresql+psycopg://tuneflow:tuneflow_dev@localhost:5433/tuneflow_test" \
FRONTEND_ORIGIN="http://127.0.0.1:5173" \
PLAYBACK_RATE_LIMIT_PER_MINUTE="100" \
VITE_API_BASE_URL="http://127.0.0.1:8000/api/v1" \
PLAYWRIGHT_BASE_URL="http://127.0.0.1:5173" \
npx playwright test e2e/player.spec.ts e2e/search.spec.ts
```

- **Production-bundle parity (`vite preview`, matching CI `e2e` job):**

```bash
# Terminal 1 (from backend/)
APP_ENV="test" \
DATABASE_URL="postgresql+psycopg://tuneflow:tuneflow_dev@localhost:5433/tuneflow_test" \
FRONTEND_ORIGIN="http://127.0.0.1:5173" \
PLAYBACK_RATE_LIMIT_PER_MINUTE="100" \
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1

# Terminal 2 (from frontend/ — VITE_API_BASE_URL baked in at build time)
VITE_API_BASE_URL="http://127.0.0.1:8000/api/v1" npm run build
npx vite preview --host 127.0.0.1 --port 5173 --strictPort

# Terminal 3 (from frontend/)
PLAYWRIGHT_SKIP_WEBSERVER=1 PLAYWRIGHT_BASE_URL="http://127.0.0.1:5173" npx playwright test e2e/player.spec.ts e2e/search.spec.ts
```

- **Run a single Playwright spec or test:**

```bash
# Run from frontend/
npx playwright test e2e/player.spec.ts -g "user-triggered playback"
```

### Separate-Subdomain Auth & Playback E2E Suite *(CI-only / Advanced local setup)*

`frontend/e2e/auth.spec.ts` exercises cross-subdomain cookies (`app.tuneflow.test:5173` <-> `api.tuneflow.test:8000`) and spawns `frontend/e2e/helpers/db_fixture.py`. It mirrors `.github/workflows/ci.yml` (`e2e-subdomain`) and requires:
1. `/etc/hosts` mapping `127.0.0.1 app.tuneflow.test api.tuneflow.test app.localhost api.localhost` (Node `dns.lookup` in `auth.spec.ts` requires OS DNS resolution; Chromium alone uses `--host-resolver-rules` in `playwright.config.ts`).
2. `tuneflow_test` migrated, demo audio generated under `backend/data/media`, and catalog seeded (see [Prepare Backend Test Database & Demo Audio for E2E](#prepare-backend-test-database--demo-audio-for-e2e-routine-before-e2e)).
3. Dedicated Backend, Frontend preview, and Playwright terminals with matching subdomain origins and CI E2E rate-limit overrides:

#### Subdomain Terminal 1 — Backend API *(CI-only / Advanced E2E)*
- **Working directory:** `backend/`
- **Note:** Runs without `--reload` and with `--workers 1`; sets `FRONTEND_ORIGIN`, `DATABASE_URL` (`tuneflow_test`), and CI rate-limit overrides before starting Uvicorn.

```bash
# Run from backend/
APP_ENV="test" \
DATABASE_URL="postgresql+psycopg://tuneflow:tuneflow_dev@localhost:5433/tuneflow_test" \
FRONTEND_ORIGIN="http://app.tuneflow.test:5173" \
PLAYBACK_RATE_LIMIT_PER_MINUTE="100" \
AUTH_LOGIN_IP_RATE_LIMIT="40" \
AUTH_REGISTER_IP_RATE_LIMIT="40" \
AUTH_LOGOUT_IP_RATE_LIMIT="40" \
AUTH_CSRF_IP_RATE_LIMIT="120" \
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1
```

#### Subdomain Terminal 2 — Frontend Build & Preview *(CI-only / Advanced E2E)*
- **Working directory:** `frontend/`
- **Build-time env note:** Vite embeds `VITE_API_BASE_URL` into static assets **during `npm run build`**, not when running `vite preview`. Supplying `VITE_API_BASE_URL` only to `vite preview` will not alter an already-built bundle.

```bash
# Run from frontend/
VITE_API_BASE_URL="http://api.tuneflow.test:8000/api/v1" npm run build
npx vite preview --host 127.0.0.1 --port 5173 --strictPort
```

#### Subdomain Terminal 3 — Playwright Runner *(CI-only / Advanced E2E)*
- **Working directory:** `frontend/`
- **Prerequisites:** Both servers above healthy (`/api/v1/health/ready` on `api.tuneflow.test:8000`, SPA on `app.tuneflow.test:5173`), `/etc/hosts` configured, and `E2E_PYTHON_BIN` resolved (`backend/.venv/bin/python` is auto-detected if present).

```bash
# Run from frontend/
PLAYWRIGHT_SKIP_WEBSERVER=1 \
E2E_DATABASE_URL="postgresql+psycopg://tuneflow:tuneflow_dev@localhost:5433/tuneflow_test" \
PLAYWRIGHT_BASE_URL="http://app.tuneflow.test:5173" \
PLAYWRIGHT_API_BASE_URL="http://api.tuneflow.test:8000/api/v1" \
npx playwright test
```

### Viewing Playwright Reports and Failure Artifacts *(Optional)*

- **HTML report (`frontend/playwright-report`):** Generated when `CI` is set (per `frontend/playwright.config.ts`). Open with:

```bash
# Run from frontend/
npx playwright show-report
```

- **Failure artifacts (`frontend/test-results/`):** On failure, Playwright preserves traces (`trace: "on-first-retry"`), screenshots (`only-on-failure`), and videos (`retain-on-failure`) in `frontend/test-results/`. Inspect trace archives with:

```bash
# Run from frontend/
npx playwright show-trace test-results/<test-folder>/trace.zip
```

---

## 11. Troubleshooting

Always run non-destructive diagnostics before changing state.

### 1. Check Tool Versions & Occupied Ports *(Diagnostic)*

```bash
python3 --version
node --version
docker --version
lsof -i :5432 -i :5433 -i :8000 -i :5173
```

- **Port conflicts:** TuneFlow's Docker PostgreSQL binds `5433` specifically to avoid a local Homebrew PostgreSQL on `5432`. If `5433`, `8000`, or `5173` is already occupied, stop the conflicting process or adjust `POSTGRES_HOST_PORT` / server ports cleanly.

### 2. Docker Daemon Not Running / Database Not Ready *(Diagnostic)*

```bash
# Run from repository root
docker info
docker compose ps
docker compose logs -n 50 postgres
```

- If `Cannot connect to the Docker daemon`, start Docker Desktop first, then run `docker compose up -d`.
- If `psql` or backend raises `Connection refused` on `5433`, verify `docker compose ps` shows `tuneflow-postgres` healthy and confirm `DATABASE_URL` port (`5433` for Docker vs `5432` for local Postgres) matches the running PostgreSQL instance.

### 3. Check Health Endpoints & Backend Logs *(Diagnostic)*

```bash
curl -i http://localhost:8000/api/v1/health/live
curl -i http://localhost:8000/api/v1/health/ready
```

- Watch Uvicorn logs directly in Terminal 2 (`uvicorn` terminal). If `/health/ready` returns `503 service_unavailable`, PostgreSQL is unreachable or `DATABASE_URL` credentials/port are misconfigured.

### 4. Missing Environment Variables or Secret Errors *(Diagnostic)*

- Inspect `.env` keys without printing secret values:
```bash
# Run from repository root
grep -E '^[A-Z0-9_]+=' .env | cut -d= -f1
```
- Confirm `APP_ENV`, `DATABASE_URL`, `FRONTEND_ORIGIN`, `LOCAL_MEDIA_ROOT`, and `VITE_API_BASE_URL` are set properly. Remember `APP_ENV=production` refuses startup unless `MEDIA_SIGNING_SECRET`, `CSRF_SECRET`, and `RATE_LIMIT_KEY_SECRET` are non-placeholder `>= 32`-byte secrets with `RATE_LIMIT_KEY_SECRET != CSRF_SECRET`.

### 5. Frontend API URL / CORS / Origin Errors *(Diagnostic)*

- Verify `FRONTEND_ORIGIN` in `.env` matches the exact browser origin (`http://localhost:5173`, no trailing slash).
- Remember `localhost` and `127.0.0.1` are **different** origins (`FRONTEND_ORIGIN=http://localhost:5173` rejects requests from `http://127.0.0.1:5173` with `403 origin_not_allowed` / CORS failure).
- Verify `VITE_API_BASE_URL` points to `http://localhost:8000/api/v1` (or restart `npm run dev` after changing Vite env vars).

### 6. Missing Demo Audio or FFmpeg *(Diagnostic)*

```bash
# Run from repository root
ffmpeg -version && ffprobe -version
ls -la backend/data/media/demo/
```

- If `scripts.seed` fails verifying MP3 files, install FFmpeg (`brew install ffmpeg`) and run `.venv/bin/python -m scripts.generate_demo_audio` from `backend/` using the same `LOCAL_MEDIA_ROOT` as the backend server.

### 7. Alembic Migration Drift *(Diagnostic)*

```bash
# Run from backend/
.venv/bin/alembic current
.venv/bin/alembic check
```

- If `current` is behind `0004 (head)`, run `.venv/bin/alembic upgrade head`.
- Note: Running `pytest` against `tuneflow_test` drops `alembic_version` and calls `Base.metadata.create_all` (`backend/tests/conftest.py`), so keep your dev DB (`tuneflow`) separate from your `_test` DB (`tuneflow_test`).

### 8. Playwright Browser Not Installed *(Diagnostic)*

- If `npx playwright test` complains `Executable doesn't exist`, install Chromium:
```bash
# Run from frontend/
npx playwright install chromium
```

### 9. Safely Reinstalling Dependencies *(Optional recovery)*

```bash
# Backend (non-destructive to DB/data; run from backend/)
.venv/bin/pip install --force-reinstall -e ".[dev]"

# Frontend (clean install from package-lock.json; run from frontend/)
npm ci
```

---

## 12. Shutdown and Cleanup

Use these safe commands when ending a work session:

1. **Terminal 3 (Frontend):** Press `Ctrl+C` to stop Vite.
2. **Terminal 2 (Backend):** Press `Ctrl+C` to stop Uvicorn.
3. **Terminal 1 (Database):** Stop the PostgreSQL container while keeping your database volume intact:

```bash
# Run from repository root
docker compose stop postgres
```

*(Alternatively, `docker compose down` removes the container and network while still preserving the named `tuneflow_pgdata` volume.)*

---

## 13. Destructive Optional Operations

> **DESTRUCTIVE — READ BEFORE RUNNING:** The commands below **permanently delete database data, Docker volumes, local media files, or modify source files**. Back up any important data (`pg_dump`) before running them. Never run these as routine troubleshooting steps.

### Reset Docker PostgreSQL Volume Completely *(Destructive)*

Removes `tuneflow-postgres`, its network, and deletes the **`tuneflow_pgdata` volume** (destroying all databases, users, playlists, likes, and catalog rows inside the Docker volume):

```bash
# Run from repository root
docker compose down -v
docker compose up -d
```

After recreating the volume, wait until PostgreSQL is ready, re-create `tuneflow_test`, re-apply migrations, and re-seed:

```bash
# Run from repository root
(
  for _ in $(seq 1 20); do
    if docker compose exec -T postgres pg_isready -U tuneflow -d tuneflow >/dev/null 2>&1; then
      exit 0
    fi
    sleep 1
  done
  echo "Error: PostgreSQL did not become ready in time. Check logs: docker compose logs -n 50 postgres" >&2
  exit 1
) && docker compose exec -T postgres psql -U tuneflow -d tuneflow -c "CREATE DATABASE tuneflow_test;"

cd backend
.venv/bin/alembic upgrade head
.venv/bin/python -m scripts.generate_demo_audio
.venv/bin/python -m scripts.seed
```

### Drop & Re-create Schema on `tuneflow_test` *(Destructive — Test DB Only)*

Clears all tables in the `_test` database (for example, to verify `alembic upgrade head` from an empty database after `pytest` replaced `alembic_version` via `create_all`):

```bash
# Run from repository root
docker compose exec -T postgres psql -U tuneflow -d tuneflow_test -c "DROP SCHEMA public CASCADE; CREATE SCHEMA public;"
cd backend
DATABASE_URL="postgresql+psycopg://tuneflow:tuneflow_dev@localhost:5433/tuneflow_test" .venv/bin/alembic upgrade head
```

### Downgrade Alembic Migrations *(Destructive)*

Drops tables/constraints created by the reverted migration(s), destroying data stored in those tables:

```bash
# Run from backend/
.venv/bin/alembic downgrade -1
```

### Auto-Format Backend Files In Place *(Destructive to Working Tree)*

Modifies Python files in `backend/` directly:

```bash
# Run from backend/
.venv/bin/ruff format .
```

---

## 14. Command Reference Summary

| Task | Directory | Command | Type |
|---|---|---|---|
| Copy env template | Repo root | `cp .env.example .env` | First-time setup |
| Start PostgreSQL 16 | Repo root | `docker compose up -d` | Routine |
| Check DB status/logs | Repo root | `docker compose ps && docker compose logs -n 50 postgres` | Routine |
| Stop DB (keep data) | Repo root | `docker compose stop postgres` | Routine |
| Apply migrations | `backend/` | `.venv/bin/alembic upgrade head` | Routine |
| Check revision & drift | `backend/` | `.venv/bin/alembic current && .venv/bin/alembic check` | Routine |
| Generate demo MP3s | `backend/` | `.venv/bin/python -m scripts.generate_demo_audio` | Optional (`ffmpeg`) |
| Seed demo catalog | `backend/` | `.venv/bin/python -m scripts.seed` | Optional / Routine |
| Reindex search vectors | `backend/` | `.venv/bin/python -m scripts.reindex_search` | Optional |
| Create/promote admin | `backend/` | `.venv/bin/python -m scripts.create_admin --email <email> [--promote-existing]` | Optional |
| Start FastAPI API (dev reload) | `backend/` | `.venv/bin/uvicorn app.main:app --reload --port 8000` | Routine |
| Start FastAPI API (no reload) | `backend/` | `.venv/bin/uvicorn app.main:app --port 8000 --workers 1` | Optional / E2E |
| Backend lint/format check | `backend/` | `.venv/bin/ruff check . && .venv/bin/ruff format --check .` | Routine |
| Backend strict typecheck | `backend/` | `.venv/bin/mypy app` | Routine |
| Backend tests (PG16) | `backend/` | `DATABASE_URL="postgresql+psycopg://tuneflow:tuneflow_dev@localhost:5433/tuneflow_test" .venv/bin/pytest` | Routine |
| Install frontend deps | `frontend/` | `npm ci` | First-time setup |
| Start Vite dev server | `frontend/` | `npm run dev` | Routine |
| Frontend check & build | `frontend/` | `npm run typecheck && npm run lint && npm test && npm run build` | Routine |
| Preview prod bundle | `frontend/` | `npm run preview` | Optional |
| Install Playwright browser | `frontend/` | `npx playwright install chromium` | Optional |
| Run local E2E specs | `frontend/` | `npx playwright test e2e/player.spec.ts e2e/search.spec.ts` | Optional |
| Full subdomain E2E | `frontend/` | `PLAYWRIGHT_SKIP_WEBSERVER=1 ... npx playwright test` | CI-only / Advanced |
| Reset Docker DB volume | Repo root | `docker compose down -v` | Destructive |

---

### Local Verification Note
Every command above was verified against the live repository files (`docker-compose.yml`, `.env.example`, `backend/pyproject.toml`, `backend/alembic.ini`, `backend/app/core/config.py`, `backend/scripts/`, `frontend/package.json`, `frontend/vite.config.ts`, `frontend/playwright.config.ts`, and `.github/workflows/ci.yml`). Commands depending on a running Docker Compose container (`docker compose up -d` / port `5433`) and `/etc/hosts` CI subdomain topology (`e2e-subdomain`) were derived directly from repository/CI configs and were not executed against a local Docker container in this documentation-only step.
