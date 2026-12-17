# TuneFlow — Milestone M3 Architecture: PostgreSQL Full-Text Music Search

**Milestone:** M3 — PostgreSQL Full-Text Search (M3.1–M3.5 Complete)  
**Baseline:** `main` @ `05e0a67` *(M3 implemented in `2686afe`–`7be8c1a`; current repo baseline `13e009e`)*  
**Status:** Historical Milestone Spec (Implemented & Published; see [implementation-roadmap.md](implementation-roadmap.md))
**References:**
- [implementation-roadmap.md](implementation-roadmap.md)
- [architecture-decisions.md](architecture-decisions.md)
- [m2-implementation-plan.md](m2-implementation-plan.md)
- [Search API Reference](api/search.md)
- [M3 Release Preparation Notes](releases/m3.md)

---

## 1. Architectural Goals & Design Constraints

1. **PostgreSQL-native FTS:** Use PostgreSQL `TSVECTOR` + `GIN` indexes (no Elasticsearch, OpenSearch, or external search daemon in MVP, per ADR-001).
2. **Public Visibility Invariant:** Draft and archived tracks—and albums/artists with zero published tracks—must never appear in search results, matching `CatalogRepository` (`status = 'published'`, `_album_has_published_track()`, `_artist_has_published_track()`).
3. **Relevance & Prefix Support:** Prioritize exact title/name matches over prefix matches, and prefix matches over general full-text matches, with weighted field relevance.
4. **Transactional Consistency:** Catalog mutations (track/album/artist titles, credits, genres) must update search vectors in the **same database transaction** so search results are never stale after a commit.
5. **Safe Query Handling:** Empty/whitespace/punctuation-only queries, long inputs, and SQL-injection or `tsquery`-syntax payloads must never raise 500 errors or SQL syntax errors.
6. **Persistent Playback Preservation:** Searching, filtering, paginating, and navigating from search results to `/album/:albumId` or `/artist/:artistId` must never unmount `<audio>` or interrupt the Zustand `playerStore` queue.

---

## 2. Architecture Diagrams

### 2.1 Search Query & Ranking Flow

```mermaid
sequenceDiagram
  autonumber
  actor User
  participant UI as SearchPage (/search)
  participant RQ as TanStack Query
  participant API as GET /api/v1/search
  participant Svc as SearchService
  participant Repo as SearchRepository
  participant PG as PostgreSQL (GIN + B-tree)

  User->>UI: Types query (300ms debounce) / selects tab or page
  UI->>UI: Sync URL ?q=...&type=...&page=...
  UI->>RQ: useSearchQuery({ q, type, page, pageSize })
  RQ->>API: GET /api/v1/search?q=mira&type=all&page=1&page_size=20
  API->>Svc: Validate params & normalize/sanitize query
  alt Empty or zero valid lexemes
    Svc-->>API: Empty SearchResponse (200 OK)
  else Valid tokens
    Svc->>Repo: search(normalized_q, prefix_tsquery, type, page, page_size)
    Repo->>PG: Parameterized queries (exact > prefix > FTS GIN) + published filters
    PG-->>Repo: Ranked rows + total counts per category
    Repo-->>Svc: Domain models + totals
    Svc-->>API: SearchResponse (TrackSummary, AlbumSummary, ArtistSummary)
  end
  API-->>RQ: 200 JSON
  RQ-->>UI: Render Artists, Albums, Tracks (TrackRow + AlbumCard)
```

### 2.2 Transactional Search Vector Synchronization Flow

```mermaid
flowchart LR
  subgraph Tx["Single PostgreSQL Transaction (AsyncSession)"]
    Mut["Catalog Write / Seed / Future M6 Admin CRUD"] --> Hook{"Which entity changed?"}
    Hook -->|"Track title / album_id / track_genres / track_artists"| T["recompute_tracks_search_vectors(session, track_ids)"]
    Hook -->|"Genre name"| G["sync_after_genre_change(session, genre_id)"]
    G --> T
    Hook -->|"Album title / album_artists"| A["recompute_albums_search_vectors(session, album_ids)"]
    A --> T
    Hook -->|"Artist name / bio"| Ar["recompute_artist_search_vector(session, artist_id)"]
    Ar --> A
    Ar --> T
  end
  Tx --> Commit["COMMIT (Atomic visibility)"]
```

---

## 3. Search Document Design Decision

### 3.1 Decision: Separate Entity-Scoped `TSVECTOR` Columns (`tracks`, `albums`, `artists`)

After inspecting `backend/app/models/catalog.py` (`Artist`, `Album`, `AlbumArtist`, `Track`, `TrackArtist`, `Genre`, `TrackGenre`), we evaluated two options:

| Option | Description | Pros | Cons | Verdict |
|---|---|---|---|---|
| **A. Single `tracks.search_vector` only** | Store track + album + artist + genre text only on `tracks`, and use `ILIKE` or `GROUP BY` for albums/artists. | Fewer columns/indexes. | Cannot use GIN FTS for album/artist categories; misses artists credited only via `album_artists`; awkward exact-match ranking and pagination for albums/artists. | **Rejected** |
| **B. Entity-scoped `TSVECTOR` + GIN on `tracks`, `albums`, and `artists`** | Each searchable entity has its own `search_vector` column and GIN index, enriched with its related credits/metadata. | Fast GIN-indexed FTS for all 3 categories; clean per-category exact/prefix/FTS ranking; exact per-category `total` pagination; zero cross-entity grouping hacks. | 3 `TSVECTOR` columns + 3 GIN indexes; indexer cascades artist/album updates to child rows. | **Selected** |

### 3.2 Document Composition & Weights

Each `TSVECTOR` uses PostgreSQL weights (`A` highest, `D` lowest) built with `setweight(to_tsvector('simple', coalesce(..., '')), '<weight>')`:

| Table | Weight `A` (1.0) | Weight `B` (0.4) | Weight `C` (0.2) | Weight `D` (0.1) |
|---|---|---|---|---|
| **`tracks.search_vector`** | `tracks.title` | Track-level credited artist names (`track_artists` → `artists.name`) | `albums.title` + album-level credited artist names (`album_artists` → `artists.name`) | Genre names (`track_genres` → `genres.name`) |
| **`albums.search_vector`** | `albums.title` | Album-level credited artist names (`album_artists` → `artists.name`) | — | — |
| **`artists.search_vector`** | `artists.name` | — | — | `artists.bio` |

> [!NOTE]
> **Track Credit Rule:** Track search documents include **both** track-level artist credits (`track_artists`, Weight `B`) and album-level artist credits (`album_artists`, Weight `C`). Album-level credits supplement—never replace—track-level credits, ensuring track-level credits carry higher relevance than contextual album-level credits.

> [!NOTE]
> **Text Search Configuration (`'simple'`):**
> Music catalogs are dominated by proper nouns, coined artist names (e.g., *Mira Solis*, *Kaelen Vance*), and non-English titles. PostgreSQL's `'english'` stemmer mutates proper nouns (e.g., *Solis* → `soli`). TuneFlow **strictly uses PostgreSQL's `'simple'` configuration** (no English stemming); prefix matching (`:*`) handles inflections such as `light` matching `lights`.

---

## 4. Query Normalization, Prefix Matching, Ranking & Safety

### 4.1 Normalization & Sanitization Pipeline (`backend/app/modules/search/query.py`)

1. **Unicode & Whitespace Normalization:**
   - Apply `unicodedata.normalize("NFKC", raw_query)`.
   - Strip leading/trailing whitespace and collapse internal runs (`re.sub(r"\s+", " ", q).strip()`).
2. **Token Extraction for `tsquery`:**
   - Extract alphanumeric/Unicode word tokens via `re.findall(r"[^\W_]+", normalized, flags=re.UNICODE)`.
   - Cap at **10 tokens** (`MAX_SEARCH_TOKENS = 10`) to bound query plan complexity.
   - If zero tokens remain (e.g., `""`, `"   "`, `"---"`, `"!@#"`), short-circuit in `SearchService` and return empty `200 OK` results without hitting PostgreSQL.
3. **Prefix `tsquery` Construction:**
   - Format each sanitized token as `f"{token}:*"` and join with `" & "` (AND semantics: all entered terms must match, with prefix matching on every term).
   - Example: `"mira sol"` → `"mira:* & sol:*"` passed as a **bound parameter** to `func.to_tsquery("simple", prefix_tsquery)`.
   - Because all `tsquery` operators (`&`, `|`, `!`, `(`, `)`, `:`, `*`, `'`, `\`) are stripped by token extraction, `to_tsquery` cannot raise syntax errors or suffer `tsquery` injection.
4. **LIKE Escaping for Exact/Prefix Tiering:**
   - Escape `\`, `%`, and `_` in `normalized.lower()` before constructing `f"{escaped}%"` for `LIKE ... ESCAPE '\'`.

### 4.2 Four-Tier Relevance Ranking (Implemented in M3.2)

For each entity (`Track`, `Album`, `Artist`), matching rows satisfy the entity's published-visibility filter (`Track.status == "published"`, `album_has_published_track()`, `artist_has_published_track()`) AND match `lower(primary_field) = :exact_lower OR lower(primary_field) LIKE :prefix_like ESCAPE '\' OR search_vector @@ to_tsquery('simple', :prefix_tsquery)`. Each matched row is assigned a single SQL `CASE` tier:

1. **Tier 4 — Exact Match (Highest):** Case-insensitive exact match on primary field (`lower(primary_field) = :exact_lower`).
2. **Tier 3 — Prefix Match:** Case-insensitive prefix match on primary field (`lower(primary_field) LIKE :prefix_like ESCAPE '\'`), backed by `text_pattern_ops` functional indexes.
3. **Tier 2 — Related Metadata FTS Match:** Weighted FTS match excluding primary Weight `A` via `ts_filter`:
   - **Tracks:** `ts_filter(search_vector, '{b,c,d}'::"char"[]) @@ tsquery` (track-level artist credits `B`, album title & album-level artist credits `C`, genres `D`).
   - **Albums:** `ts_filter(search_vector, '{b}'::"char"[]) @@ tsquery` (album-level artist credits `B`).
   - **Artists:** Not applicable (artist `bio` Weight `D` falls into Tier 1 general FTS).
4. **Tier 1 — General FTS Match:** Remaining `search_vector @@ tsquery` matches (such as non-prefix primary title/name tokens or `artists.bio`).
5. **Order Clause:**
   - `tier DESC` (`4 > 3 > 2 > 1`)
   - `ts_rank_cd('{0.1, 0.2, 0.4, 1.0}'::float4[], search_vector, tsquery) DESC` (PostgreSQL `D, C, B, A` weights)
   - Deterministic tie-breakers:
     - Tracks: `Track.created_at DESC, Track.id ASC`
     - Albums: `Album.release_date DESC NULLS LAST, Album.title ASC, Album.id ASC`
     - Artists: `Artist.name ASC, Artist.id ASC`

### 4.3 Query Architecture, Security & Known Limitations

- **Search Repository (`backend/app/modules/search/repository.py`):** Runs `COUNT(*)` first with identical matching + visibility filters; skips the `SELECT` + `selectinload(...)` round trip when `total == 0` or `(page - 1) * page_size >= total`.
- **Security:** All user inputs pass through `parse_search_query()` (`NFKC` normalization, `[^\W_]+` token extraction capped at `MAX_SEARCH_TOKENS = 10`, LIKE `\`, `%`, `_` escaping) and SQLAlchemy bound parameters.
- **Known Limitations (MVP Scope):**
  - No typo tolerance / fuzzy matching (`pg_trgm` deferred post-MVP).
  - `'simple'` configuration means morphological stemming (e.g., `"running"` -> `"run"`) is intentionally absent in favor of proper-noun fidelity and prefix matching.
  - Queries consisting solely of punctuation (with zero Unicode word tokens) short-circuit to empty results (`200 OK`) rather than scanning raw punctuation titles.

### 4.3 Indexing Strategy & Performance

- **GIN Indexes** on `tracks(search_vector)`, `albums(search_vector)`, `artists(search_vector)` accelerate `@@` FTS predicates.
- **B-tree Functional Indexes** (`text_pattern_ops`) on `lower(title)` (`tracks`, `albums`) and `lower(name)` (`artists`) accelerate exact (`=`) and prefix (`LIKE 'foo%'`) tier evaluation.
- **No N+1 Queries:** Matching page IDs are fetched with `selectinload(...)` matching `CatalogRepository` (`Track.album`, `Track.artist_credits`, `Track.track_genres`; `Album.artist_credits`).

---

## 5. Transactional Index Synchronization

### 5.1 Application-Layer Indexer (`backend/app/modules/search/indexer.py`)

All catalog writes (current `seed.py`, test fixtures, and future M6 `admin` endpoints) execute inside an `AsyncSession` transaction and invoke indexer helpers **before `commit()`**:

- `recompute_tracks_search_vectors(session: AsyncSession, track_ids: Sequence[uuid.UUID]) -> None`
- `recompute_albums_search_vectors(session: AsyncSession, album_ids: Sequence[uuid.UUID]) -> None`
- `recompute_artists_search_vectors(session: AsyncSession, artist_ids: Sequence[uuid.UUID]) -> None`
- Cascade helpers:
  - `sync_after_track_change(session, track_id)` → recomputes that track.
  - `sync_after_album_change(session, album_id)` → recomputes that album + all tracks with `Track.album_id == album_id`.
  - `sync_after_artist_change(session, artist_id)` → recomputes that artist + all albums in `album_artists` + all tracks in `track_artists` (and tracks on those albums).
  - `sync_after_genre_change(session, genre_id)` → recomputes all tracks associated with that genre via `track_genres` (returning the updated row count).

Each `recompute_*` function executes a single set-based `UPDATE ... SET search_vector = ...` statement using SQL subqueries (`string_agg`), ensuring:
- **Atomicity:** Rolled back automatically if the enclosing transaction fails.
- **Concurrency Safety:** PostgreSQL locks the updated target rows for the duration of the transaction and evaluates `SET` against the transaction's committed + in-tx state, preventing stale overwrites between concurrent catalog updates.

### 5.2 Operational Backfill (`backend/scripts/reindex_search.py`)

A standalone idempotent CLI script (`python -m scripts.reindex_search`) recomputes all `artists`, `albums`, and `tracks` search vectors in batches for migration recovery or manual verification.

---

## 6. API Contract (`GET /api/v1/search`)

Follows existing conventions in `backend/app/modules/catalog/router.py`, `schemas.py`, and `app/core/errors.py`.

### 6.1 Request

```http
GET /api/v1/search?q=mira&type=all&page=1&page_size=20
```

| Parameter | Type | Default | Constraints | Behavior |
|---|---|---|---|---|
| `q` | `string` | `""` | `max_length=100` | Search query; empty/whitespace/punctuation-only returns empty `200 OK` |
| `type` | `enum` | `"all"` | `"all" \| "tracks" \| "albums" \| "artists"` | `"all"` queries all 3 buckets; specific type queries/paginates only that bucket |
| `page` | `int` | `1` | `ge=1` | 1-based page number |
| `page_size` | `int` | `20` | `ge=1, le=50` | Items per page (matches `/tracks`, `/albums`, `/artists` `le=50` cap) |

### 6.2 Response (`200 OK`)

Reuses `PaginatedResponse[T]`, `TrackSummary`, `AlbumSummary`, and `ArtistSummary` from `app/modules/catalog/schemas.py`:

```json
{
  "query": "mira",
  "type": "all",
  "tracks": {
    "items": [ /* TrackSummary[] */ ],
    "page": 1,
    "page_size": 20,
    "total": 4
  },
  "albums": {
    "items": [ /* AlbumSummary[] */ ],
    "page": 1,
    "page_size": 20,
    "total": 2
  },
  "artists": {
    "items": [ /* ArtistSummary[] */ ],
    "page": 1,
    "page_size": 20,
    "total": 1
  }
}
```

- When `type` is `"tracks"`, `"albums"`, or `"artists"`, only the requested bucket is queried; the other two buckets return `{ "items": [], "page": 1, "page_size": <page_size>, "total": 0 }`.

### 6.3 Error Responses

All errors use the standard `ErrorResponse` envelope (`{ "error": { "code", "message", "request_id" } }`):
- `422 Unprocessable Entity` (`validation_error`): `len(q) > 100`, `page < 1`, `page_size < 1` or `> 50`, or invalid `type`.
- `500 Internal Server Error` (`internal_server_error`): Unexpected DB failure (no SQL or stack trace leaked).

---

## 7. Frontend Architecture (`frontend/src/features/search/`, Implemented in M3.3)

### 7.1 Routing, Mobile Navigation & URL State

- `frontend/src/app/routes.tsx` wires `/search` to `<SearchPage />` inside `<AppShell />`.
- `frontend/src/app/AppShell.tsx` preserves the desktop sidebar `<NavLink to="/search">` and adds a mobile header `<NavLink to="/search" aria-label="Search">` (`md:hidden`) with active route styling and focus-visible ring.
- URL search params (`useSearchParams`): `?q=<string>&type=<all|tracks|albums|artists>&page=<number>`.
- Local `inputValue` updates immediately on keystrokes, syncs with `urlQuery` for browser Back/Forward navigation, and debounces `300ms` before updating `q` in URL params (`{ replace: true }`, resetting `page` to `1`).
- Category switching and pagination push history entries (`{ replace: false }`) and reset `page` to `1` on category change.

### 7.2 API Hook & Components

- `frontend/src/shared/api/search.ts`: Defines `SearchType`, `ArtistSummary`, `PaginatedResponse<T>`, `SearchResponse` (reusing `TrackSummary` and `AlbumSummary` from `catalog.ts`), and `useSearchQuery({ q, type, page, pageSize })` via `apiGet` (`queryKey: ["catalog", "search", { q, type, page, pageSize }]`, `enabled: normalizedQ.length > 0`, preserving `placeholderData` only when `(q, type)` match so category/query switches never flash stale results).
- `frontend/src/features/search/ArtistCard.tsx`: Responsive card matching `AlbumCard` styling, rendering circular artwork (with `UserRound` fallback when `image_url` is `null`), `artist.name`, and link to `/artist/${artist.id}`.
- `frontend/src/features/search/SearchPage.tsx`:
  - Search input (`role="search"`) with clear button (`aria-label="Clear search"`).
  - Category filter tabs (`All`, `Tracks`, `Albums`, `Artists`) using `role="tab"` / `aria-selected` plus WAI-ARIA `ArrowRight`/`ArrowLeft`/`Home`/`End` keyboard navigation.
  - **Initial state** (empty `q`): renders `EmptyState` prompt without firing an API request.
  - **Loading state**: `Skeleton` placeholders (`aria-label="Searching catalog"`, `aria-busy="true"`).
  - **Error state**: reuses `ErrorState` from `@/shared/ui/States` with `Retry` (`refetch()`).
  - **No-results & category-empty states**: `"No results found for \"...\""` with Clear search action, plus category-specific empty prompt with `"Show all categories"` / `"Clear search"`, and out-of-range page notice (`"Go to page 1"`) when `total > 0` and `items.length === 0`.
  - **Results state**:
    - `"all"` mode (`pageSize = 6` preview per bucket): renders Artists (`ArtistCard`), Albums (`AlbumCard`), and Tracks (`TrackRow` with `queue={tracks}`) plus `"View all (N)"` buttons when `total > items.length`.
    - Single-category mode (`pageSize = 20`): renders `PaginationControls` (`Previous`, `Page X of Y`, `Next`, `"Showing A–B of N results"`) hidden when `total <= pageSize`.

### 7.3 Persistent Player & Queue Preservation

- `PlayerBar` and the single `<audio>` element remain mounted in `AppShell.tsx` `<footer>` outside `<Outlet />`.
- Clicking Play on a `TrackRow` in `SearchPage` calls `playerStore.playTrack(track, tracks)` without creating a second `<audio>` element or resetting playback across `/search` ↔ `/album/:id` ↔ `/artist/:id` navigation.

---

## 8. Testing, Hardening & CI Coverage (M3.1–M3.4)

- **Backend Unit & Integration Tests (Pytest + PostgreSQL 16):**
  - `tests/unit/test_search_query.py`: 18 unit tests covering Unicode NFKC normalization, token extraction, `MAX_SEARCH_TOKENS` cap, prefix `tsquery` generation, LIKE escaping, and adversarial inputs.
  - `tests/integration/test_migrations.py`: Alembic `0001` -> `0002` upgrade, backfill of pre-existing rows, `downgrade` -> `base`, and re-upgrade checks.
  - `tests/integration/test_search_indexer.py`: 11 integration tests covering weights/dual credits, track/album/artist/genre synchronization, association add/remove, empty relationships, rollback, batching, concurrency, `seed_catalog`, and `reindex_all_search_vectors`.
  - `tests/api/test_search.py`: 10 API tests covering 4-tier ranking, metadata/bio/genre matching, visibility exclusion, pagination, validation (`422`), SQLi/malformed inputs, literal LIKE escaping, Unicode NFKC, and short-circuiting.
- **Frontend Unit & Component Tests (Vitest + RTL):**
  - `frontend/src/features/search/SearchPage.test.tsx`: 12 tests covering empty state, 300ms debounce, unmount cleanup, URL hydration, Back/Forward history, category/query page resets, `View all`, stale/in-flight safety, error/retry, keyboard tabs, and persistent `<audio>` playback across navigation.
- **Playwright E2E (`frontend/e2e/search.spec.ts` & `frontend/e2e/player.spec.ts`):** Runs against real FastAPI + PostgreSQL 16 + seeded catalog + Vite preview (`playwright.config.ts`, automatically discovered by `.github/workflows/ci.yml` `e2e` job):
  - Empty initialization (`0` search requests, `AppShell`/`PlayerBar` mounted).
  - Real seeded searches for artist, album, track, genre, and draft/archived exclusion.
  - Category tabs, `View all (7)`, 300ms debounce (single network call), Enter/Clear, direct URL hydration, and browser Back/Forward history.
  - No-results, empty category, controlled `500` error + Retry recovery against real backend, multi-page URL pagination (`page=2` -> `page=1`), and clearing failed searches.
  - `SEARCH -> PLAY -> ALBUM -> SEARCH -> ARTIST` continuity verifying the exact same `<audio>` DOM element stays mounted and advancing.
  - Responsive layouts (`375px`, `768px`, `1280px`) with zero horizontal overflow and keyboard tab navigation.
