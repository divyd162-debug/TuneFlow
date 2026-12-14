# TuneFlow — Risk Register & Engineering Challenges

- **Phase:** Active Implementation (M0–M4 Complete; M5–M8 Planned)
- **Status:** Living Risk Register
- **Source of Truth:** [TuneFlow_Technical_Blueprint.md](TuneFlow_Technical_Blueprint.md)
- **M4 Architecture & Release Docs:** [releases/m4.md](releases/m4.md) · [m4-architecture.md](m4-architecture.md) · [m4-implementation-plan.md](m4-implementation-plan.md) · [m4.2-implementation-plan.md](m4.2-implementation-plan.md) · [m4.1-benchmark-report.md](m4.1-benchmark-report.md)

---

## 1. Risk Register

| ID | Risk | Likelihood | Impact | Category | Mitigation Strategy |
|---|---|---|---|---|---|
| **R-01** | **Signed audio URL expires while track is paused** (e.g., user pauses for 15 min, R2 URL TTL is 10 min; pressing Play yields `403 Forbidden`) | High | High | Playback | Catch `<audio>` `error` (`MEDIA_ERR_NETWORK` / `MEDIA_ERR_SRC_NOT_SUPPORTED`) or check stored `expires_at` before resuming; automatically request a fresh `POST /tracks/{id}/playback-url`, set `audio.src`, seek to saved `currentTime`, and resume. |
| **R-02** | **Browser autoplay policy blocks `audio.play()`** | High | Medium | Playback | Always `await audio.play()` inside a `try/catch`; handle `NotAllowedError` gracefully by transitioning player state to `paused` and showing a clear play button without crashing. |
| **R-03** | **Local Range Request works in dev, but R2 CORS / Range fails in production** | Medium | High | Media / Infra | Configure explicit R2 bucket CORS (`GET`, `HEAD`, `PUT`, `AllowedHeaders: Range, Content-Type`, `ExposeHeaders: Content-Range, Accept-Ranges, Content-Length`) and run M6 integration/browser verification against a real R2 test bucket. |
| **R-04** | **Playlist reordering `UNIQUE (playlist_id, position)` constraint collision or `CHECK (position >= 0)` violation** | Medium | Medium | Database | Perform reordering inside a single DB transaction (`SELECT ... FOR UPDATE` on playlist), validate that submitted `track_ids` match existing tracks 1:1 with no duplicates, and use a **positive offset** (`position = position + (max_pos + 1)`), then rewrite `0..N-1` so `CHECK (position >= 0)` is never violated. |
| **R-05** | **Blocking FastAPI event loop or hung/escaped media subprocesses (`boto3`, `FFprobe`, `FFmpeg`)** | Medium | High | Performance / Security | Wrap `boto3` network I/O in `asyncio.to_thread()`. Execute `ffprobe` and `ffmpeg` via **`asyncio.create_subprocess_exec`** (`shell=False`, no shell execution) as a **non-root user**, with **no network access**, restricted temporary storage (cleaned in `finally:`), and strict timeouts with explicit `proc.kill()` on timeout. |
| **R-06** | **Stale or slow Full-Text Search across joined artist/album tables** | Medium | Medium | Search / DB | Maintain `tracks.search_vector` (`TSVECTOR`) with a GIN index, refreshed atomically inside the same DB transaction whenever track titles, album titles, artist names, `track_artists`, or `album_artists` change (plus a CLI backfill command). |
| **R-07** | **Orphaned or rejected files in R2/local storage and stale temp files** | Medium | Low | Storage / Cost | Track every presigned upload in `uploads` (`pending`, `completed`, `rejected`, `expired`). On validation failure, mark `rejected`, call `delete_object()` to clean R2/local storage, remove temp validation files in `finally:`, and configure an R2 Lifecycle Rule for abandoned `pending` prefixes. |
| **R-08** | **Cross-origin cookie, duplicate cookie & CSRF issues (or multi-tab clobbering / replay)** | High | High | Security / Auth | Production SPA and API must use same-site subdomains (**`https://app.tuneflow.app`** + **`https://api.tuneflow.app`**) or a same-origin reverse proxy with `SameSite=Lax` (cross-site deployments require a separately reviewed `SameSite=None; Secure` strategy). Reject duplicate `tuneflow_session`/`tuneflow_csrf`/`tuneflow_preauth_nonce` cookie headers before `request.cookies` (`403`/`401`), keep `GET /auth/csrf` **idempotent** for active contexts across tabs, use HMAC-SHA256 **signed context-bound Double-Submit CSRF** (`tuneflow_csrf` host-only `HttpOnly` cookie + `X-CSRF-Token` header) bound to DB-validated `session.id` (post-login) or `HttpOnly` host-only `tuneflow_preauth_nonce` (pre-login), rotate/invalidate CSRF on register/login/logout, expose `Retry-After` in CORS `expose_headers`, keep `/tracks/{id}/playback-url` as the sole route-specific CSRF-token exemption, and enforce strict `Origin`/`Referer` validation everywhere. |
| **R-09** | **In-memory rate limiter bypassed via worker scaling, active-bucket eviction, IPv6 rotation, bucket exhaustion, or `X-Forwarded-For` spoofing** | Medium | Medium | Security | Execute IP rate limits **before** session DB lookup & CSRF, and account rate limits (keyed with dedicated **`RATE_LIMIT_KEY_SECRET`**, never `CSRF_SECRET`) **before** `AuthService` DB lookup & Argon2id. Normalize IPv6 keys to `/64`, partition `RATE_LIMIT_MAX_TOTAL_BUCKETS=20_000` across all 6 limiters by pruning stale buckets first (**never evicting active buckets**) and failing closed (`503`) for unseen keys when saturated, read forwarded IP headers only from **`TRUSTED_PROXY_IPS`**, run **1 Uvicorn worker (`--workers 1`) and 1 instance** in MVP, and migrate to Redis/WAF when scaling horizontally. |
| **R-10** | **Unbounded growth or untrusted telemetry in `sessions` and `play_events`** | Medium | Medium | Database / Trust | Index `sessions(expires_at)` for periodic cleanup. Treat client-reported `played_ms` as **untrusted input** (best-effort history/recommendations only after sanity bounds & `idempotency_key` deduplication; never authoritative proof of playback). |
| **R-11** | **Codec incompatibility, corrupt MP3 frames, image decompression bombs, or upload spoofing** | Medium | Medium | Media / Security | Restrict MVP audio strictly to **MP3 (`audio/mpeg`, <= 50 MB)** verified via `HEAD` -> quick ranged `GET` -> bounded temp file parsed by **`ffprobe` + `ffmpeg` decode-validation pass** (catches corrupt frames). Verify **artwork (JPEG/PNG/WebP, <= 5 MB)** via **Pillow** content decoding, dimension limits, and decompression-bomb protection—never trust extensions or client MIME declarations. |
| **R-12** | **PostgreSQL `CHECK` constraint silently passing `NULL` or whitespace-only values on track publish** | Medium | High | Database | PostgreSQL `CHECK` constraints pass `UNKNOWN` results. Explicitly enforce `IS NOT NULL`, `> 0`, and `length(btrim(...)) > 0` for `duration_ms`, `size_bytes`, `audio_key`, `license_name`, `license_url`, and `attribution` whenever `status = 'published'`, plus backend `http://`/`https://` URL validation on `license_url`. |
| **R-13** | **Copyright / licensing liability in public portfolio demo** | Low | High | Legal / Scope | Enforce mandatory non-null, non-whitespace `license_name`, valid HTTP/HTTPS `license_url`, and `attribution` fields at both DB (`CHECK`) and service layers before publishing; seed only Creative Commons / public-domain / original audio. |
| **R-14** | **Concurrent duplicate registration race, legacy collisions, malformed emails, or concurrent migration writes** | Medium | Medium | Database / Auth | `0003_auth_constraints.py` takes `SHARE ROW EXCLUSIVE` table lock (with `lock_timeout`) inside one transaction, runs preflight checks for blank/malformed emails (missing domain, trailing `@`, multiple `@`, whitespace), `lower(btrim(email))` collisions, and blank `display_name` (aborting safely with diagnostics before normalizing); retain `uq_users_email` + `ck_users_email_normalized` (avoiding redundant unique indexes); normalize email in app and catch `IntegrityError` (`23505`) -> `409 Conflict`. |
| **R-15** | **Argon2id CPU/memory exhaustion, event-loop blocking & cancelled-request semaphore leak** | Medium | High | Security / Performance | Cap password length at `128` chars (never trimming/lowercasing/normalizing passwords), benchmark latency/peak memory/concurrency and budget multi-process RAM (`workers * replicas * ARGON2_MAX_CONCURRENCY * 64 MiB`), enforce sliding-window rate limits **before** Argon2id verification, execute via `asyncio.to_thread()` bounded by per-process `asyncio.Semaphore` with thread-owned release (`loop.call_soon_threadsafe`) so cancelled/timed-out requests keep permits reserved until the thread finishes, and fail fast with `503` + `Retry-After` on saturation. |
| **R-16** | **User account enumeration via login errors or timing side-channels** | Medium | Medium | Security / Auth | Return generic `401` (`"Invalid email or password"`) across unknown email, wrong password, and inactive account (`is_active=false`), and perform a dummy Argon2id `verify()` when the email is not found. |

---

## 2. Hardest Engineering Problems

1. **Reliable Persistent `<audio>` Controller:** Synchronizing imperative HTML `<audio>` DOM events (`timeupdate`, `loadedmetadata`, `seeking`, `seeked`, `ended`, `waiting`, `error`) with declarative React/Zustand state without causing 60fps re-renders, race conditions on rapid track switching, or stale closures.
2. **HTTP Byte-Range Streaming (`LocalStorage` Adapter):** Correctly parsing `Range: bytes=start-end`, open-ended `bytes=start-`, and suffix `bytes=-N` headers, streaming fixed-size chunks (e.g., 64 KB) from disk without loading 50 MB files into RAM, and returning exact `Content-Range` and `416` headers.
3. **Direct-to-Storage Upload Verification:** `HEAD` cannot inspect file contents, small byte ranges miss mid-file corruption, and `ffprobe` metadata alone does not guarantee every MP3 frame decodes cleanly. While browser uploads go direct to R2, `/complete` must: (a) run `HEAD` (`size_bytes <= 50 MB` audio / `<= 5 MB` artwork), (b) run a quick ranged `GET` signature pre-check, (c) for audio, stream the bounded object to restricted temp storage and run both **`ffprobe`** (stream/codec & `duration_ms`) and a **bounded `ffmpeg` decode-validation pass** via `asyncio.create_subprocess_exec` (`shell=False`, non-root, no network, `proc.kill()` on timeout), (d) for artwork, decode with **Pillow** enforcing dimension caps and decompression-bomb protection, and (e) clean up temp files in `finally:` and delete rejected storage objects (`status = 'rejected'`).
4. **Transaction-Safe Playlist Reordering:** Updating `position` values for N tracks in a single SQLAlchemy transaction while enforcing `UNIQUE(playlist_id, position)`, `CHECK(position >= 0)`, and exact-set completeness using a positive-offset two-step update.

---

## 3. Critical Implementation Dependencies

```mermaid
flowchart LR
  M0[M0: Foundation & Docker Postgres] --> M1[M1: Catalog Schema & Read APIs]
  M1 --> M2[M2: Player & Local Range Streaming]
  M1 --> M3[M3: PostgreSQL Search]
  M1 --> M4[M4: Auth, Sessions & CSRF]
  M2 --> M5[M5: Library, Playlists & Play Events]
  M4 --> M5
  M2 --> M6[M6: R2 Storage & Admin Upload]
  M4 --> M6
  M3 --> M7[M7: E2E & Hardening]
  M5 --> M7
  M6 --> M7
  M7 --> M8[M8: Portfolio Polish]
```

- **M4 (Auth) + M2 (Player) block M5 (Library/History):** You cannot persist liked tracks, private playlists, or `play_events` until both authenticated user sessions (M4) and playback progress tracking (M2) exist.
- **M2 (Storage Interface + Local Adapter) + M4 (Admin Role) block M6 (R2):** R2 must plug into the exact same storage interface already verified by local range tests, and upload endpoints require admin RBAC.
