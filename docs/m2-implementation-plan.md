# TuneFlow — Milestone M2 Implementation Plan

**Milestone:** M2 — Persistent Music Player & Local Audio Streaming
**Phase:** Planning & Inspection (No M2 Code Written Yet)
**Status:** Final Refined Plan (Ready for Approval)
**References:**
- [architecture-review.md](file:///Users/divyadesai/Desktop/TuneFlow/docs/architecture-review.md)
- [architecture-decisions.md](file:///Users/divyadesai/Desktop/TuneFlow/docs/architecture-decisions.md)
- [implementation-roadmap.md](file:///Users/divyadesai/Desktop/TuneFlow/docs/implementation-roadmap.md)
- [risk-register.md](file:///Users/divyadesai/Desktop/TuneFlow/docs/risk-register.md)
- [m1-implementation-plan.md](file:///Users/divyadesai/Desktop/TuneFlow/docs/m1-implementation-plan.md)

---

## 0. M1 Inspection Findings

Inspecting the completed M0/M1 codebase (`012a360`), `backend/app/main.py`, `backend/app/core/logging.py`, `backend/app/core/config.py`, `backend/scripts/seed.py`, `.gitignore`, `.env.example`, and `frontend/package.json` revealed five concrete facts for M2:

1. **Seeded `audio_key`s & Safe Seed Update (`backend/scripts/seed.py`):**
   - The 8 published tracks reference `demo/glass-skyline.mp3`, `demo/signal-drift.mp3`, `demo/harbor-lights.mp3`, `demo/afterglow.mp3`, `demo/tape-static.mp3`, `demo/rain-on-concrete.mp3`, `demo/static-bloom.mp3`, and `demo/quiet-orbit.mp3` (plus archived `demo/quiet-orbit-archived.mp3`).
   - Currently no `.mp3` files exist on disk yet, and `duration_ms` / `size_bytes` are synthetic placeholders.
   - **M2 Action (FFmpeg Dev-Only Tooling + Safe Seed):** Add `backend/scripts/generate_demo_audio.py`, which uses **FFmpeg and FFprobe strictly as local development tools** (zero FastAPI runtime dependency) to synthesize valid, license-free MP3 files under `LOCAL_MEDIA_ROOT/demo/*.mp3`, verify each file exists and is non-empty, and inspect actual `duration_ms` and `size_bytes` via `ffprobe` / `os.stat`. Only **after** all generated `.mp3` files are verified on disk does `seed.py` run a scoped `ON CONFLICT (id) DO UPDATE` updating **only** `audio_key`, `content_type`, `size_bytes`, and `duration_ms`—never overwriting manually maintained catalog metadata (`title`, `album_id`, `track_number`, `disc_number`, `status`, `is_explicit`, `license_name`, `license_url`, `attribution`).
   - **M6 Separation:** `ffmpeg` and `ffprobe` are added to `backend/Dockerfile` in **M6** for upload media validation; the M2 FastAPI runtime has zero dependency on FFmpeg. Document local FFmpeg installation (`brew install ffmpeg` / `apt-get install ffmpeg`) and verification (`ffmpeg -version && ffprobe -version`) in `README.md`.
2. **Git Hygiene (`.gitignore`):**
   - `.gitignore` already ignores `data/` (which covers `data/media/`) and `*.mp3`, `*.wav`, `*.m4a`. Generated local demo MP3s under `./data/media/` will never be accidentally committed.
3. **Frontend Dependencies (`frontend/package.json`):**
   - `zustand` and `@playwright/test` are not installed yet. M2 will add `zustand` (runtime) and `@playwright/test` (devDependency for M2 real-browser playback tests).
4. **Config, CORS & Logging (`backend/app/core/config.py`, `main.py`, `logging.py`):**
   - `trusted_proxy_ips` is already present in `Settings`. M2 will add `media_backend`, `local_media_root`, `media_url_ttl_seconds`, `media_signing_secret`, and `playback_rate_limit_per_minute` (and document them in `.env.example`).
   - `main.py` `CORSMiddleware` must include `HEAD` in `allow_methods` and `expose_headers=["Content-Range", "Accept-Ranges", "Content-Length"]` so cross-origin `<audio>` range metadata works cleanly.
   - `logging.py` already masks `password|token|secret|cookie|authorization|x-amz-signature`; M2 will expand redaction to `sig` / `signature` across **both** application logs and HTTP access logs.
5. **Persistent Shell (`frontend/src/app/AppShell.tsx`):**
   - `AppShell` already reserves a bottom `<footer>` region outside `<Outlet />`, making it straightforward to mount one persistent `PlayerBar` + `<audio>` element that never unmounts during React Router navigation.

---

## 1. Architecture Overview

```mermaid
sequenceDiagram
  autonumber
  actor User
  participant UI as TrackRow / PlayerBar (React)
  participant Store as playerStore (Zustand)
  participant Ctrl as useAudioController + <audio>
  participant API as FastAPI (/api/v1)
  participant Local as LocalStorage (Disk)

  User->>UI: Clicks Play on Track
  UI->>Store: setQueue(tracks, index)
  Ctrl->>API: POST /tracks/{track_id}/playback-url (JSON, Origin check, Rate Limit)
  API-->>Ctrl: 200 { url, expires_at } (GET-capability HMAC-signed URL)
  Ctrl->>Ctrl: audio.src = url; await audio.play()
  Ctrl->>API: GET /media/stream?key=...&exp=...&m=GET&sig=... (Range: bytes=0-)
  API->>Local: Validate key + sig + open via dir_fd/O_NOFOLLOW + async 64 KB chunks
  Local-->>Ctrl: 206 Partial Content (Content-Range, Accept-Ranges: bytes)
  User->>UI: Seeks to 50% or navigates to /album/:id
  Note over Ctrl: <audio> stays mounted in AppShell across route changes!
  Ctrl->>API: GET /media/stream?... (Range: bytes=2400000-)
  Local-->>Ctrl: 206 Partial Content
```

---

## 2. Local Audio Storage (`backend/app/modules/media/`)

### 2.1 `MediaStorage` Protocol (`interface.py`)
Define a small, clean Python `Protocol` so M6 (`R2Storage`) plugs in without changing `playback` or `catalog` services:
- `create_read_url(object_key: str, expires_in_seconds: int) -> tuple[str, datetime]`
- `head_object(object_key: str) -> MediaObjectInfo | None` (`size_bytes`, `content_type`)
- `open_range_stream(object_key: str, start: int, end: int, chunk_size: int = 65536) -> AsyncIterator[bytes]` (used by local streaming endpoint)

### 2.2 `LocalStorage` Adapter (`local.py`) — Symlink, Traversal & Async I/O Design
- **Configurable Root:** Reads `LOCAL_MEDIA_ROOT` (default `./data/media`), resolved once via `root_path = Path(local_media_root).resolve()`.
- **Pre-Path Opaque Key Validation:** Before constructing any `Path`, validate the raw `object_key`:
  - Reject empty/whitespace keys, leading `/`, backslashes `\`, null bytes `\x00`, `.` or `..` segments, empty segments (`//`), trailing `/`, or characters outside `^[a-zA-Z0-9/_\-.]+$`.
  - Any invalid key raises `AppError(400, "invalid_media_key", "Invalid media key")` without revealing internal filesystem paths.
- **Symlink & TOCTOU Protection (Why `Path.resolve()` + `is_symlink()` Alone Is Insufficient):**
  - Calling `Path.resolve()` follows symlinks *before* checking `is_symlink()`, and checking `is_symlink()` before `open()` creates a Time-of-Check/Time-of-Use (TOCTOU) race window.
  - **Primary Strategy (POSIX `dir_fd` + `O_NOFOLLOW` + `O_DIRECTORY`):**
    1. Open `root_fd = os.open(root_path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)`.
    2. Walk each intermediate directory segment `seg` of `object_key` using `next_fd = os.open(seg, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=curr_fd)`, closing `curr_fd` immediately.
    3. Open the final file segment using `file_fd = os.open(filename, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=curr_fd)`.
    4. Inspect `st = os.fstat(file_fd)`: verify `stat.S_ISREG(st.st_mode)` (rejecting directories, FIFOs, sockets, and device nodes).
    5. Verify `(root_path / object_key).resolve().is_relative_to(root_path)` as defense-in-depth.
  - **Safe Cross-Platform Fallback:** On platforms lacking `dir_fd`, `O_NOFOLLOW`, or `O_DIRECTORY` (e.g., Windows), iterate every path component from `root_path` down to the target checking `component.is_symlink()` and `component.resolve().is_relative_to(root_path)` before opening, then verify `stat.S_ISREG(os.fstat(fd).st_mode)`.
  - Missing files (`FileNotFoundError`) or non-regular files return generic `404 Not Found` (`media_not_found`); symlink/traversal attempts return generic `400`/`403`/`404` with zero filesystem path disclosure.
- **Non-Blocking Async Filesystem Streaming (`open_range_stream`):**
  - Disk reads must **not** block FastAPI's asyncio event loop.
  - Execute `os.open` / `os.fstat` / `os.lseek` / `os.read(fd, to_read)` inside `asyncio.to_thread(...)` (or `anyio.to_thread.run_sync(...)`) in fixed **64 KB (`65536` byte)** chunks over `[start, end]`.
  - Guarantee descriptor cleanup via `try ... finally:` (closing `fd` in `asyncio.to_thread(os.close, fd)` even on client disconnect / `asyncio.CancelledError`), with **zero full-file RAM buffering**.

---

## 3. HTTP Range Streaming & Signed URLs (`GET` & `HEAD /api/v1/media/stream`)

> **Beginner-Friendly Explanation:** Instead of forcing the browser to download an entire 5 MB MP3 before playing, **HTTP Range Requests** let the browser ask for *"just bytes 0 to 65,535"* to start playing immediately, or jump straight to *"bytes 2,500,000 onward"* when you drag the seek bar.

### 3.1 GET/HEAD Capability & Signed URL Security
- **Bearer Credential Model:** Signed playback URLs are **bearer credentials**—anyone holding a valid URL can stream until expiry.
  - Keep TTL short and configurable (`MEDIA_URL_TTL_SECONDS`, default `600` seconds).
  - Never persist signed URLs in `localStorage`/`sessionStorage`.
  - Set `Cache-Control: private, no-store` on signed media responses.
- **Unified GET/HEAD Capability Model (Single Signature):**
  - Query parameters: `key`, `exp` (Unix epoch seconds), `m` (`GET`), `sig`.
  - Signed capability claim is **`m=GET`**:
    - `GET` is permitted to retrieve media bytes (full or partial range).
    - **`HEAD` is explicitly permitted as a metadata-only operation** under the signed `GET` capability, returning identical metadata headers (`Content-Type`, `Content-Length`, `Accept-Ranges`, `Content-Range`, `Cache-Control`) and **never** streaming a response body.
    - `POST`, `PUT`, `DELETE`, and any other HTTP methods are rejected (`403` / `405`).
  - **Signature Formula:**
    ```python
    HMAC-SHA256(MEDIA_SIGNING_SECRET, f"{allowed_method}:{key}:{exp}")
    ```
    where `allowed_method` is `"GET"`.
  - **Verification Steps:** (1) Check `m == "GET"` and `request.method in {"GET", "HEAD"}`, (2) validate `key`, (3) parse `exp` as int and verify `exp >= now`, (4) recompute HMAC and compare using **`hmac.compare_digest`**. Any failure returns **`403 Forbidden`** (`{"error": {"code": "media_url_expired", ...}}`).
- **Secret Configuration (`MEDIA_SIGNING_SECRET`):**
  - In `APP_ENV == "production"`, startup **must fail fast** (`ValidationError` / `RuntimeError`) if `MEDIA_SIGNING_SECRET` is missing, blank, or shorter than 32 bytes—never silently substitute a hardcoded fallback in production.
  - In `development`/`test`, `.env.example` leaves `MEDIA_SIGNING_SECRET=` blank and `Settings` generates a per-process ephemeral secret (`secrets.token_urlsafe(32)`) if unset (logged as a dev warning).
  - Generate production secrets using a cryptographically secure random generator (`python -c "import secrets; print(secrets.token_urlsafe(32))"`). Rotating `MEDIA_SIGNING_SECRET` immediately invalidates all existing signed playback URLs.
- **Log Redaction (Application + HTTP Access Logs):**
  - Expand `redact_sensitive_text()` in `backend/app/core/logging.py` to mask `sig`, `signature`, `x-amz-signature`, `authorization`, `cookie`, `token`, `secret`, and `password`.
  - Attach a logging `Filter` to `uvicorn.access` (or route access logging through our redacting formatter) so **neither application logs nor HTTP access logs** ever print complete signed media URLs or `sig=` values.

### 3.2 Complete Range & Response Matrix (Valid vs. Malformed vs. Unsatisfiable)

| Category | Case & Request | Status | Key Headers & Behavior |
|---|---|---|---|
| **Valid** | **Full GET** (`GET`, no `Range` header) | `200 OK` | `Content-Type: audio/mpeg`, `Content-Length: <total>`, `Accept-Ranges: bytes`, `Cache-Control: private, no-store`, streams in 64 KB chunks. |
| **Valid** | **HEAD** (`HEAD`, under `GET` capability) | `200 OK` | Identical metadata headers (`Content-Length`, `Content-Type`, `Accept-Ranges: bytes`, `Cache-Control`), **empty body**. |
| **Valid** | **Bounded Range** (`Range: bytes=start-end`, `0 <= start <= end`) | `206 Partial Content` | Clamp `end = min(end, total - 1)`. `Content-Range: bytes <start>-<end>/<total>`, `Content-Length: <end - start + 1>`, `Accept-Ranges: bytes`. |
| **Valid** | **Open-Ended Range** (`Range: bytes=start-`, `0 <= start < total`) | `206 Partial Content` | `end = total - 1`. Streams `[start, total - 1]`. |
| **Valid** | **Suffix Range** (`Range: bytes=-N`, `N > 0`, `total > 0`) | `206 Partial Content` | `start = max(0, total - N)`, `end = total - 1`. Returns final `min(N, total)` bytes. |
| **Unsatisfiable** | **Out-of-Bounds / Inverted** (`start >= total`, `start > end`, `bytes=-0`, or huge `start` > `total`) | `416 Range Not Satisfiable` | `Content-Range: bytes */<total>`, `Accept-Ranges: bytes`. |
| **Valid / Unsatisfiable** | **Empty File (`total == 0`)** | `200 OK` / `416` | Full `GET` (no `Range`) -> `200 OK` (`Content-Length: 0`). Any `Range` header -> `416` with `Content-Range: bytes */0`. |
| **Malformed / Unsupported** | **Malformed Syntax or Unit** (`Range: bytes=abc-def`, `Range: items=0-5`, negative/overflow non-digits) | `200 OK` | Per **RFC 9110 §14.1.2**, syntactically invalid or non-`bytes` `Range` headers are ignored (not `416`) and full `200 OK` is served. |
| **Unsupported Multi-Range** | **Multiple Ranges** (`Range: bytes=0-10, 20-30`) | `200 OK` | MVP supports single byte ranges only; per RFC 9110, ignore multipart range request and serve `200 OK` full content. |

---

## 4. Playback URL API & Rate Limiting (`backend/app/modules/playback/`)

### 4.1 Endpoint Contract
- **`POST /api/v1/tracks/{track_id}/playback-url`**
  - **Auth:** Anonymous (publicly accessible for `status == 'published'` tracks).
  - **CSRF / Origin / Content-Type:** Non-mutating endpoint—**exempt from CSRF-token validation**, but enforces **strict `Origin`/`Referer` validation** (matching `FRONTEND_ORIGIN` when present; rejecting untrusted origins with `403`) and **`Content-Type: application/json`** (`415` or `422` if missing/non-JSON).
  - **Visibility:** Returns `404` (`track_not_found`) if track does not exist or is `draft`/`archived`, or `404` if media object is missing on disk.
  - **Response (`200 OK`):**
    ```json
    {
      "track_id": "uuid",
      "url": "http://localhost:8000/api/v1/media/stream?key=...&exp=...&m=GET&sig=...",
      "expires_at": "2026-12-05T02:50:00Z",
      "content_type": "audio/mpeg",
      "duration_ms": 214000
    }
    ```

### 4.2 Trusted-Proxy-Aware Rate Limiting (`backend/app/core/rate_limit.py`)
- **Per-Process Sliding-Window Limiter:**
  - In-memory sliding-window limiter (`SlidingWindowRateLimiter`, default `30` requests / `60` seconds per client IP for `/playback-url`, configurable via settings).
  - **Concurrency & Memory Hygiene:** Guarded by an `asyncio.Lock` so concurrent requests cannot race on bucket updates, with periodic/opportunistic pruning of expired timestamps and empty IP buckets.
  - **Single-Worker Limitation:** Counters live in process memory—running multiple Uvicorn workers (`--workers > 1`) multiplies limits by `N` workers. MVP runs `--workers 1`; Redis remains deferred until horizontal scaling (ADR-005).
- **Trusted-Chain IP Resolution (Right-to-Left Walk):**
  1. Start with `peer_ip = request.client.host`, validated via `ipaddress.ip_address`.
  2. If `peer_ip` is **not** in `settings.trusted_proxy_ips` (supporting exact IPs and CIDRs via `ipaddress.ip_network`), **ignore all forwarding headers** and return `peer_ip`.
  3. If `peer_ip` **is** a trusted proxy, parse forwarding headers:
     - Parse `X-Forwarded-For` (comma-separated list) and/or RFC 7239 `Forwarded` (`for=...`, stripping quotes, brackets, and `:port`).
     - **Conflicting Headers Rule:** If both `Forwarded` and `X-Forwarded-For` are present and yield different resolved client IPs, treat as ambiguous/suspicious and fall back deterministically to `peer_ip` (or reject).
     - Strip whitespace, ignore empty elements, and validate every token with `ipaddress.ip_address`. If any non-empty token is malformed, stop/fall back deterministically to `peer_ip`.
     - **Walk from right to left:** Skip addresses belonging to `settings.trusted_proxy_ips`, and select the **first untrusted address** as the real client IP (so an attacker-injected leftmost spoofed IP is never trusted).
     - If all addresses in the chain are trusted proxies, fall back to `peer_ip`.
- **Exceeded Limit Response:** `429 Too Many Requests` with `Retry-After: <seconds>` header and standard error JSON (`{"error": {"code": "rate_limit_exceeded", "message": "...", "request_id": "..."}}`).

---

## 5. Frontend Persistent Player Architecture (`frontend/src/features/player/`)

### 5.1 State Separation & Store (`frontend/src/stores/playerStore.ts`)
- **Zustand `playerStore`** (strictly client/player state—never duplicates catalog lists from TanStack Query):
  - `queue: TrackSummary[]`, `currentIndex: number` (`-1` when idle)
  - **Derived / Atomic `currentTrack`:** Derive `currentTrack` via selector (`selectCurrentTrack = (s) => (s.currentIndex >= 0 ? s.queue[s.currentIndex] ?? null : null)`)—eliminating duplicated track state—while keeping store actions atomic.
  - `playbackUrl: string | null`, `urlExpiresAt: number | null` (in-memory only; never persisted to `localStorage`)
  - `shuffleOrder: number[]` (deterministic permutation indices when `shuffleEnabled` is on, keeping `queue` intact)
  - `isPlaying: boolean`, `playbackStatus: "idle" | "loading" | "playing" | "paused" | "error"`, `errorMessage: string | null`
  - `currentTime: number`, `duration: number`
  - `volume: number` (0..1), `isMuted: boolean`
  - `shuffleEnabled: boolean`, `repeatMode: "off" | "all" | "one"`
- **Actions:** `playTrack(track, queue?)`, `togglePlay()`, `pause()`, `next()`, `previous()`, `seek(seconds)`, `setVolume(v)`, `toggleMute()`, `toggleShuffle()`, `cycleRepeat()`, `setPlaybackProgress(...)`, `setPlaybackUrl(...)`, `setPlaybackStatus(...)`.

### 5.2 Single `<audio>` Element, Controller & Recovery (`useAudioController.ts`)
- Mounted **once** inside `AppShell.tsx` via `<PlayerBar />` so React Router navigation (`/`, `/album/:id`, `/artist/:id`, `/search`, `/library`) **never unmounts `<audio>`**.
- **Avoiding Excessive Re-Renders:**
  - Throttle `timeupdate` Zustand writes to at most every `250ms` (plus immediate updates on `seeked` and `loadedmetadata`). Subscribe `PlayerBar` progress controls via focused Zustand selectors so `AppShell`, `HomePage`, `AlbumPage`, and `TrackRow` never re-render during playback.
- **Reliability & Recovery Rules:**
  1. **Autoplay Restrictions:** Always `await audio.play()` inside `try/catch`; catch `NotAllowedError`, set `isPlaying = false`, `playbackStatus = "paused"`, without crashing.
  2. **Rapid Track Switching:** Track a monotonic `loadRequestId` ref; ignore stale `POST /playback-url` or recovery responses if the user already switched tracks.
  3. **Proactive Expiration Handling:** Use `urlExpiresAt` as the source of truth. Before resuming from pause (or via a lightweight check), if `urlExpiresAt` is within a safety buffer (e.g., `Date.now() >= urlExpiresAt - 15_000`), proactively request a fresh playback URL; do **not** refresh a URL that is still comfortably valid.
  4. **Controlled Failure Recovery (Why `<audio>` Error Codes Alone Are Insufficient):**
     - `HTMLMediaElement.error.code` (`MEDIA_ERR_NETWORK`, `MEDIA_ERR_SRC_NOT_SUPPORTED`) does **not** expose the underlying HTTP status code (`403` vs `404` vs `500` vs unsupported codec).
     - When `<audio>` fires `error` unexpectedly:
       1. Save `savedTime = audio.currentTime`.
       2. Perform a controlled `fetch(failedUrl, { method: "HEAD" })` against the failed signed URL (using the `GET`-capability URL).
       3. **Only if `HEAD` returns `403`:** request a fresh `POST /tracks/{id}/playback-url` (guarded by `loadRequestId` and **at most 1 retry per track load** to prevent infinite refresh loops), set `pendingSeekRef = savedTime`, apply seek after `loadedmetadata`, and resume if `isPlaying`.
       4. If `HEAD` returns `200` (e.g., corrupt/unsupported format -> `MEDIA_ERR_SRC_NOT_SUPPORTED`) or fails due to offline/network error (`5xx` / fetch throw), **do not** loop URL refreshes—preserve the `queue`, set `playbackStatus = "error"`, and display an actionable error message.
  5. **Seeking Before Metadata Loads:** Store `pendingSeekRef.current = seconds`; if `audio.readyState >= 1`, set `audio.currentTime = seconds` immediately; otherwise apply `pendingSeekRef` inside the `loadedmetadata` listener.
  6. **Listener Cleanup:** Register all DOM listeners (`loadedmetadata`, `timeupdate`, `waiting`, `playing`, `pause`, `ended`, `error`) in one `useEffect` and remove every listener in its cleanup function.
- **UI Integration:** Add Play buttons to `TrackRow` and an "Album Play" button on `AlbumPage`.

---

## 6. Testing Strategy

### 6.1 Backend Tests (`Pytest`)
- **Storage, Symlink & Security Tests (`tests/unit/test_local_storage.py`):**
  - Symlink escaping `LOCAL_MEDIA_ROOT`, symlink pointing to another file *inside* `LOCAL_MEDIA_ROOT`, symlink in an intermediate directory, `..` traversal, URL-encoded `%2e%2e` traversal, malformed keys (empty, leading `/`, `\`, null byte), missing files (`404`), and non-regular files (directories/FIFOs).
  - Generic error messages verified (never leak `LOCAL_MEDIA_ROOT`).
- **Signed URL & Range Streaming Tests (`tests/api/test_media_range.py`):**
  - `GET` with valid `GET` signature (`200`), `HEAD` with valid `GET` capability (`200`, identical metadata headers, empty body), `POST`/`PUT`/`DELETE` rejected, tampered/expired/method-mismatched signatures rejected (`403`), `sig=` redacted in app & access logs, production startup fails when `MEDIA_SIGNING_SECRET` is missing/weak.
  - `206` bounded/open-ended/suffix ranges, `416` unsatisfiable (`start >= total`, `start > end`, `bytes=-0`, huge range integer > `total`), integer parsing boundaries, empty file (`200` full / `416` on range), malformed syntax (`bytes=abc-def`) -> `200`, unsupported unit (`items=0-5`) -> `200`, multi-range (`bytes=0-10, 20-30`) -> `200`.
  - **Memory-Safety Streaming Test:** Stream a large test file (e.g., 15–20 MB) via `LocalStorage.open_range_stream` / `AsyncClient.stream()` and verify 64 KB chunked delivery without buffering the full file in RAM.
- **Playback URL, Rate Limiter & Trusted Proxy Tests (`tests/api/test_playback_url.py`):**
  - Anonymous `POST /tracks/{id}/playback-url` succeeds (`200`, CSRF-exempt), rejects `draft`/`archived` (`404`), rejects untrusted `Origin` (`403`), enforces `Content-Type: application/json`.
  - Trusted-proxy IP resolution: spoofed leftmost IP in `X-Forwarded-For` ignored, multiple trusted proxies walked right-to-left, malformed IP chains & conflicting `Forwarded`/`X-Forwarded-For` headers fall back safely, direct untrusted peer ignores forwarding headers, concurrent rate-limit burst returns `429` + `Retry-After`.

### 6.2 Frontend Unit & Component Tests (`Vitest`)
- `playerStore.test.ts`: Derived `currentTrack` consistency with `queue[currentIndex]`, `next()`/`previous()`, `repeatMode` (`off`, `all`, `one`), `shuffleEnabled` permutation & unshuffle restoration, volume/mute clamping.
- `PlayerBar.test.tsx`: Play/pause, seek (including before metadata loads), mute, `NotAllowedError` autoplay handling, proactive `urlExpiresAt` refresh, `HEAD` `403` -> single refresh & position restoration, refresh failure preserving queue, unrelated network error & unsupported format (no refresh loop), and rapid track switching ignoring stale responses.

### 6.3 Real-Browser E2E Tests & GitHub Actions CI (`Playwright`)
- **CI Integration (`.github/workflows/ci.yml`):**
  - Add an `e2e` job starting PostgreSQL 16, running `alembic upgrade head`, provisioning verified real MP3 test fixtures (generated cleanly in CI setup or using a committed verified fixture—keeping FastAPI runtime free of FFmpeg), installing Chromium via **`npx playwright install --with-deps chromium`**, starting FastAPI (`uvicorn --workers 1`) and Vite (`vite preview`), and running **`npx playwright test`**.
- **Test Scenarios (`frontend/e2e/player.spec.ts`):**
  1. User-triggered playback (`paused === false`, `currentTime > 0`).
  2. Pause and resume.
  3. Seeking to middle/near-end and verifying `currentTime` advances from the new position.
  4. Volume adjustment & mute toggle.
  5. Next and previous track transitions.
  6. SPA route navigation (`/` -> `/album/:id` -> `/artist/:id`) without interrupting `audio.currentTime` progression or remounting `<audio>`.
  7. Audio loading failure state (mocked `500`/network abort -> error UI shown without losing queue).
  8. Expired playback URL recovery (`403` on `HEAD` -> automatic refresh, position restore, and resume).

---

## 7. Staged M2 Implementation Sequence

| Stage | Objective | Exact Files Affected | Dependencies | Acceptance Criteria & Required Tests |
|---|---|---|---|---|
| **Stage 1: Storage & Range Endpoint** | Implement `MediaStorage`, `LocalStorage` (`dir_fd`/`O_NOFOLLOW` + async chunks), `/media/stream`, `MEDIA_SIGNING_SECRET`, and log redaction | `backend/app/core/{config,logging}.py`, `backend/app/main.py`, `.env.example`, `backend/app/modules/media/{__init__,interface,local,router}.py`, `backend/app/api/v1/router.py` | M1 | `200`/`206`/`416`/`HEAD`, empty file, malformed/unsupported/multi-range, int boundaries, all 8 symlink/traversal/missing/non-regular tests, `GET`/`HEAD` capability + `POST`/`PUT`/`DELETE` rejection, `sig` redaction in app & access logs, prod secret validation, and 64 KB async streaming memory-safety tests pass. |
| **Stage 2: Playback URL, Rate Limit & Demo MP3s** | Add `/playback-url`, trusted-proxy right-to-left rate limiter, dev-only FFmpeg/FFprobe demo MP3 generator, and safe seed update | `backend/app/core/rate_limit.py`, `backend/app/modules/playback/{__init__,schemas,service,router}.py`, `backend/scripts/{generate_demo_audio,seed}.py`, `README.md` | Stage 1 | Published tracks return signed URLs (CSRF-exempt, strict `Origin`, JSON); drafts return `404`; `429` + `Retry-After` + concurrency + right-to-left `TRUSTED_PROXY_IPS` + spoofed/malformed/conflicting header tests pass; `generate_demo_audio.py` verifies MP3s via `ffprobe` before `seed.py` updates only audio metadata fields. |
| **Stage 3: Frontend Store, Controller & PlayerBar** | Install `zustand`, build `playerStore`, `useAudioController`, `PlayerBar`, and `TrackRow`/`AlbumPage` triggers | `frontend/package.json`, `frontend/src/stores/playerStore.ts`, `frontend/src/shared/api/playback.ts`, `frontend/src/features/player/*`, `frontend/src/app/AppShell.tsx`, `frontend/src/features/catalog/{TrackRow,AlbumPage}.tsx` | Stage 2 | `tsc`, `eslint`, `vite build`, and Vitest tests pass (`currentTrack` invariant, `NotAllowedError`, proactive refresh, `HEAD 403` single-retry + seek restore, network/format error without loops, rapid track-switch guard, throttled `timeupdate`). |
| **Stage 4: Playwright Real-Browser Suite & CI** | Install `@playwright/test`, wire Chromium + verified MP3 fixtures in CI, and verify end-to-end playback | `frontend/playwright.config.ts`, `frontend/e2e/player.spec.ts`, `frontend/package.json`, `.github/workflows/ci.yml` | Stage 3 | All 8 Playwright real-browser MP3 decoding, seeking, SPA navigation persistence, failure, and expired-URL recovery tests pass against live servers and in CI (`npx playwright install --with-deps chromium`, zero FFmpeg in FastAPI runtime). |

---

## 8. Out of Scope for M2 (Strictly Deferred)
- Cloudflare R2 integration (M6)
- Authentication / sessions / login (M4)
- Playlists, likes, and `play_events` history (M5)
- Full-text search (M3)
- Admin upload dashboard (M6)
- AI recommendations (Post-MVP)
