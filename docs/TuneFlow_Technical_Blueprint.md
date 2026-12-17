# TuneFlow — Technical Blueprint

**Project type:** Full-stack music streaming platform  
**Portfolio positioning:** Computer Engineering · Full-Stack Engineering · Backend Systems · Networking  
**Architecture:** Modular monolith + object storage  
**Status:** Historical Initial Design Blueprint *(baseline M0–M5.2 now implemented on `main` @ `13e009e`)*  

> **Historical Baseline Note:** Originally authored as the pre-implementation planning specification. Current milestone status lives in [implementation-roadmap.md](implementation-roadmap.md); approved revisions and implemented specs live in [architecture-decisions.md](architecture-decisions.md), [architecture-review.md](architecture-review.md), [m4-architecture.md](m4-architecture.md), and [m5-architecture.md](m5-architecture.md).

---

## 1. Product definition

TuneFlow is an independently branded, Spotify-inspired music streaming web application. It allows listeners to discover a catalog of legally usable tracks, play music in a persistent player, manage a personal library, create playlists, and review listening history. An administrator can manage artists, albums, tracks, artwork, and audio uploads.

The project should demonstrate more than a visual clone. Its engineering focus is reliable playback, a well-designed relational model, secure authentication, media delivery, search, testing, and deployment.

### 1.1 Primary users

| Role | Capabilities |
|---|---|
| Visitor | Browse published catalog, search, view artist and album pages, play public tracks if the catalog permits anonymous playback |
| Listener | All visitor capabilities, plus account management, liked tracks, playlists, and listening history |
| Administrator | Create and edit artists/albums/tracks, upload audio and artwork, publish/unpublish catalog entries |

### 1.2 MVP user journeys

1. A visitor opens the home page and browses featured albums and tracks.
2. A listener searches for a song, artist, or album and opens a result.
3. The listener plays a track. The bottom player remains mounted while navigating between pages.
4. The listener pauses, resumes, seeks, changes volume, skips tracks, shuffles, and changes repeat mode.
5. The listener signs in, likes a track, creates a playlist, adds/removes/reorders tracks, and revisits the library later.
6. The listener opens recently played and sees completed or meaningfully started playback events.
7. An administrator uploads a legally usable audio file and artwork, completes metadata, and publishes the track.

### 1.3 Explicit non-goals for the first release

- No Spotify scraping, Spotify account impersonation, or copying Spotify branding.
- No redistribution of copyrighted music without permission.
- No mobile native application.
- No live radio, podcasts, lossless audio, offline downloads, or DRM.
- No microservices, Kubernetes, Kafka, Elasticsearch, or mandatory Redis in the MVP.
- No machine-learning recommendation engine in the first release.

Use original audio, self-created tracks, public-domain recordings, or music with a license that permits the intended hosting and streaming. Keep license/source/attribution metadata for every catalog track.

---

## 2. Product requirements and acceptance criteria

### 2.1 Functional requirements

| ID | Requirement | Acceptance condition |
|---|---|---|
| FR-01 | Browse catalog | Published tracks, albums, and artists load from the API; drafts never appear in public results |
| FR-02 | Search | Search supports track title, artist, and album; empty and no-result states are handled |
| FR-03 | Playback | Play/pause, seek, volume, next, previous, shuffle, and repeat work |
| FR-04 | Persistent player | Playback continues when the user changes routes within the app |
| FR-05 | Authentication | Register, sign in, sign out, and current-user lookup work securely |
| FR-06 | Library | A listener can like/unlike a track and view liked tracks |
| FR-07 | Playlists | A listener can create, rename, delete, populate, and reorder their playlists |
| FR-08 | History | Meaningful playback events are recorded and displayed as recently played |
| FR-09 | Admin catalog | Admin can create/edit/publish/unpublish artist, album, and track records |
| FR-10 | Audio upload | Admin can upload audio to object storage without routing large file bodies through the API process |
| FR-11 | Media delivery | Browser playback supports seeking and byte-range requests for supported media objects |
| FR-12 | Reliability | Loading, empty, error, and retry states exist for every important data view |

### 2.2 Engineering acceptance targets

These are project targets to test, not claims about achieved performance.

- 100% of public catalog endpoints exclude draft and archived content.
- At least 90% line coverage for critical backend domain services; do not chase coverage at the expense of useful tests.
- All authentication, playlist-ownership, admin-authorization, and playback-authorization rules have negative tests.
- Search returns paginated results and is backed by an appropriate PostgreSQL index.
- Audio can be sought near the beginning, middle, and end of a test track.
- A valid single-range request returns `206 Partial Content`, `Content-Range`, and the correct byte count; an invalid range returns `416` where applicable.
- A playlist cannot contain duplicate ordering positions, and a listener cannot modify another user's private playlist.
- A clean checkout can be started locally using documented commands and Docker Compose for infrastructure.
- CI runs formatting/linting, type checks, backend tests, frontend tests, and a production build.

---

## 3. Technology decisions

| Layer | Choice | Reason |
|---|---|---|
| Frontend | React + TypeScript + Vite | Strong ecosystem for a highly interactive single-page player; straightforward client deployment |
| Styling | Tailwind CSS + shadcn/ui | Consistent components and quick iteration without locking the app into a large UI framework |
| Routing | React Router | Client-side navigation with a persistent app shell |
| Server state | TanStack Query | Fetch lifecycle, caching, invalidation, and retries for API-backed data |
| Client/player state | Zustand | Lightweight state for current track, queue, volume, shuffle, and repeat |
| Backend | Python + FastAPI | Typed API contracts, validation, and a clear route/service/dependency structure |
| API schemas | Pydantic v2 | Request and response validation |
| ORM | SQLAlchemy 2.x | Explicit relational mapping and transaction control |
| Migrations | Alembic | Version-controlled schema changes |
| Database | PostgreSQL | Relational integrity, transactions, constraints, and built-in full-text search |
| Password hashing | Argon2id via a maintained password-hashing library | Password storage designed to resist offline guessing |
| Authentication | Opaque server-side sessions in secure cookies | Simple revocation and no browser-readable bearer token |
| Audio/object storage | Cloudflare R2 through its S3-compatible API | Keeps large media files outside the application database and API process |
| Local media adapter | Local filesystem | Lets the project run without cloud credentials during development |
| Cache | None initially; Redis only when justified | Avoids adding operations before there is a measured need |
| Backend tests | Pytest | Unit, integration, and API tests |
| Frontend tests | Vitest + React Testing Library | Component and state tests |
| Browser tests | Playwright | Critical user-journey tests in a real browser |
| Containers | Docker + Docker Compose | Reproducible local infrastructure and deployment packaging |
| CI | GitHub Actions | Automated quality gates on pull requests and pushes |

### 3.1 Important choices and boundaries

**Do not use PostgreSQL to store audio binaries.** Store only metadata and an object key in PostgreSQL. Audio and artwork belong in object storage.

**Do not make FastAPI proxy every production audio byte.** The API authenticates the listener and issues a short-lived media URL. The browser downloads audio directly from object storage/CDN. A local filesystem adapter may serve audio from the backend in development, but it must stream from disk rather than load the entire file into memory.

**Use PostgreSQL search for the MVP.** Start with PostgreSQL full-text search and indexed columns. Add `pg_trgm` for typo-tolerant matching if testing shows it is useful. Do not add Elasticsearch until there is a demonstrated scale or relevance requirement.

**Do not use JWT in localStorage.** The MVP uses an opaque random session token in an HTTP-only cookie. Only a one-way hash of the session token is stored in the database. This supports revocation and keeps the credential unavailable to ordinary browser JavaScript.

---

## 4. System architecture

```mermaid
flowchart TD
  Browser[Browser: React + TypeScript]
  API[FastAPI: modular monolith]
  DB[(PostgreSQL)]
  R2[(Cloudflare R2: audio + artwork)]
  Local[(Local filesystem adapter)]

  Browser -->|HTTPS REST /api/v1| API
  API -->|SQLAlchemy| DB
  API -->|Admin presigned upload / playback URL| R2
  Browser -->|Direct audio GET + Range| R2
  API -->|Development media adapter| Local
  Browser -->|Development audio URL| API
```

### 4.1 Backend modules

The backend is one deployable FastAPI application, organized by domain:

- `auth`: registration, login, logout, session validation, CSRF handling.
- `users`: profile and account preferences.
- `catalog`: artists, albums, tracks, genres, publication state.
- `search`: search query parsing and ranked PostgreSQL queries.
- `playlists`: ownership, playlist tracks, ordering.
- `library`: liked tracks and saved albums/playlists if added.
- `playback`: playback authorization, playback event recording, history.
- `media`: storage interface, local adapter, R2 adapter, signed URLs, upload completion.
- `admin`: authorization-protected catalog management endpoints.

Routes should be thin. They validate inputs, enforce dependencies, call a service, and serialize a response. Domain rules belong in services. Database access belongs in repository/query helpers or a clearly defined service layer. Avoid one giant `main.py` and avoid creating a generic repository abstraction for every trivial query.

### 4.2 Frontend modules

- `app`: router, application shell, global providers, error boundary.
- `features/home`: featured content and home sections.
- `features/search`: search input, filters, result lists.
- `features/catalog`: artist, album, and track detail pages.
- `features/player`: persistent audio element, transport controls, queue, progress bar.
- `features/library`: liked tracks and playlists.
- `features/auth`: sign-in and registration.
- `features/admin`: protected catalog-management views.
- `shared/api`: typed API client and error normalization.
- `shared/ui`: buttons, dialogs, skeletons, cards, toasts.
- `shared/types`: shared frontend-only types when appropriate.

Do not duplicate API response types by hand across dozens of components. Keep a central typed API client. Generate types from OpenAPI later if manual maintenance becomes burdensome; do not add code generation on day one unless the implementation benefits from it.

---

## 5. Repository structure

Use a monorepo so the frontend, backend, infrastructure, and documentation evolve together.

```text
tuneflow/
├── README.md
├── .gitignore
├── .env.example
├── docker-compose.yml
├── docs/
│   ├── architecture.md
│   ├── api-contract.md
│   ├── database-schema.md
│   ├── threat-model.md
│   ├── decisions/
│   │   ├── 0001-modular-monolith.md
│   │   ├── 0002-object-storage.md
│   │   └── 0003-session-auth.md
│   └── implementation-plan.md
├── backend/
│   ├── pyproject.toml
│   ├── alembic.ini
│   ├── alembic/
│   │   └── versions/
│   ├── app/
│   │   ├── main.py
│   │   ├── core/
│   │   │   ├── config.py
│   │   │   ├── database.py
│   │   │   ├── security.py
│   │   │   ├── errors.py
│   │   │   └── logging.py
│   │   ├── api/
│   │   │   ├── deps.py
│   │   │   └── v1/router.py
│   │   ├── models/
│   │   ├── schemas/
│   │   ├── services/
│   │   ├── repositories/
│   │   └── modules/
│   │       ├── auth/
│   │       ├── users/
│   │       ├── catalog/
│   │       ├── search/
│   │       ├── playlists/
│   │       ├── library/
│   │       ├── playback/
│   │       ├── media/
│   │       └── admin/
│   └── tests/
│       ├── unit/
│       ├── integration/
│       └── api/
├── frontend/
│   ├── package.json
│   ├── vite.config.ts
│   ├── tsconfig.json
│   └── src/
│       ├── app/
│       ├── features/
│       ├── shared/
│       ├── stores/
│       ├── hooks/
│       └── test/
├── infra/
│   ├── docker/
│   └── scripts/
└── .github/
    └── workflows/
        └── ci.yml
```

The exact file layout can evolve, but keep domain boundaries recognizable and avoid premature abstraction.

---

## 6. Database design

Use UUID primary keys for externally addressable entities. Use UTC timestamps. Add foreign keys, uniqueness constraints, check constraints, and indexes in migrations rather than relying only on application validation.

### 6.1 Core entities

| Table | Important fields | Purpose |
|---|---|---|
| `users` | `id`, `email`, `password_hash`, `display_name`, `role`, `created_at`, `updated_at`, `is_active` | Listener/admin accounts |
| `sessions` | `id`, `user_id`, `token_hash`, `created_at`, `expires_at`, `last_seen_at`, `revoked_at` | Revocable server-side sessions |
| `artists` | `id`, `name`, `bio`, `image_key`, `created_at` | Artist catalog |
| `albums` | `id`, `title`, `release_date`, `cover_key`, `album_type`, `search_vector`, `created_at`, `updated_at` | Album metadata *(artist credits moved to `album_artists`)* |
| `album_artists` | `album_id`, `artist_id`, `artist_order`, `credit_role` | Supports multi-artist & collaborative albums *(replaces `albums.artist_id`)* |
| `tracks` | `id`, `title`, `album_id`, `duration_ms`, `track_number`, `disc_number`, `audio_key`, `artwork_key`, `content_type`, `size_bytes`, `status`, `is_explicit`, `license_name`, `license_url`, `attribution`, `created_at`, `updated_at` | Track metadata and storage references |
| `track_artists` | `track_id`, `artist_id`, `artist_order`, `credit_role` | Supports featured and multiple artists |
| `genres` | `id`, `name`, `slug` | Genre catalog |
| `track_genres` | `track_id`, `genre_id` | Many-to-many genre assignment |
| `playlists` | `id`, `owner_id`, `name`, `description`, `visibility`, `created_at`, `updated_at` | User playlists *(MVP omits `cover_key`; deferred post-MVP)* |
| `playlist_tracks` | `playlist_id`, `track_id`, `position`, `added_at`, `added_by` | Ordered playlist contents |
| `liked_tracks` | `user_id`, `track_id`, `created_at` | Liked tracks |
| `play_events` | `id`, `user_id`, `track_id`, `idempotency_key`, `started_at`, `played_ms`, `source`, `created_at` | Listening history (`ended_at` omitted in MVP; `created_at` is authoritative) |

### 6.2 Relationships

- One user has many sessions.
- Albums and artists are many-to-many through `album_artists` *(replaces the original single-artist `albums.artist_id` design; see [architecture-decisions.md](architecture-decisions.md))*; tracks can have multiple credited artists through `track_artists`.
- One album has many tracks.
- Tracks and genres are many-to-many.
- One user owns many playlists.
- Playlists and tracks are many-to-many through `playlist_tracks`, with a unique ordering position per playlist.
- Users and tracks are many-to-many through `liked_tracks`.
- A user can generate many playback events for a track.

### 6.3 Constraints and indexes

- `users.email` unique, normalized to lowercase before storage.
- `sessions.token_hash` unique; index `sessions.user_id` and `sessions.expires_at`.
- `tracks.status` restricted to `draft`, `published`, or `archived`.
- `tracks.duration_ms > 0` for publishable tracks.
- `tracks.size_bytes > 0` for uploaded tracks.
- `playlist_tracks` primary key `(playlist_id, track_id)` to prevent duplicate track entries in a playlist for MVP; unique `(playlist_id, position)`; `CHECK (position >= 0)`.
- `liked_tracks` primary key `(user_id, track_id)`.
- `play_events` unique `(user_id, idempotency_key)` and `CHECK (played_ms >= 0)`.
- Index `tracks.status`, `tracks.album_id`, `album_artists.artist_id`, `track_artists.artist_id`, `play_events(user_id, created_at)`, `play_events(user_id, track_id, created_at)`, `play_events(created_at)`, and `playlist_tracks(playlist_id, position)`.
- Add PostgreSQL full-text search vector/index for track title, album title, and artist name. Search across joined entities using a maintained search document or a query strategy tested with realistic catalog data.

### 6.4 Playlist reordering and quotas

For MVP, use integer `position` values (`0..N-1`). Lock the parent `playlists` row (`FOR UPDATE`), validate exact 1:1 track-set completeness, verify `max_position` + positive offset fits PostgreSQL `INTEGER` (rejecting overflow pre-write with `409 playlist_position_space_exhausted`), and execute a two-phase positive-offset update inside one transaction. Enforce per-user playlist creation quotas (`MAX_PLAYLISTS_PER_USER = 100`) atomically by locking the owning `users` row (`FOR UPDATE`) before counting and inserting.

### 6.5 Playback history policy

Do not record every progress event every second. Record a single play event per logical play session when active playback crosses a meaningful threshold (`min(30s, max(1s, 50% of track duration))`; `ended_at` is omitted in MVP since no post-threshold update protocol exists). Deduplicate retries strictly via `(user_id, idempotency_key)`, returning `409 Conflict` if the same key is reused with a different canonical payload (`track_id`, `played_ms`, `started_at`, `source`). Use server-generated `play_events.created_at` (never untrusted client `started_at`) for recently played ordering and `played_at`, and enforce a per-user sliding-window rate limit (`30/60s`).

---

## 7. API contract

Base path: `/api/v1`  
Use JSON for normal API requests and responses. Use consistent error responses. Paginate list endpoints. Never trust a user ID supplied by the browser for operations that should use the authenticated account; derive it from the session.

### 7.1 Authentication and account

| Method | Endpoint | Auth | Purpose |
|---|---|---|---|
| `POST` | `/auth/register` | Public | Create listener account |
| `POST` | `/auth/login` | Public | Authenticate and set session cookie |
| `POST` | `/auth/logout` | Listener | Revoke current session and clear cookie |
| `GET` | `/auth/me` | Listener | Return current account |
| `GET` | `/users/me` | Listener | Return editable profile |
| `PATCH` | `/users/me` | Listener | Update display name/preferences |

### 7.2 Catalog and search

| Method | Endpoint | Auth | Purpose |
|---|---|---|---|
| `GET` | `/home` | Optional | Home sections and featured content |
| `GET` | `/tracks` | Optional | Paginated published tracks |
| `GET` | `/tracks/{track_id}` | Optional | Track detail |
| `GET` | `/albums` | Optional | Paginated published albums |
| `GET` | `/albums/{album_id}` | Optional | Album detail and ordered tracks |
| `GET` | `/artists` | Optional | Paginated artists |
| `GET` | `/artists/{artist_id}` | Optional | Artist detail and catalog |
| `GET` | `/genres` | Optional | Genre list |
| `GET` | `/search?q=...` | Optional | Search tracks, albums, and artists |

### 7.3 Playback and history

| Method | Endpoint | Auth | Purpose |
|---|---|---|---|
| `POST` | `/tracks/{track_id}/playback-url` | Optional/Listener depending on catalog policy | Validate publication/access, return short-lived media URL and expiry |
| `POST` | `/playback/events` | Listener | Record a meaningful play event |
| `GET` | `/me/recently-played` | Listener | Return recent track history |

The playback URL endpoint must not expose raw storage credentials or unrestricted bucket access. For private media, issue a short-lived signed GET URL only after checking access. For public, properly licensed catalog tracks, a public CDN URL may be appropriate.

### 7.4 Library and playlists

| Method | Endpoint | Auth | Purpose |
|---|---|---|---|
| `GET` | `/me/liked-tracks` | Listener | List liked tracks |
| `GET` | `/me/liked-tracks/ids` | Listener | List liked track UUIDs for client UI state |
| `PUT` | `/me/liked-tracks/{track_id}` | Listener | Like a track; idempotent |
| `DELETE` | `/me/liked-tracks/{track_id}` | Listener | Unlike a track; idempotent |
| `GET` | `/me/playlists` | Listener | List owned/accessible playlists |
| `POST` | `/playlists` | Listener | Create playlist |
| `GET` | `/playlists/{playlist_id}` | Visibility/ownership | Get playlist and ordered tracks |
| `PATCH` | `/playlists/{playlist_id}` | Owner | Rename/update description/visibility |
| `DELETE` | `/playlists/{playlist_id}` | Owner | Delete playlist |
| `POST` | `/playlists/{playlist_id}/tracks` | Owner | Add track |
| `DELETE` | `/playlists/{playlist_id}/tracks/{track_id}` | Owner | Remove track |
| `PUT` | `/playlists/{playlist_id}/tracks/order` | Owner | Replace/reorder track sequence |

### 7.5 Admin and uploads

| Method | Endpoint | Auth | Purpose |
|---|---|---|---|
| `POST` | `/admin/artists` | Admin | Create artist |
| `PATCH` | `/admin/artists/{id}` | Admin | Update artist |
| `POST` | `/admin/albums` | Admin | Create album |
| `PATCH` | `/admin/albums/{id}` | Admin | Update album |
| `POST` | `/admin/tracks` | Admin | Create draft track metadata |
| `PATCH` | `/admin/tracks/{id}` | Admin | Update draft metadata |
| `POST` | `/admin/uploads/audio-url` | Admin | Create short-lived presigned upload URL |
| `POST` | `/admin/uploads/{upload_id}/complete` | Admin | Verify uploaded object and attach it to draft track |
| `POST` | `/admin/tracks/{id}/publish` | Admin | Validate metadata/media/license and publish |
| `POST` | `/admin/tracks/{id}/unpublish` | Admin | Remove track from public catalog |

### 7.6 Response conventions

Example paginated response:

```json
{
  "items": [],
  "page": 1,
  "page_size": 20,
  "total": 0
}
```

Example error response:

```json
{
  "error": {
    "code": "playlist_forbidden",
    "message": "You do not have permission to modify this playlist",
    "request_id": "..."
  }
}
```

Use appropriate HTTP status codes: `400` invalid request, `401` unauthenticated, `403` authenticated but forbidden, `404` absent/not visible resource, `409` conflicting state, `422` schema validation, `429` rate limited, and `500` unexpected server failure. Avoid leaking whether a private resource exists when that would reveal information.

---

## 8. Audio storage and playback design

This is the most technically important subsystem of TuneFlow.

### 8.1 Storage abstraction

Define a small interface with operations such as:

- `create_upload_url(object_key, content_type, expires_in)`
- `create_read_url(object_key, expires_in)`
- `head_object(object_key)`
- `delete_object(object_key)`
- `get_object_stream(object_key, byte_range)` only for the local adapter if needed

Implement two adapters:

1. `LocalStorage`: development/testing storage under a configurable data directory. Serve media using a streaming response with correct range semantics; do not read the full file into RAM.
2. `R2Storage`: production object storage using the S3-compatible API and short-lived presigned URLs.

The rest of the application talks to the interface, not directly to an SDK. Do not create a broad plugin framework; keep this abstraction small.

### 8.2 Upload workflow

1. Admin creates a draft track with metadata and a unique upload ID.
2. Backend validates admin permission and expected file size/type policy.
3. Backend creates a random object key; never use a user-supplied filename as the storage key.
4. Backend creates a short-lived presigned `PUT` URL for the object.
5. Browser uploads the file directly to R2.
6. Browser calls the completion endpoint.
7. Backend performs `HEAD` against the object and verifies existence, size, and expected content type; where feasible, inspect file signatures rather than trusting the extension or browser MIME type.
8. Backend marks the media asset as uploaded and associates it with the draft track.
9. Admin publishes only after required metadata, media, and license/attribution fields pass validation.

Use file-size limits, allowed media types, upload timeouts, and per-admin rate limits. Add checksum verification if the upload workflow requires stronger integrity checks.

### 8.3 Playback workflow

1. Browser requests a playback URL for a published track.
2. Backend confirms the track exists, is published, and is playable under the catalog's access policy.
3. Backend asks the storage adapter for a short-lived read URL (or a public CDN URL for deliberately public media).
4. Backend returns `{ "url": "...", "expires_at": "..." }`.
5. The persistent browser audio element loads the URL and requests bytes as needed.
6. The browser can issue range requests when seeking. Verify the real storage endpoint responds correctly to browser-style `Range` requests; do not assume this from local tests alone.
7. The frontend handles expired URLs by asking for a fresh playback URL and restoring the previous playback position when appropriate.

R2 presigned URLs are bearer links: anyone possessing the URL can use it until expiry. Keep expiry short enough for the product's needs, avoid logging full signed URLs, and never expose R2 credentials. R2's S3 API presigned URLs are not interchangeable with custom-domain URLs; make the public/private media decision explicit in the storage configuration.

### 8.4 Range request behavior

For the local media endpoint, implement and test at least one byte range:

- No `Range` header: `200 OK` with the full response.
- Valid `Range: bytes=start-end`: `206 Partial Content`, `Accept-Ranges: bytes`, `Content-Range`, correct `Content-Length`, and only the requested bytes.
- Open-ended range such as `bytes=1000-`: return from that offset to EOF.
- Suffix range such as `bytes=-500`: return the final 500 bytes.
- Invalid/out-of-bounds range: return `416 Range Not Satisfiable` with `Content-Range: bytes */<total-size>`.
- Support HEAD for metadata if used by the player or diagnostics.

For MVP, single byte ranges are sufficient. Document that multiple disjoint ranges are not implemented by the local adapter unless there is a real requirement.

### 8.5 Player implementation

Use one persistent HTML `<audio>` element mounted in the application shell, not one audio element per track card or page. Build a player hook/controller around its ref and synchronize browser events with Zustand.

Player state should include:

- `currentTrack`
- `queue` and `currentIndex`
- `isPlaying`
- `currentTime` and `duration`
- `volume` and `isMuted`
- `shuffleEnabled`
- `repeatMode`: `off | all | one`
- `playbackStatus`: `idle | loading | playing | paused | error`

Rules:

- The audio element is the source of truth for actual playback time and media readiness; Zustand stores the UI representation.
- Avoid updating React state on every animation frame. Update progress at a modest interval and immediately on `timeupdate`, `seeked`, and `loadedmetadata` events.
- Do not call `play()` without handling its returned promise; autoplay may be blocked by browser policy.
- Reset transient error and loading state when the current track changes.
- On next/previous, update queue position and load the selected track.
- Keep queue and volume preferences in local storage if useful; never store authentication secrets there.
- Add Media Session API integration after core controls work; feature-detect it.

---

## 9. Authentication and security

### 9.1 Session design

Use opaque server-generated session tokens:

1. On successful login, generate a cryptographically random token with at least 256 bits of entropy.
2. Store only a cryptographic hash of the token in `sessions`.
3. Send the raw token as a cookie with `HttpOnly`, `Secure` in production, `SameSite=Lax` (or stricter if navigation requirements allow), `Path=/`, and no `Domain` attribute.
4. On each authenticated request, hash the presented cookie and look up a valid non-revoked, non-expired session.
5. Rotate the session on login and other privilege-boundary events.
6. Revoke the session on logout and clear the cookie.

For local HTTP development, use a clearly separated development cookie setting; never weaken production settings to make local testing convenient.

### 9.2 CSRF and CORS

Cookie authentication requires CSRF protection for state-changing requests. Use a CSRF token pattern and validate `Origin`/`Referer` against configured application origins. Do not treat CORS as a complete CSRF defense. Configure CORS with the exact frontend origins; do not use wildcard origins with credentials.

### 9.3 Required security controls

- Hash passwords with Argon2id using a maintained library and safe defaults.
- Rate-limit login and registration attempts.
- Validate and normalize email addresses.
- Enforce role checks on every admin route on the server.
- Enforce resource ownership on playlists and private resources in the service/query layer.
- Never trust `owner_id`, `user_id`, role, or storage key values from the client when these should be derived by the server.
- Validate file size, MIME type, file signature, and upload authorization.
- Keep secrets in environment variables/secret manager; commit only `.env.example` with placeholder values.
- Avoid logging passwords, cookie values, session IDs, or full presigned URLs.
- Add secure response headers, HTTPS in production, and a restrictive Content Security Policy appropriate to the app.
- Use parameterized ORM queries; avoid raw SQL string concatenation.
- Return generic login errors to reduce account enumeration.
- Add dependency scanning and update dependencies regularly.

### 9.4 Threat model summary

| Threat | Mitigation |
|---|---|
| Stolen session credential | HttpOnly/Secure/SameSite cookie, HTTPS, session revocation, short expiry |
| CSRF | CSRF token and Origin validation on unsafe methods |
| XSS | React escaping, avoid unsafe HTML, CSP, input/output validation; HttpOnly reduces token theft but does not make XSS harmless |
| IDOR / playlist takeover | Server-side ownership checks on every read/write path |
| Unauthorized admin upload | Role enforcement, upload quotas, signed upload URLs, content validation |
| Malicious/oversized media | Size caps, type/signature validation, controlled storage keys, safe processing |
| Presigned URL sharing | Short expiry, no URL logs, avoid private-media public ACLs |
| SQL injection | SQLAlchemy parameterization, allowlisted sort/filter fields |
| Brute-force login | Rate limits, monitoring, generic failures |
| Supply-chain risk | Lockfiles, dependency audits, CI scanning, minimal dependencies |

---

## 10. Frontend design and state management

### 10.1 Main routes

| Route | Page |
|---|---|
| `/` | Home |
| `/search` | Search results and browse categories |
| `/album/:albumId` | Album detail |
| `/artist/:artistId` | Artist detail |
| `/playlist/:playlistId` | Playlist detail |
| `/library` | User library |
| `/liked` | Liked tracks |
| `/recently-played` | Listening history |
| `/login` | Sign in |
| `/register` | Registration |
| `/admin` | Admin dashboard, protected |

### 10.2 App shell

The application shell contains:

- Left navigation/sidebar on desktop.
- Main scrollable route content.
- Persistent bottom player.
- Responsive mobile navigation/player controls.
- Global toast/notification system.
- Authentication state bootstrap using `/auth/me`.

The player must not unmount when route content changes. Keep route-level loading and error boundaries so a failed album request does not destroy playback state.

### 10.3 State ownership

| State | Owner |
|---|---|
| Tracks, albums, artists, playlists fetched from API | TanStack Query cache |
| Current track, queue, play state, repeat/shuffle, volume | Zustand player store + audio controller |
| Form input, modal open/closed state, temporary filters | Local component state |
| Authenticated user profile | TanStack Query cache, refreshed from `/auth/me` |
| Authentication cookie | Browser-managed; JavaScript cannot read it |

Avoid copying API data into Zustand. This creates two sources of truth and cache invalidation bugs.

### 10.4 UI states

Every major page needs:

- Initial loading skeleton.
- Empty state with a useful next action.
- Error state with retry.
- Success state.
- Disabled/loading states for mutations to prevent duplicate submissions.
- Responsive layout for desktop, tablet, and mobile.

Use an original TuneFlow visual identity. It can be inspired by familiar music-app conventions without copying Spotify logos, proprietary artwork, or exact trade dress.

---

## 11. Search and recommendations

### 11.1 Search MVP

Start with PostgreSQL full-text search across track, artist, and album metadata. Normalize whitespace and case. Apply a deterministic ranking order (exact title match, prefix match, full-text rank, popularity/recency as a tie-breaker). Paginate results and debounce the frontend query.

Search acceptance tests:

- Exact track title match appears near the top.
- Artist name returns the artist and relevant tracks.
- Album title returns the album and its tracks.
- Query with no matches returns a valid empty result.
- Search never returns draft or archived tracks.
- Input is parameterized and cannot inject SQL.

### 11.2 Recommendation evolution

Do not call a list of popular songs “AI recommendations.” Start with transparent rules:

- Recently added tracks in the same genre.
- More tracks by an artist the listener played.
- Popular tracks in a genre.
- Continue listening / recently played.

Only after reliable event data exists, consider content-based similarity or collaborative filtering. Build an offline evaluation dataset before claiming recommendation quality. Recommendation functionality is a later milestone, not a blocker for the core streaming application.

---

## 12. Testing strategy

### 12.1 Backend

- Unit tests: services, search ranking, session creation/revocation, playlist ordering, access policies, storage adapter behavior.
- Integration tests: PostgreSQL migrations, foreign keys, unique constraints, transaction behavior.
- API tests: response schemas, status codes, anonymous/authorized/admin access.
- Storage tests: local media range handling; R2-compatible integration tests with a test bucket when credentials are available.

### 12.2 Frontend

- Component tests: player controls, track rows, playlist forms, auth form validation, empty/error states.
- Store tests: queue transitions, shuffle, repeat modes, previous/next behavior.
- API tests: loading, failure, and cache invalidation after likes and playlist mutations.

### 12.3 End-to-end tests

At minimum, automate these flows with Playwright:

1. Visitor browses and searches catalog.
2. Visitor plays a sample track and seeks.
3. Listener registers and signs in.
4. Listener likes and unlikes a track.
5. Listener creates a playlist and adds/removes/reorders tracks.
6. Listener refreshes the page and sees persisted library data.
7. A non-admin is denied admin access.
8. A user cannot modify another user's private playlist.

### 12.4 Quality gates

Before merge:

- Python formatting and linting pass.
- Backend type checks pass where configured.
- Backend tests pass.
- TypeScript strict type-check passes.
- Frontend tests pass.
- Production frontend build passes.
- Playwright critical journey suite passes in CI or on a documented pre-release run.
- Migration upgrade succeeds from an empty database.

---

## 13. Local development and configuration

Use Docker Compose for PostgreSQL initially. Run frontend and backend directly during early development for faster feedback; containerize both for deployment after the local workflow is stable.

### 13.1 Example environment variables

```dotenv
APP_ENV=development
APP_NAME=TuneFlow
API_V1_PREFIX=/api/v1
FRONTEND_ORIGIN=http://localhost:5173
POSTGRES_HOST_PORT=5433
DATABASE_URL=postgresql+psycopg://tuneflow:tuneflow_dev@localhost:5433/tuneflow
SESSION_COOKIE_NAME=tuneflow_session
SESSION_TTL_HOURS=168
SESSION_COOKIE_SECURE=false
CSRF_SECRET=replace_with_random_secret
PASSWORD_HASHER=argon2

MEDIA_BACKEND=local
LOCAL_MEDIA_ROOT=./data/media
R2_ACCOUNT_ID=
R2_BUCKET_NAME=
R2_ACCESS_KEY_ID=
R2_SECRET_ACCESS_KEY=
R2_ENDPOINT_URL=
R2_PUBLIC_BASE_URL=
R2_PRESIGNED_URL_TTL_SECONDS=600

MAX_AUDIO_UPLOAD_BYTES=52428800
MAX_ARTWORK_UPLOAD_BYTES=5242880
```

The example values are for local development only. Generate strong random secrets for each deployed environment. Do not commit `.env` files.

### 13.2 Local startup expectation

Document a short, deterministic setup:

1. Install supported Python and Node.js LTS versions.
2. Copy `.env.example` to `.env` and configure local values.
3. Start PostgreSQL using Docker Compose.
4. Create the backend environment and install locked dependencies.
5. Run Alembic migrations.
6. Seed a small catalog of license-cleared demo tracks and artwork.
7. Start FastAPI.
8. Install frontend dependencies and start Vite.
9. Open the local frontend URL and run the test suite.

Provide a `make` or task-runner command set only if it makes these steps genuinely easier; keep the underlying commands documented.

---

## 14. Deployment design

Keep deployment vendor-neutral initially.

- Frontend: static hosting/CDN capable of serving a Vite SPA with route fallback configured.
- Backend: container host with HTTPS, health checks, environment variables, and persistent logs.
- Database: managed PostgreSQL with automated backups and a private connection path where available.
- Media: private R2 bucket for protected audio; use presigned URLs. Use a custom domain only for deliberately public assets and understand the access-control trade-off.
- Migrations: run as a controlled release step, not independently from every web worker at startup.
- Observability: structured JSON logs with request IDs, health/readiness endpoints, and basic error monitoring.

Do not promise the app is “free to run” until the chosen hosts, database, media storage, bandwidth, and quotas have been checked. Keep provider choices in configuration so a host can be changed without rewriting product logic.

### 14.1 Operational endpoints

- `GET /health/live`: process is alive; no expensive dependency checks.
- `GET /health/ready`: app can serve requests; check database and required configuration with bounded timeouts.

Never expose secrets, database URLs, stack traces, or internal host details in health responses.

---

## 15. Implementation milestones

Build one milestone at a time. Each milestone must end with tests, a short report, and a clean Git commit.

| Milestone | Scope | Definition of done |
|---|---|---|
| M0 — Foundation | Monorepo, docs, config, Docker Compose PostgreSQL, CI skeleton | Clean local setup; health endpoint; frontend shell; CI baseline |
| M1 — Catalog | Database models/migrations, seed data, catalog read APIs, browse UI | Published tracks/albums/artists render from PostgreSQL; draft data hidden |
| M2 — Player | Persistent audio element, queue, controls, local media adapter and range support | Playback and seeking work; player survives route changes; range tests pass |
| M3 — Search | PostgreSQL search, debounced UI, pagination | Search works across tracks/artists/albums with tests |
| M4 — Authentication | Registration, login, logout, secure sessions, CSRF, roles | Auth tests pass; admin routes protected; no token in localStorage |
| M5 — Library | Likes, playlists, ownership, reorder, recently played | User data persists; access-control and transaction tests pass |
| M6 — R2 media | R2 adapter, presigned uploads/downloads, CORS, admin upload UI | Authorized upload and playback work against a real test bucket; range behavior verified |
| M7 — Hardening | Playwright, error handling, rate limits, logging, accessibility, security review | Critical journeys pass; README and deployment docs complete |
| M8 — Portfolio polish | Demo content, architecture diagrams, screenshots, short demo video, project write-up | Public repository and working demo are ready to share |

Do not start M6 before the storage interface and local media workflow are covered by tests. That keeps cloud credentials from blocking the core application.

---

## 16. Antigravity working rules

Paste these working rules into Antigravity at the start of the project:

```text
You are helping build TuneFlow, a portfolio-quality full-stack music streaming
application. Work as a senior engineer and explain important decisions because
the project owner is learning while building.

Non-negotiable rules:
1. Read the project documentation before changing code.
2. Implement only the current milestone. Do not silently pull later milestones
   into the current task.
3. Preserve the modular-monolith architecture. Do not introduce microservices,
   Kubernetes, Kafka, Elasticsearch, or Redis without an approved reason.
4. Use React + TypeScript + Vite on the frontend and Python + FastAPI on the
   backend. Use PostgreSQL, SQLAlchemy, and Alembic for persistence.
5. Keep audio bytes out of PostgreSQL. Use the storage interface and adapters.
6. Do not store passwords, session tokens, or credentials in frontend storage.
   Authentication uses opaque server-managed sessions in secure cookies.
7. Enforce authorization on the backend. Never rely on hidden frontend buttons.
8. Add tests for every new business rule and bug fix.
9. Do not claim tests passed unless you actually ran them and report the command
   and result. Do not weaken or delete tests just to get a green run.
10. Do not add placeholder functionality that looks complete but does not work.
11. Keep dependencies minimal and use supported, compatible versions. Update
    lockfiles whenever dependencies change.
12. Never use Spotify branding, scrape Spotify, or add unlicensed music.
13. Update relevant documentation and .env.example when configuration changes.
14. At the end, report: files changed, decisions made, tests executed/results,
    known limitations, and the exact next step. Stop after the milestone.
```

---

## 17. Sequential Antigravity prompts

Run these prompts separately, in order. Review the result and run the stated checks before moving forward.

### Prompt 0 — Inspect and establish the foundation

```text
Read the TuneFlow technical blueprint and working rules. Inspect the current
workspace before editing. If it is empty, initialize the monorepo described in
the blueprint. If files already exist, audit them and preserve useful work.

Implement M0 only:
- Create the documented frontend and backend project skeletons.
- Configure React, TypeScript strict mode, Vite, Tailwind, and the basic app shell.
- Configure FastAPI with settings, structured error handling, request IDs, and
  /health/live and /health/ready endpoints.
- Add PostgreSQL to Docker Compose with a health check and persistent local volume.
- Add .env.example and a safe .gitignore.
- Add a minimal GitHub Actions workflow for backend checks, frontend checks, and
  the frontend production build.
- Create the architecture, database, API, threat-model, and implementation-plan
  documentation files, using the blueprint as the source of truth.

Do not implement catalog, authentication, playlists, or audio playback yet.
Run the checks and report exact results. Stop after M0.
```

### Prompt 1 — Database and catalog APIs

```text
Read the blueprint and inspect the completed repository and test baseline.
Implement M1 only.

Create SQLAlchemy models and Alembic migrations for users, sessions, artists,
albums, tracks, track_artists, genres, and track_genres. It is acceptable to
create users/sessions tables now even though authentication is a later milestone.
Add constraints and indexes from the blueprint. Add catalog Pydantic schemas,
repositories/services, and read-only public endpoints for tracks, albums,
artists, genres, and the home response. All public queries must exclude draft
and archived tracks and unpublished parent entities.

Create a deterministic seed script with a small amount of clearly identified
demo metadata. Do not add copyrighted commercial tracks or scrape Spotify.
Build frontend home, artist, and album browsing views using API data, including
loading, empty, and error states. Do not add the real audio player yet.

Add migration, API, service, and frontend tests. Run all relevant checks, report
exact results, and stop after M1.
```

### Prompt 2 — Persistent player and local audio delivery

```text
Implement M2 only after auditing current catalog APIs and tests.

Build a persistent player mounted in the application shell. Use one HTML audio
element and a dedicated player controller/hook. Use Zustand for queue and UI
state. Implement play, pause, next, previous, seek, volume, mute, shuffle, and
repeat modes (off/all/one). The audio element must remain mounted across route
changes. Handle play() promise rejection, loading, media errors, duration changes,
and track switching correctly.

Implement a small media-storage interface and a local filesystem adapter.
Implement a streaming media endpoint that supports HEAD and single byte ranges:
200 for full content, 206 with correct Content-Range for valid ranges, and 416
for unsatisfiable ranges. Do not read the entire audio file into memory. Add
configurable local media root and a strict path/key validation strategy.

Use only supplied license-cleared test audio. Add backend range tests and
frontend player-store/controller tests. Verify seeking at the beginning, middle,
and end. Run checks, report exact commands/results, and stop after M2.
```

### Prompt 3 — Search

```text
Implement M3 only. Add PostgreSQL-backed search across published tracks,
artists, and albums. Start with PostgreSQL full-text search and appropriate
indexes; add pg_trgm only if needed and explain why. Ensure every query is
parameterized and all results respect publication visibility.

Add GET /api/v1/search with q, page, and page_size inputs and a stable response
shape. Add frontend search with debounce, URL query synchronization, loading,
empty, error, and pagination states. Add tests for exact matches, artist matches,
album matches, no results, pagination, draft exclusion, and unsafe input.
Run all relevant checks and stop after M3.
```

### Prompt 4 — Authentication and security

```text
Implement M4 only. Use opaque cryptographically random server-side sessions.
Store only a hash of each session token in PostgreSQL. Send the raw value only
in an HttpOnly cookie with Secure in production, SameSite=Lax, Path=/, and no
Domain attribute. Add session expiry, revocation, and session rotation on login.
Use Argon2id password hashing through a maintained library.

Implement register, login, logout, and /auth/me. Add CSRF protection for
state-changing cookie-authenticated requests and validate configured Origin
values. Configure CORS for exact allowed origins only. Add rate limiting for
registration/login. Add role-based dependencies for admin routes.
Do not put session credentials in localStorage or sessionStorage.

Add tests for incorrect credentials, session expiry, logout revocation, CSRF,
origin validation, rate limits, and role enforcement. Update the threat model.
Run all relevant checks and stop after M4.
```

### Prompt 5 — Likes, playlists, and listening history

```text
Implement M5 only. Add liked_tracks, playlists, playlist_tracks, and play_events
models/migrations with appropriate foreign keys, uniqueness, ordering, and indexes.
Implement idempotent like/unlike operations; playlist create/read/update/delete;
add/remove/reorder tracks; and recently played.

Derive the current user from the validated session. Enforce playlist ownership
on every private read/write. Make reordering transaction-safe and prevent
invalid/duplicate positions. Record playback events only after a meaningful
threshold; do not send one database write per second. Add frontend library,
liked tracks, playlist detail/editing, and recently played views.

Add tests for cross-user access denial, duplicate likes, duplicate playlist
tracks, reorder correctness, transaction behavior, and event deduplication.
Run all relevant checks and stop after M5.
```

### Prompt 6 — R2 object storage and admin upload

```text
Implement M6 only. Audit the local storage interface and tests first. Add an
R2 adapter through the S3-compatible API without leaking R2-specific code into
catalog or playback services.

Implement admin-only direct-to-R2 upload using short-lived presigned PUT URLs,
random server-generated object keys, upload completion verification, size/type
validation, and track publication validation. Implement short-lived playback
GET URLs for private tracks. Do not log complete signed URLs or expose bucket
credentials. Configure CORS for the exact frontend origin and required methods/
headers. Document the distinction between private presigned URLs and deliberately
public assets on a custom domain.

Verify playback and byte-range seeking against a real test bucket/browser. Do
not assume range support from local tests. Add integration tests where possible;
skip only tests that genuinely require unavailable external credentials and
explain the setup. Do not silently mock the production adapter tests.
Run all relevant checks and stop after M6.
```

### Prompt 7 — Hardening and portfolio release

```text
Implement M7 and M8. First inspect the complete system against the blueprint.
Fix real bugs before adding polish. Add Playwright tests for browse/search,
playback/seek, registration/login, likes, playlist CRUD/reorder, persistence,
and unauthorized admin/private-playlist access.

Review accessibility, keyboard controls, responsive layouts, loading/error
states, rate limits, upload limits, secure headers, logging redaction, CORS,
CSRF, session expiry, and ownership checks. Add basic request-ID structured
logging and safe operational health checks. Verify migrations from an empty DB.

Prepare README setup instructions, environment documentation, architecture
diagram, database/API summary, screenshots, test commands, licensing policy for
catalog audio, and a concise demo script. Remove unused dependencies and fake
placeholder features. Run all checks and provide an honest release-readiness
report, including any remaining limitations. Do not claim a feature works unless
it has been exercised.
```

---

## 18. Definition of portfolio-ready

TuneFlow is ready to publish when:

- A new developer can clone the repository and run it using the README.
- The live demo has an original visual identity and responsive layout.
- The demo catalog contains only audio that is cleared for the intended use.
- Users can browse, search, play, seek, sign in, like tracks, and manage playlists.
- The player persists across route navigation.
- The backend enforces authentication, roles, and resource ownership.
- Audio delivery uses a distinct media-storage layer and has verified range behavior.
- Database migrations, automated tests, CI, and Docker configuration are present.
- The README contains an architecture diagram, setup instructions, screenshots, and known limitations.
- LinkedIn claims describe only features and measurements actually demonstrated.

### Suggested LinkedIn project description

**TuneFlow — Full-Stack Music Streaming Platform**

Designed and developed a full-stack music streaming application using React,
TypeScript, FastAPI, and PostgreSQL. Implemented a persistent browser audio
player, playlist management, search, secure user sessions, and object-storage
based media delivery. Focused on modular backend architecture, HTTP byte-range
playback, database integrity, access control, automated testing, and deployment.

Edit this description to match the features that are actually completed.

---

## 19. Technical references

Use official documentation and re-check compatibility when selecting exact dependency versions:

- FastAPI security and JWT concepts: https://fastapi.tiangolo.com/tutorial/security/oauth2-jwt/
- Cloudflare R2 presigned URLs: https://developers.cloudflare.com/r2/api/s3/presigned-urls/
- Cloudflare R2 S3 compatibility: https://developers.cloudflare.com/r2/get-started/s3/
- MDN HTTP Range Requests: https://developer.mozilla.org/en-US/docs/Web/HTTP/Guides/Range_requests
- PostgreSQL Full Text Search: https://www.postgresql.org/docs/current/textsearch.html
- OWASP Session Management Cheat Sheet: https://cheatsheetseries.owasp.org/cheatsheets/Session_Management_Cheat_Sheet.html

**Implementation note:** The blueprint specifies architectural intent and API behavior, not a frozen dependency lock. At M0, choose currently supported mutually compatible versions, lock them, and record the tested runtime versions in the README and CI.
