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
