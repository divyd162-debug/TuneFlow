# TuneFlow — Architecture Decisions & Technology Evaluation

**Phase:** Historical Planning Baseline *(ADRs executed across M0–M5.2; see [implementation-roadmap.md](implementation-roadmap.md) for current milestone status)*  
**Status:** Historical Record *(Approved at Planning; amended by M4/M5 specs where noted)*  
**Source of Truth:** [TuneFlow_Technical_Blueprint.md](TuneFlow_Technical_Blueprint.md)

---

## 1. Purpose of This Document

This document evaluates every technology in the proposed TuneFlow stack, records key Architecture Decision Records (ADRs), explains trade-offs in plain language, and assesses the project's portfolio strength for both **Software Engineering** and **AI/ML** roles.

---

## 2. Technology Stack Evaluation

Each proposed technology is evaluated as **Appropriate**, **Unnecessarily Complex**, **Outdated**, or **Better Alternative Available**, along with the reasoning.

### 2.1 Frontend Stack

| Technology | Verdict | Plain-Language Explanation & Reasoning |
|---|---|---|
| **React 19 / 18 + TypeScript (Strict)** | **Appropriate** | React is the industry standard for interactive single-page applications (SPAs). TypeScript in `strict` mode catches data-shape mismatches (for example, missing track fields) before code runs in the browser. |
| **Vite** | **Appropriate** | Fast local development server and clean static production build (`dist/`). Unlike Next.js, Vite does not force a Node.js server into production—an important advantage when your backend is already Python/FastAPI and your audio player must stay mounted continuously across page changes. |
| **Tailwind CSS** | **Appropriate** | Utility-first CSS speeds up building a custom, responsive music player layout without fighting rigid CSS overrides or writing thousands of lines of custom stylesheets. |
| **shadcn/ui** | **Appropriate** | Not a heavy third-party dependency—it copies accessible, unstyled-by-default UI primitives (built on Radix UI) directly into your repo. You get full control over TuneFlow's visual identity, keyboard accessibility, and modals/sliders. |
| **React Router (v6/v7 library mode)** | **Appropriate** | Standard client-side routing. Keeps the root App Shell (and the `<audio>` element) mounted while swapping page views (`/`, `/search`, `/album/:id`). |
| **Zustand** | **Appropriate** | A minimal global state library. Ideal for **client/player state** (current track, queue, play/pause, volume, shuffle, repeat) that needs to be read by both the bottom player bar and track rows without prop drilling. |
| **TanStack Query** | **Appropriate** | Manages **server state** (fetching albums, tracks, search results, playlists, caching, retries, and invalidating stale lists after a user likes a track). Prevents manually writing `useEffect` + `isLoading` boilerplate. |

> [!NOTE]
> **Alternative considered (Next.js):** Next.js adds Server-Side Rendering (SSR) and a Node.js runtime. For TuneFlow, SSR adds complexity (splitting auth cookies between Next.js and FastAPI, complicating persistent `<audio>` layout state) for little MVP gain. Stick with **Vite + React SPA**.

### 2.2 Backend Stack

| Technology | Verdict | Plain-Language Explanation & Reasoning |
|---|---|---|
| **Python (3.12+)** | **Appropriate** | Clean syntax, strong typing support, and a huge ecosystem—especially valuable if TuneFlow later adds AI/ML recommendations or audio analysis in Phase 2. |
| **FastAPI** | **Appropriate** | High-performance Python web framework with automatic OpenAPI docs, dependency injection (great for auth/DB sessions), and native async support. |
| **SQLAlchemy 2.0** | **Appropriate** | Mature ORM with explicit `2.0` typed queries. Supports both synchronous and asynchronous database drivers. **Recommendation:** Use **async SQLAlchemy** with `psycopg` (v3 async) so database queries do not block FastAPI's event loop. |
| **Alembic** | **Appropriate** | Standard migration tool for SQLAlchemy. Tracks every database schema change in version control so any developer or CI runner can build the exact same database from scratch. |
| **Pydantic v2** | **Appropriate** | Validates incoming JSON requests and formats outgoing JSON responses automatically, ensuring invalid data never reaches your business logic. |

### 2.3 Database & Search

| Technology | Verdict | Plain-Language Explanation & Reasoning |
|---|---|---|
| **PostgreSQL (16+)** | **Appropriate** | Rock-solid relational database. Essential for enforcing strict rules at the database level (unique emails, unique playlist positions, foreign keys) and supporting built-in **Full-Text Search (`tsvector` + GIN indexes)** without needing Elasticsearch. |

### 2.4 Audio Storage & Streaming

| Technology | Verdict | Plain-Language Explanation & Reasoning |
|---|---|---|
| **Cloudflare R2 (S3-compatible)** | **Appropriate** | Object storage designed for large binary files (MP3 audio and artwork). **Key cost advantage:** R2 charges **$0 for egress (bandwidth)**, unlike AWS S3, and includes a generous free tier (10 GB storage, 10M reads/month). |
| **S3-Compatible API (`boto3`)** | **Appropriate (with async caveat)** | `boto3` is the standard S3 SDK, but it is **synchronous**. Generating a presigned URL is pure local math (fast, safe), whereas network calls like `head_object`, ranged/streamed `get_object` (for signature pre-check and bounded local staging), and `delete_object` (including cleanup of rejected uploads) must be wrapped in `asyncio.to_thread()` so they do not freeze the FastAPI server. |
| **HTTP Range Requests (`206 Partial Content`)** | **Appropriate** | Allows the browser to request small byte chunks (e.g., `bytes=0-65535` or jumping to `bytes=2500000-` when seeking) instead of downloading the whole song before playing. |
| **Browser HTML `<audio>` API** | **Appropriate** | Built into every browser, natively issues HTTP Range requests, handles buffering, and pairs with the Media Session API for OS lock-screen controls. Using **MP3 (`audio/mpeg`)** for the MVP avoids custom WebAudio/MSE/HLS complexity; AAC/M4A can be added later after cross-browser codec and container verification. |

### 2.5 Infrastructure & Testing

| Technology | Verdict | Plain-Language Explanation & Reasoning |
|---|---|---|
| **Docker & Docker Compose** | **Appropriate** | Ensures every developer runs the exact same PostgreSQL version locally and packages the backend cleanly for deployment. |
| **GitHub Actions** | **Appropriate** | Automates linting, type-checking, unit/integration tests, and production builds on every push/PR. |
| **Pytest** | **Appropriate** | Standard Python testing framework for unit, integration, and FastAPI API tests (`httpx.AsyncClient`). |
| **Vitest + React Testing Library** | **Appropriate** | Native to Vite; fast unit/component testing for Zustand player logic and React UI states. |
| **Playwright** | **Appropriate** | Real-browser End-to-End (E2E) testing to verify critical flows (login, search, audio seeking, playlist reordering). |

### 2.6 Architecture Style

| Choice | Verdict | Plain-Language Explanation & Reasoning |
|---|---|---|
| **Modular Monolith** | **Appropriate** | One deployable backend organized into clean domain modules (`auth`, `catalog`, `playback`, `media`, etc.). Gives you clean separation of concerns without the network latency, distributed debugging, and operational overhead of microservices. |

---

## 3. Key Architecture Decision Records (ADRs)

### ADR-001: Modular Monolith Over Microservices
- **Decision:** Build one FastAPI application split into strict domain modules (`auth`, `catalog`, `search`, `playlists`, `library`, `playback`, `media`, `admin`).
- **Why:** A single developer or small team gains zero benefit from splitting a music catalog and playlist service across separate network servers. A modular monolith shares one database transaction boundary (critical for playlist reordering and upload completion) and deploys as one container.

### ADR-002: Object Storage + Direct-to-Storage Media Delivery
- **Decision:** Never store audio bytes in PostgreSQL, and never proxy production audio bytes through FastAPI.
- **Why:** Storing MP3s in PostgreSQL bloats database backups and slows queries. Proxying audio through FastAPI ties up Python web workers on long-lived byte streams. Instead, FastAPI authorizes the request and issues a short-lived signed URL; the browser streams directly from Cloudflare R2. In local development, a `LocalStorage` adapter streams byte ranges directly from disk in chunks.

### ADR-003: Opaque Server-Side Sessions + Context-Bound CSRF Protection
- **Decision:** Store a 256-bit random token in an `HttpOnly` cookie and only its SHA-256 hash in PostgreSQL `sessions`. Protect unsafe methods (`POST`, `PUT`, `PATCH`, `DELETE`) using:
  - **Authenticated requests:** **Signed Context-Bound Double-Submit CSRF Tokens** (`tuneflow_csrf` cookie + `X-CSRF-Token` header via `CsrfService`, HMAC-SHA256-bound to the active `session_id`; supersedes the initial synchronizer-token phrasing).
  - **Pre-authentication requests (`/auth/login`, `/auth/register`):** A short-lived, `HttpOnly`, `Secure` (prod), `SameSite=Lax`, `Path=/`, **host-only** pre-auth nonce cookie paired with an **HMAC-SHA256 protected CSRF token** bound to that nonce and expiration timestamp. Upon login/register, the pre-auth nonce is cleared and the CSRF context rotates to the new session-bound token.
  - **All unsafe methods:** Paired with **strict `Origin`/`Referer` validation**.
  - **Public Playback Exception:** `POST /api/v1/tracks/{track_id}/playback-url` is non-mutating (issues a short-lived read URL without altering user/server state) and is **exempt from CSRF-token validation**, while still enforcing strict `Origin` validation, `Content-Type: application/json`, and rate limiting.
- **Why:** JWTs in `localStorage` can be stolen by any XSS script and cannot be easily revoked before expiry. Opaque server-side sessions allow instant logout/revocation and keep tokens invisible to browser JavaScript. Rejecting naive unsigned Double-Submit cookies and binding pre-auth CSRF tokens to an `HttpOnly` host-only nonce prevents sibling-subdomain cookie injection and cross-browser token replay.

### ADR-004: Strict Separation of Server State and Client Player State
- **Decision:** TanStack Query owns all API data; Zustand owns only playback/queue/UI state.
- **Why:** Copying API responses into Zustand creates two sources of truth (e.g., liking a track updates one store but not the other). Note that Zustand player state is in-memory for the active SPA session: playback persists across client-side React Router navigation, while a full browser reload rehydrates database-backed user data (likes, playlists, history) rather than resuming live audio mid-stream.

### ADR-005: Single-Worker, Single-Instance In-Memory Rate Limiting & Trusted Proxy Handling
- **Decision:** Because Redis is intentionally excluded from MVP, rate limiting (covering `/auth/login`, `/auth/register`, `POST /tracks/{track_id}/playback-url`, and admin upload endpoints) uses an in-memory sliding-window limiter in FastAPI, which **strictly requires running 1 Uvicorn worker (`--workers 1`) on 1 application instance/container**. Client IP extraction only trusts forwarded headers (`X-Forwarded-For` / `Forwarded`) when the immediate TCP peer belongs to an explicitly configured **`TRUSTED_PROXY_IPS`** allowlist; otherwise it uses `request.client.host`.
- **Why:** With multiple workers or multiple containers, each process maintains an isolated in-memory counter, multiplying allowed attempts by the number of workers/instances and breaking rate enforcement. Ignoring untrusted `X-Forwarded-For` headers prevents trivial client IP spoofing to bypass rate limits.
- **Migration Triggers to Redis or Edge Rate Limiter (e.g., Cloudflare WAF):**
  1. Scaling beyond 1 worker process (`--workers > 1`) or >1 application instance/replica.
  2. Requiring rate-limit counters to persist across container restarts/deployments.
  3. Defending against distributed brute-force traffic at the network edge before requests reach FastAPI.

### ADR-006: Async SQLAlchemy 2.0 + `psycopg` (v3)
- **Decision:** Use async SQLAlchemy (`AsyncSession`) with `psycopg` v3.
- **Why:** FastAPI is async-first; async DB sessions prevent slow queries from blocking concurrent health checks or API requests.

### ADR-007: MP3-Only MVP Audio Format & AAC/M4A Expansion Path
- **Decision:** Support **MP3 (`audio/mpeg`)** as the sole audio format in MVP. Defer **AAC / M4A (`audio/mp4`)** until a post-MVP enhancement.
- **Why:** MP3 has universal `<audio>` byte-range and seeking support across Chrome, Firefox, Safari, and Edge without container fragmentation edge cases. Adding AAC/M4A later requires verifying MP4 container `ftyp`/`moov` atom placement (fast-start web optimization for seeking), audio codec inspection, and cross-browser range-seek tests across Chromium and WebKit.

### ADR-008: Application-Layer Transactional Search Index Maintenance
- **Decision:** Maintain `tracks.search_vector` (`TSVECTOR` + GIN index) in the application service layer within the **same database transaction** as catalog mutations, supported by a CLI backfill/rebuild helper (`recompute_search_vectors`), rather than cross-table PostgreSQL triggers.
- **Why:** Track search documents combine weighted text from `tracks` (title), `albums` (title), and `artists` (names via `track_artists` and `album_artists`). Keeping refresh logic in explicit, tested Python/SQLAlchemy helpers keeps weighting rules visible and maintainable while guaranteeing atomic consistency inside the write transaction.

### ADR-009: Many-to-Many Artist Credits at Both Album and Track Levels
- **Decision:** Use **`album_artists`** alongside **`track_artists`** instead of a single `albums.artist_id` foreign key.
- **Why:** Real-world catalogs include collaborative albums, split EPs, and compilation albums with multiple primary artists. Maintaining `album_artists` (`album_id`, `artist_id`, `artist_order`, `credit_role`) as the single source of truth for album credits avoids schema drift between a single `artist_id` column and a join table, while the service layer enforces that every album has at least one credited artist.

### ADR-010: Anonymous Playback of Published Tracks with Rate-Limited Signed URLs
- **Decision:** Keep public catalog browsing and `POST /api/v1/tracks/{track_id}/playback-url` accessible without registration for **published** license-cleared tracks. Because `/playback-url` is non-mutating, it is **exempt from CSRF-token validation**, while retaining strict `Origin` validation, JSON content-type enforcement, and trusted-proxy-aware rate limiting. Require authentication for likes, playlists, and listening history (`POST /playback/events`, `/me/*`, `/playlists`).
- **Why:** Portfolio reviewers and first-time visitors can immediately browse, search, and test streaming/seeking without friction, while rate limiting + strict `Origin` checks prevent automated abuse or scraping of short-lived R2 presigned URLs.

### ADR-011: Complete Upload Verification (FFprobe + FFmpeg Decode Pass + Pillow Artwork Check)
- **Decision:** Keep browser uploads direct to Cloudflare R2 via presigned `PUT` URLs, and verify uploads in `/admin/uploads/{upload_id}/complete`:
  - **Audio (MP3, max 50 MB):** (1) `HEAD` metadata/size check + quick ranged `GET` magic-byte pre-check; (2) stream bounded object (`<= 50 MB`) to restricted temporary storage (deleted in `finally:`); (3) run **`ffprobe`** (stream/codec & authoritative `duration_ms`) AND a **bounded `ffmpeg` decode-validation pass** (`-v error -f null -`) to detect corrupt audio frames. Both run via **`asyncio.create_subprocess_exec`** (`shell=False`, no shell execution), as a **non-root user**, with **no network access**, and **strict timeouts with `proc.kill()` on timeout**.
  - **Artwork (JPEG/PNG/WebP, max 5 MB):** Verify actual image content via **Pillow** (valid format, full decode/integrity check, explicit max width/height & `MAX_IMAGE_PIXELS` decompression-bomb protection), with zero trust in extensions or client MIME declarations.
  - **Rejected Lifecycle & Cleanup:** Invalid uploads transition to `uploads.status = 'rejected'`, trigger `delete_object()` cleanup on R2/local storage, and immediately delete temporary files in `finally:`.
- **Why:** `HEAD` cannot inspect contents, small byte ranges miss mid-file corruption/polyglots, and `ffprobe` metadata inspection alone does not guarantee every MP3 frame decodes cleanly. Async subprocess execution (`create_subprocess_exec`) allows deterministic cancellation (`proc.kill()`) on timeout—unlike uninterruptible background threads.

---

## 4. Portfolio Strength Review (Software Engineering & AI/ML)

### 4.1 Software Engineering Portfolio: **Strong (9/10 when hardened)**
TuneFlow demonstrates real-world systems engineering beyond a basic CRUD app:
- **Networking & Media:** HTTP `206 Partial Content` byte-range streaming, `416` error handling, and direct-to-object-storage presigned URLs.
- **Database Engineering:** Normalized many-to-many schema (`album_artists`, `track_artists`, `playlist_tracks`), transaction-safe positive-offset position reordering, explicit `IS NOT NULL` and non-empty `btrim` publication `CHECK` constraints, and PostgreSQL Full-Text Search (`tsvector` + GIN).
- **Security:** Argon2id password hashing, hashed opaque session tokens, `HttpOnly`/`SameSite` cookies, context-bound pre-auth & session-bound CSRF protection + strict `Origin` validation, trusted-proxy-aware rate-limited auth & playback URLs, RBAC, FFprobe/FFmpeg/Pillow upload verification, and IDOR prevention.
- **Quality:** Automated unit, integration, API, and Playwright E2E tests in GitHub Actions CI.

### 4.2 AI/ML Portfolio: **Weak in MVP (0/10), Strong Potential in Phase 2**
- **Honest Assessment:** The MVP intentionally contains **zero AI/ML** (per Blueprint Section 1.3 and 11.2). Calling SQL popularity sorting "AI recommendations" would hurt credibility in technical interviews.
- **How to Make It AI/ML-Strong in Phase 2 (Post-MVP):**
  1. **Audio & Metadata Embeddings:** Use a pretrained audio/text model (e.g., **CLAP** or **Essentia**) during an async post-upload job to generate 512-dim embeddings for each track.
  2. **Vector Similarity in PostgreSQL:** Enable the `pgvector` extension on PostgreSQL (no extra database needed!) to power *"More tracks like this"* and natural-language semantic search (*"upbeat synthwave for coding"*).
  3. **Hybrid Recommender + Offline Evaluation:** Combine `play_events` implicit feedback (completion ratio, skips, likes) with content embeddings, and publish an offline evaluation notebook measuring **Recall@K** and **NDCG@K** against a chronological train/test split.
