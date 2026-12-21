import json
import uuid
from datetime import UTC, date, datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import ValidationError

from app.modules.catalog.schemas import AlbumRef, ArtistCredit, GenreRead, TrackSummary
from app.modules.playback import schemas as playback_schemas
from app.modules.playback.schemas import (
    PlaybackUrlResponse,
    PlayEventCreateRequest,
    PlayEventRead,
    PlayEventRecordResponse,
    RecentlyPlayedItem,
)

FIXED_NOW = datetime(2026, 12, 21, 15, 0, 0, tzinfo=UTC)
ALL_ALLOWED_SOURCES = (
    "home",
    "album",
    "artist",
    "search",
    "playlist",
    "liked",
    "recently_played",
    "queue",
    "player",
)


def _sample_track_summary() -> TrackSummary:
    return TrackSummary(
        id=uuid.uuid4(),
        title="Signal Bloom",
        duration_ms=215_000,
        track_number=1,
        disc_number=1,
        is_explicit=False,
        artwork_url=None,
        album=AlbumRef(id=uuid.uuid4(), title="Night Horizons", cover_url=None),
        artists=[
            ArtistCredit(
                id=uuid.uuid4(),
                name="Mira Solis",
                credit_role="primary",
                artist_order=0,
            )
        ],
        genres=[GenreRead(id=uuid.uuid4(), name="Electronic", slug="electronic")],
    )


def _valid_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "track_id": str(uuid.uuid4()),
        "idempotency_key": "play_event-0123",
        "played_ms": 30_000,
        "started_at": FIXED_NOW.isoformat(),
    }
    payload.update(overrides)
    return payload


@pytest.fixture
def frozen_now(monkeypatch: pytest.MonkeyPatch) -> datetime:
    monkeypatch.setattr(playback_schemas, "_utc_now", lambda: FIXED_NOW)
    return FIXED_NOW


# ---------------------------------------------------------------------------
# PlayEventCreateRequest — basic shape & extra/missing fields
# ---------------------------------------------------------------------------


def test_create_request_valid_with_default_source(frozen_now: datetime) -> None:
    track_id = uuid.uuid4()
    req = PlayEventCreateRequest.model_validate(
        {
            "track_id": str(track_id),
            "idempotency_key": "AbCd_0123-xyz",
            "played_ms": 30_000,
            "started_at": frozen_now,
        }
    )
    assert req.track_id == track_id
    assert req.idempotency_key == "AbCd_0123-xyz"
    assert req.played_ms == 30_000
    assert req.started_at == frozen_now
    assert req.started_at.tzinfo is UTC
    assert req.source is None


@pytest.mark.parametrize(
    "extra_field",
    [
        {"ended_at": FIXED_NOW.isoformat()},
        {"user_id": str(uuid.uuid4())},
        {"created_at": FIXED_NOW.isoformat()},
        {"unexpected": "value"},
    ],
)
def test_create_request_rejects_extra_fields(
    frozen_now: datetime,
    extra_field: dict[str, Any],
) -> None:
    payload = _valid_payload(**extra_field)
    with pytest.raises(ValidationError) as exc_info:
        PlayEventCreateRequest.model_validate(payload)
    assert exc_info.value.errors()[0]["type"] == "extra_forbidden"


@pytest.mark.parametrize(
    "missing_field",
    ["track_id", "idempotency_key", "played_ms", "started_at"],
)
def test_create_request_rejects_missing_required_fields(
    frozen_now: datetime,
    missing_field: str,
) -> None:
    payload = _valid_payload()
    payload.pop(missing_field)
    with pytest.raises(ValidationError) as exc_info:
        PlayEventCreateRequest.model_validate(payload)
    assert exc_info.value.errors()[0]["type"] == "missing"
    assert exc_info.value.errors()[0]["loc"] == (missing_field,)


# ---------------------------------------------------------------------------
# PlayEventCreateRequest — idempotency_key
# ---------------------------------------------------------------------------


def test_idempotency_key_trims_and_accepts_length_boundaries(frozen_now: datetime) -> None:
    min_key = PlayEventCreateRequest.model_validate(_valid_payload(idempotency_key="  Ab12_-xy  "))
    assert min_key.idempotency_key == "Ab12_-xy"
    assert len(min_key.idempotency_key) == 8

    raw_64 = "A1_-" * 16
    max_key = PlayEventCreateRequest.model_validate(
        _valid_payload(idempotency_key=f"\t {raw_64} \n")
    )
    assert max_key.idempotency_key == raw_64
    assert len(max_key.idempotency_key) == 64


@pytest.mark.parametrize(
    "bad_key",
    [
        "",
        "   ",
        "\t\n ",
        "a" * 7,
        "  " + ("a" * 7) + "  ",
        "a" * 65,
        "  " + ("a" * 65) + "  ",
        "bad key1",
        "bad!key1",
        "bad@key1",
        "bad.key1",
        "bad/key1",
        "bad:key1",
        "abcd\nefgh",
        "café_1234",
        12345678,
        True,
        None,
    ],
)
def test_idempotency_key_rejects_invalid_values(
    frozen_now: datetime,
    bad_key: Any,
) -> None:
    with pytest.raises(ValidationError):
        PlayEventCreateRequest.model_validate(_valid_payload(idempotency_key=bad_key))


# ---------------------------------------------------------------------------
# PlayEventCreateRequest — played_ms
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("valid_ms", [0, 1, 30_000, 240_000])
def test_played_ms_accepts_zero_and_positive_ints(
    frozen_now: datetime,
    valid_ms: int,
) -> None:
    req = PlayEventCreateRequest.model_validate(_valid_payload(played_ms=valid_ms))
    assert req.played_ms == valid_ms
    assert type(req.played_ms) is int


@pytest.mark.parametrize("bad_ms", [-1, -30_000, True, False, 100.0, 100.5, "100", None])
def test_played_ms_rejects_negative_booleans_floats_and_strings(
    frozen_now: datetime,
    bad_ms: Any,
) -> None:
    with pytest.raises(ValidationError):
        PlayEventCreateRequest.model_validate(_valid_payload(played_ms=bad_ms))


def test_played_ms_strict_json_validation(frozen_now: datetime) -> None:
    accepted = PlayEventCreateRequest.model_validate_json(json.dumps(_valid_payload(played_ms=0)))
    assert accepted.played_ms == 0

    for bad_ms in (True, False, 10.0, "10"):
        with pytest.raises(ValidationError):
            PlayEventCreateRequest.model_validate_json(json.dumps(_valid_payload(played_ms=bad_ms)))


# ---------------------------------------------------------------------------
# PlayEventCreateRequest — started_at
# ---------------------------------------------------------------------------


def test_started_at_normalizes_equivalent_offsets_to_utc(frozen_now: datetime) -> None:
    ist = timezone(timedelta(hours=5, minutes=30))
    edt = timezone(timedelta(hours=-4))
    expected_utc = datetime(2026, 12, 21, 14, 45, 0, tzinfo=UTC)

    from_z = PlayEventCreateRequest.model_validate(
        _valid_payload(started_at="2026-12-21T14:45:00Z")
    )
    from_ist_str = PlayEventCreateRequest.model_validate(
        _valid_payload(started_at="2026-12-21T20:15:00+05:30")
    )
    from_edt_dt = PlayEventCreateRequest.model_validate(
        _valid_payload(started_at=expected_utc.astimezone(edt))
    )
    from_ist_dt = PlayEventCreateRequest.model_validate(
        _valid_payload(started_at=expected_utc.astimezone(ist))
    )

    for req in (from_z, from_ist_str, from_edt_dt, from_ist_dt):
        assert req.started_at == expected_utc
        assert req.started_at.tzinfo is UTC
        assert req.started_at.utcoffset() == timedelta(0)


@pytest.mark.parametrize(
    "started_at",
    [
        FIXED_NOW - timedelta(days=7),
        FIXED_NOW - timedelta(days=7) + timedelta(microseconds=1),
        FIXED_NOW,
        FIXED_NOW + timedelta(minutes=5) - timedelta(microseconds=1),
        FIXED_NOW + timedelta(minutes=5),
        (FIXED_NOW - timedelta(days=7)).astimezone(timezone(timedelta(hours=5, minutes=30))),
        (FIXED_NOW + timedelta(minutes=5)).astimezone(timezone(timedelta(hours=-4))),
    ],
)
def test_started_at_accepts_within_and_exact_boundary_values(
    frozen_now: datetime,
    started_at: datetime,
) -> None:
    req = PlayEventCreateRequest.model_validate(_valid_payload(started_at=started_at))
    assert req.started_at == started_at.astimezone(UTC)
    assert req.started_at.tzinfo is UTC


@pytest.mark.parametrize(
    "out_of_range",
    [
        FIXED_NOW - timedelta(days=7) - timedelta(microseconds=1),
        FIXED_NOW - timedelta(days=7, seconds=1),
        FIXED_NOW + timedelta(minutes=5) + timedelta(microseconds=1),
        FIXED_NOW + timedelta(minutes=5, seconds=1),
    ],
)
def test_started_at_rejects_outside_boundaries(
    frozen_now: datetime,
    out_of_range: datetime,
) -> None:
    with pytest.raises(ValidationError):
        PlayEventCreateRequest.model_validate(_valid_payload(started_at=out_of_range))


@pytest.mark.parametrize(
    "bad_started_at",
    [
        datetime(2026, 12, 21, 15, 0, 0),
        "2026-12-21T15:00:00",
        "2026-12-21",
        "not-a-timestamp",
        date(2026, 12, 21),
        1_797_865_200,
        1_797_865_200.5,
        True,
        False,
        None,
        [],
        {},
    ],
)
def test_started_at_rejects_naive_and_invalid_types(
    frozen_now: datetime,
    bad_started_at: Any,
) -> None:
    with pytest.raises(ValidationError):
        PlayEventCreateRequest.model_validate(_valid_payload(started_at=bad_started_at))


@pytest.mark.parametrize(
    "numeric_started_at",
    [
        "1797865200",
        "1797865200.5",
        "1797865200.123456",
        "+1797865200",
        "1797865200000",
        "1.80e+09",
        "1700000000",
        "0",
        "-1",
        "1797865200.",
        "00001797865200",
        "+1.7978652e9",
    ],
)
def test_started_at_rejects_numeric_epoch_strings(
    frozen_now: datetime,
    numeric_started_at: str,
) -> None:
    payload = _valid_payload(started_at=numeric_started_at)

    with pytest.raises(ValidationError) as py_exc:
        PlayEventCreateRequest.model_validate(payload)
    py_err = py_exc.value.errors()[0]
    assert py_err["loc"] == ("started_at",)
    assert py_err["type"] == "value_error"
    assert "not a number" in py_err["msg"]

    with pytest.raises(ValidationError) as json_exc:
        PlayEventCreateRequest.model_validate_json(json.dumps(payload))
    json_err = json_exc.value.errors()[0]
    assert json_err["loc"] == ("started_at",)
    assert json_err["type"] == "value_error"
    assert "not a number" in json_err["msg"]


def test_started_at_iso_strings_normalize_in_python_and_json(frozen_now: datetime) -> None:
    expected_utc = datetime(2026, 12, 21, 15, 0, 0, tzinfo=UTC)
    for raw_ts in (
        "2026-12-21T15:00:00Z",
        "2026-12-21T20:30:00+05:30",
        "2026-12-21T11:00:00-04:00",
    ):
        payload = _valid_payload(started_at=raw_ts)
        py_req = PlayEventCreateRequest.model_validate(payload)
        json_req = PlayEventCreateRequest.model_validate_json(json.dumps(payload))
        assert py_req.started_at == expected_utc
        assert py_req.started_at.tzinfo is UTC
        assert json_req.started_at == expected_utc
        assert json_req.started_at.tzinfo is UTC


# ---------------------------------------------------------------------------
# PlayEventCreateRequest — source
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("source", [*ALL_ALLOWED_SOURCES, None])
def test_source_accepts_exact_allowed_values_and_none(
    frozen_now: datetime,
    source: str | None,
) -> None:
    req = PlayEventCreateRequest.model_validate(_valid_payload(source=source))
    assert req.source == source


@pytest.mark.parametrize("bad_source", ["HOME", " home ", "", "radio", "discover", 123])
def test_source_rejects_invalid_values(
    frozen_now: datetime,
    bad_source: Any,
) -> None:
    with pytest.raises(ValidationError):
        PlayEventCreateRequest.model_validate(_valid_payload(source=bad_source))


# ---------------------------------------------------------------------------
# Response schemas
# ---------------------------------------------------------------------------


def test_playback_response_schemas() -> None:
    event_id = uuid.uuid4()
    track_id = uuid.uuid4()
    orm_like = SimpleNamespace(
        id=event_id,
        track_id=track_id,
        idempotency_key="play_event-0123",
        started_at=FIXED_NOW,
        played_ms=30_000,
        source="playlist",
        created_at=FIXED_NOW + timedelta(seconds=31),
    )

    event = PlayEventRead.model_validate(orm_like)
    assert event.id == event_id
    assert event.track_id == track_id
    assert event.source == "playlist"
    assert event.created_at == FIXED_NOW + timedelta(seconds=31)

    recorded = PlayEventRecordResponse(recorded=True, reason="recorded", event=event)
    assert recorded.recorded is True
    assert recorded.event == event

    deduplicated = PlayEventRecordResponse(recorded=True, reason="deduplicated", event=event)
    assert deduplicated.reason == "deduplicated"

    below_threshold = PlayEventRecordResponse(recorded=False, reason="below_threshold", event=None)
    assert below_threshold.recorded is False
    assert below_threshold.event is None

    recent = RecentlyPlayedItem(
        track=_sample_track_summary(),
        played_at=event.created_at,
        played_ms=event.played_ms,
        source=None,
    )
    assert recent.played_at == event.created_at
    assert recent.source is None

    playback_url = PlaybackUrlResponse(
        track_id=track_id,
        url="http://localhost:8000/api/v1/media/stream/token",
        expires_at=FIXED_NOW + timedelta(minutes=2),
        content_type="audio/mpeg",
        duration_ms=215_000,
    )
    assert playback_url.track_id == track_id
