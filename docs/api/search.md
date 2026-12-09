# TuneFlow — Search API Reference

**Endpoint:** `GET /api/v1/search`
**Interactive OpenAPI:** Available at `/docs`, `/redoc`, and `/openapi.json` when the FastAPI server is running (unless disabled via FastAPI settings).

---

## 1. Query Parameters

| Parameter | Type | Required | Default | Constraints | Description |
|---|---|---|---|---|---|
| `q` | `string` | No | `""` | `max_length=100` | User search query. NFKC-normalized; empty, whitespace-only, or punctuation-only queries return HTTP `200` with empty buckets. |
| `type` | `string` (enum) | No | `"all"` | `"all" \| "tracks" \| "albums" \| "artists"` | Category scope. `"all"` searches all three buckets; a specific category queries only that bucket. |
| `page` | `integer` | No | `1` | `ge=1` | 1-based page number. |
| `page_size` | `integer` | No | `20` | `ge=1`, `le=50` | Maximum items returned per queried bucket. |

---

## 2. Visibility & Ranking Rules

### Published-Content Visibility
Every search query enforces the same public visibility rules as `CatalogRepository`:
- **Tracks:** Only `tracks.status = 'published'`.
- **Albums:** Only albums having at least one published track (`album_has_published_track()`).
- **Artists:** Only artists credited on at least one published track via `track_artists` or `album_artists` (`artist_has_published_track()`).

Draft tracks, archived tracks, draft-only albums, and artists without published tracks are never returned.

### Relevance Ranking (PostgreSQL `'simple'` Configuration)
Results are sorted by a four-tier SQL `CASE` expression, followed by `ts_rank_cd('{0.1, 0.2, 0.4, 1.0}', search_vector, tsquery) DESC`, and deterministic tie-breakers:

1. **Tier 4 — Exact primary-field match:** Case-insensitive equality on `tracks.title`, `albums.title`, or `artists.name`.
2. **Tier 3 — Primary-field prefix match:** Case-insensitive left-anchored `LIKE` (escaped `\`, `%`, `_`) backed by `text_pattern_ops` indexes.
3. **Tier 2 — Related metadata FTS match:** `ts_filter(search_vector, ...)` excluding Weight `A` (`'{b,c,d}'` for tracks: track artists, album title/album artists, genres; `'{b}'` for albums: album artists). Artist `bio` (Weight `D`) falls into Tier 1.
4. **Tier 1 — General FTS match:** Remaining `search_vector @@ to_tsquery('simple', ...)` matches.

---

## 3. Request & Response Examples

### 3.1 Multi-Category Search (`GET /api/v1/search?q=mira&type=all`)

**Request:**
```http
GET /api/v1/search?q=mira&type=all HTTP/1.1
Accept: application/json
```

**Response (`200 OK`):**
```json
{
  "query": "mira",
  "type": "all",
  "tracks": {
    "items": [
      {
        "id": "b62f5a98-0f1f-4d28-9f91-000000000001",
        "title": "Glass Skyline",
        "duration_ms": 214000,
        "track_number": 1,
        "disc_number": 1,
        "is_explicit": false,
        "artwork_url": null,
        "album": {
          "id": "a1111111-1111-4111-8111-000000000001",
          "title": "Neon Horizons",
          "cover_url": null
        },
        "artists": [
          {
            "id": "9c754aba-ed7e-52df-ad93-9b3a64c35310",
            "name": "Mira Solis",
            "credit_role": "primary",
            "artist_order": 0
          }
        ],
        "genres": [
          {
            "id": "g1111111-1111-4111-8111-000000000001",
            "name": "Electronic",
            "slug": "electronic"
          }
        ]
      }
    ],
    "page": 1,
    "page_size": 20,
    "total": 7
  },
  "albums": {
    "items": [
      {
        "id": "a1111111-1111-4111-8111-000000000001",
        "title": "Neon Horizons",
        "album_type": "album",
        "release_date": "2025-03-14",
        "cover_url": null,
        "artists": [
          {
            "id": "9c754aba-ed7e-52df-ad93-9b3a64c35310",
            "name": "Mira Solis",
            "credit_role": "primary",
            "artist_order": 0
          }
        ]
      }
    ],
    "page": 1,
    "page_size": 20,
    "total": 2
  },
  "artists": {
    "items": [
      {
        "id": "9c754aba-ed7e-52df-ad93-9b3a64c35310",
        "name": "Mira Solis",
        "image_url": null
      }
    ],
    "page": 1,
    "page_size": 20,
    "total": 1
  }
}
```

### 3.2 Track-Only Search (`GET /api/v1/search?q=glass&type=tracks&page=1&page_size=20`)

When `type` is `"tracks"`, `"albums"`, or `"artists"`, only the requested bucket is queried in PostgreSQL; the other two buckets return empty `PaginatedResponse` objects with `items: []`, `page: 1`, `page_size: <requested>`, and `total: 0`.

**Request:**
```http
GET /api/v1/search?q=glass&type=tracks&page=1&page_size=20 HTTP/1.1
Accept: application/json
```

**Response (`200 OK`):**
```json
{
  "query": "glass",
  "type": "tracks",
  "tracks": {
    "items": [
      {
        "id": "b62f5a98-0f1f-4d28-9f91-000000000001",
        "title": "Glass Skyline",
        "duration_ms": 214000,
        "track_number": 1,
        "disc_number": 1,
        "is_explicit": false,
        "artwork_url": null,
        "album": {
          "id": "a1111111-1111-4111-8111-000000000001",
          "title": "Neon Horizons",
          "cover_url": null
        },
        "artists": [
          {
            "id": "9c754aba-ed7e-52df-ad93-9b3a64c35310",
            "name": "Mira Solis",
            "credit_role": "primary",
            "artist_order": 0
          }
        ],
        "genres": [
          {
            "id": "g1111111-1111-4111-8111-000000000001",
            "name": "Electronic",
            "slug": "electronic"
          }
        ]
      }
    ],
    "page": 1,
    "page_size": 20,
    "total": 1
  },
  "albums": {
    "items": [],
    "page": 1,
    "page_size": 20,
    "total": 0
  },
  "artists": {
    "items": [],
    "page": 1,
    "page_size": 20,
    "total": 0
  }
}
```

### 3.3 Album-Only Search (`GET /api/v1/search?q=neon&type=albums`)

**Request:**
```http
GET /api/v1/search?q=neon&type=albums HTTP/1.1
Accept: application/json
```

**Response (`200 OK`):**
```json
{
  "query": "neon",
  "type": "albums",
  "tracks": {
    "items": [],
    "page": 1,
    "page_size": 20,
    "total": 0
  },
  "albums": {
    "items": [
      {
        "id": "a1111111-1111-4111-8111-000000000001",
        "title": "Neon Horizons",
        "album_type": "album",
        "release_date": "2025-03-14",
        "cover_url": null,
        "artists": [
          {
            "id": "9c754aba-ed7e-52df-ad93-9b3a64c35310",
            "name": "Mira Solis",
            "credit_role": "primary",
            "artist_order": 0
          }
        ]
      }
    ],
    "page": 1,
    "page_size": 20,
    "total": 1
  },
  "artists": {
    "items": [],
    "page": 1,
    "page_size": 20,
    "total": 0
  }
}
```

---

## 4. Pagination & Empty Query Behavior

- **Pagination Metadata:** Each bucket returns `{ items, page, page_size, total }`. When `(page - 1) * page_size >= total`, `items` is `[]` and `total` reflects the true match count.
- **Empty / Whitespace / Punctuation-Only Queries:** `SearchService` short-circuits before executing any PostgreSQL search query and returns `200 OK` with `items: []`, `total: 0` across all buckets.

---

## 5. Error Responses

All errors use the unified `ErrorResponse` envelope:

### `422 Unprocessable Entity` (`validation_error`)
Triggered when `len(q) > 100`, `page < 1`, `page_size < 1` or `> 50`, or `type` is outside `"all" | "tracks" | "albums" | "artists"`:
```json
{
  "error": {
    "code": "validation_error",
    "message": "query.page_size: Input should be less than or equal to 50",
    "request_id": "2d8e4b6c-90d4-4a57-b3af-874f6308d421"
  }
}
```

### `500 Internal Server Error` (`internal_server_error`)
Unexpected failures return a generic envelope without exposing SQL, stack traces, or credentials:
```json
{
  "error": {
    "code": "internal_server_error",
    "message": "An unexpected error occurred",
    "request_id": "2d8e4b6c-90d4-4a57-b3af-874f6308d421"
  }
}
```
