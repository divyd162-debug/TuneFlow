# TuneFlow

A full-stack, modular-monolith music streaming platform built with React, TypeScript, Vite, FastAPI, PostgreSQL, and Cloudflare R2.

> **Current Status:** Milestone **M0 (Foundation & CI Baseline)**

---

## Planning & Architecture Docs
- [TuneFlow Technical Blueprint](docs/TuneFlow_Technical_Blueprint.md)
- [Architecture Review](docs/architecture-review.md)
- [Architecture Decisions](docs/architecture-decisions.md)
- [Implementation Roadmap](docs/implementation-roadmap.md)
- [Risk Register](docs/risk-register.md)

---

## Local Development Setup (M0)

### Prerequisites
- Python 3.12+ (tested on 3.13)
- Node.js 22+ & npm
- Docker & Docker Compose
- FFmpeg & FFprobe (development-only, for generating synthetic demo MP3s; FastAPI has zero runtime dependency on FFmpeg):
  - macOS: `brew install ffmpeg`
  - Ubuntu/Debian: `sudo apt-get install ffmpeg`
  - Verify: `ffmpeg -version && ffprobe -version`

### 1. Environment Configuration
```bash
cp .env.example .env
```

### 2. Start PostgreSQL
```bash
docker compose up -d
```
*(Maps host port `5433` -> container port `5432` by default to avoid conflicts with an existing local PostgreSQL on `5432`. Inter-container Docker services connect to `postgres:5432`.)*

### 3. Backend Setup & Run
```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
uvicorn app.main:app --reload --port 8000
```

Health checks:
- `GET http://localhost:8000/api/v1/health/live`
- `GET http://localhost:8000/api/v1/health/ready`

### 4. Frontend Setup & Run
```bash
cd frontend
npm install
npm run dev
```
Open `http://localhost:5173`.

---

## Verification Commands

### Backend
```bash
cd backend
ruff check .
ruff format --check .
mypy app
pytest
```

### Frontend
```bash
cd frontend
npm run typecheck
npm run lint
npm test
npm run build
```

### Real-Browser E2E Tests (Playwright)
Ensure PostgreSQL is running, FFmpeg/FFprobe are installed (`brew install ffmpeg` on macOS or `sudo apt-get install -y ffmpeg` on Ubuntu/Debian), and Chromium is installed:
```bash
# 1. Prepare backend database & synthetic demo MP3s
cd backend
alembic upgrade head
python -m scripts.generate_demo_audio
python -m scripts.seed

# 2. Install Playwright Chromium and run E2E tests
cd ../frontend
npx playwright install chromium
npm run test:e2e

# 3. Open the Playwright HTML report (if generated)
npx playwright show-report
```
