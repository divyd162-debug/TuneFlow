import uuid
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from app.modules.catalog.schemas import AlbumRef, ArtistCredit, GenreRead, TrackSummary
from app.modules.playlists.schemas import (
    PlaylistCreateRequest,
    PlaylistDetail,
    PlaylistReorderRequest,
    PlaylistSummary,
    PlaylistTrackAddRequest,
    PlaylistTrackItem,
    PlaylistUpdateRequest,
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


# ---------------------------------------------------------------------------
# PlaylistCreateRequest
# ---------------------------------------------------------------------------


def test_create_request_valid_and_defaults() -> None:
    req = PlaylistCreateRequest(name="  Late Night Synth  ")
    assert req.name == "Late Night Synth"
    assert req.description is None
    assert req.visibility == "private"


@pytest.mark.parametrize("bad_name", ["", "   ", "\t\n "])
def test_create_request_rejects_empty_and_whitespace_name(bad_name: str) -> None:
    with pytest.raises(ValidationError):
        PlaylistCreateRequest(name=bad_name)


def test_create_request_name_length_boundaries() -> None:
    single = PlaylistCreateRequest(name="  A  ")
    assert single.name == "A"

    exact_150 = PlaylistCreateRequest(name="  " + ("x" * 150) + "  ")
    assert len(exact_150.name) == 150

    with pytest.raises(ValidationError):
        PlaylistCreateRequest(name="x" * 151)


@pytest.mark.parametrize("raw_description", [None, "", "   ", "\t\n "])
def test_create_request_normalizes_empty_description_to_none(
    raw_description: str | None,
) -> None:
    req = PlaylistCreateRequest(name="Focus", description=raw_description)
    assert req.description is None


def test_create_request_description_stripping_and_length_bounds() -> None:
    stripped_req = PlaylistCreateRequest(name="Focus", description="  Deep work mix  ")
    assert stripped_req.description == "Deep work mix"

    padded_over_raw = (" " * 15) + ("d" * 1000) + (" " * 15)
    assert len(padded_over_raw) == 1030
    accepted = PlaylistCreateRequest(name="Focus", description=padded_over_raw)
    assert accepted.description == "d" * 1000

    with pytest.raises(ValidationError):
        PlaylistCreateRequest(name="Focus", description="d" * 1001)


def test_create_request_rejects_invalid_visibility_and_unknown_fields() -> None:
    with pytest.raises(ValidationError):
        PlaylistCreateRequest.model_validate({"name": "Valid", "visibility": "unlisted"})

    with pytest.raises(ValidationError):
        PlaylistCreateRequest.model_validate({"name": "Valid", "owner_id": str(uuid.uuid4())})


# ---------------------------------------------------------------------------
# PlaylistUpdateRequest
# ---------------------------------------------------------------------------


def test_update_request_rejects_empty_object() -> None:
    with pytest.raises(ValidationError, match="At least one field must be provided"):
        PlaylistUpdateRequest.model_validate({})


def test_update_request_rejects_explicit_null_name_via_field_validation() -> None:
    with pytest.raises(ValidationError) as exc_info:
        PlaylistUpdateRequest.model_validate({"name": None})

    errors = exc_info.value.errors()
    assert len(errors) == 1
    assert errors[0]["loc"] == ("name",)
    assert errors[0]["type"] == "string_type"


def test_update_request_rejects_explicit_null_visibility_via_field_validation() -> None:
    with pytest.raises(ValidationError) as exc_info:
        PlaylistUpdateRequest.model_validate({"visibility": None})

    errors = exc_info.value.errors()
    assert len(errors) == 1
    assert errors[0]["loc"] == ("visibility",)
    assert errors[0]["type"] == "literal_error"


@pytest.mark.parametrize("raw_description", [None, "", "   ", "\t\n "])
def test_update_request_normalizes_clearing_description(
    raw_description: str | None,
) -> None:
    req = PlaylistUpdateRequest.model_validate({"description": raw_description})
    assert req.description is None
    assert req.model_fields_set == {"description"}


def test_update_request_tracks_omitted_vs_supplied_fields() -> None:
    name_only = PlaylistUpdateRequest.model_validate({"name": "  Renamed Mix  "})
    assert name_only.name == "Renamed Mix"
    assert name_only.model_fields_set == {"name"}

    desc_only = PlaylistUpdateRequest.model_validate({"description": "  Updated notes  "})
    assert desc_only.description == "Updated notes"
    assert desc_only.model_fields_set == {"description"}

    vis_only = PlaylistUpdateRequest.model_validate({"visibility": "public"})
    assert vis_only.visibility == "public"
    assert vis_only.model_fields_set == {"visibility"}


def test_update_request_name_stripping_and_length_bounds() -> None:
    one_char = PlaylistUpdateRequest.model_validate({"name": " X "})
    assert one_char.name == "X"

    max_len = PlaylistUpdateRequest.model_validate({"name": "  " + ("n" * 150) + "  "})
    assert len(max_len.name) == 150

    for bad_name in ("", "   ", "n" * 151):
        with pytest.raises(ValidationError):
            PlaylistUpdateRequest.model_validate({"name": bad_name})


def test_update_request_description_pre_length_stripping_and_bounds() -> None:
    padded_over_raw = (" " * 10) + ("b" * 1000) + (" " * 10)
    assert len(padded_over_raw) == 1020
    req = PlaylistUpdateRequest.model_validate({"description": padded_over_raw})
    assert req.description == "b" * 1000
    assert req.model_fields_set == {"description"}

    with pytest.raises(ValidationError):
        PlaylistUpdateRequest.model_validate({"description": "b" * 1001})


def test_update_request_rejects_invalid_visibility_and_unknown_fields() -> None:
    with pytest.raises(ValidationError):
        PlaylistUpdateRequest.model_validate({"visibility": "friends"})

    with pytest.raises(ValidationError):
        PlaylistUpdateRequest.model_validate({"name": "Valid", "owner_id": str(uuid.uuid4())})


# ---------------------------------------------------------------------------
# PlaylistTrackAddRequest & PlaylistReorderRequest
# ---------------------------------------------------------------------------


def test_track_add_request_validation() -> None:
    tid = uuid.uuid4()
    req = PlaylistTrackAddRequest(track_id=tid)
    assert req.track_id == tid

    with pytest.raises(ValidationError):
        PlaylistTrackAddRequest.model_validate({"track_id": "not-a-uuid"})

    with pytest.raises(ValidationError):
        PlaylistTrackAddRequest.model_validate({"track_id": str(tid), "position": 0})


def test_reorder_request_validation() -> None:
    t1 = uuid.uuid4()
    t2 = uuid.uuid4()

    ordered = PlaylistReorderRequest(track_ids=[t1, t2])
    assert ordered.track_ids == [t1, t2]

    empty = PlaylistReorderRequest(track_ids=[])
    assert empty.track_ids == []

    with pytest.raises(ValidationError, match="duplicate track UUIDs"):
        PlaylistReorderRequest(track_ids=[t1, t2, t1])

    with pytest.raises(ValidationError):
        PlaylistReorderRequest.model_validate({"track_ids": [str(t1)], "force": True})


# ---------------------------------------------------------------------------
# Response schemas
# ---------------------------------------------------------------------------


def test_playlist_response_schemas_construction_and_inheritance() -> None:
    assert issubclass(PlaylistDetail, PlaylistSummary)

    playlist_id = uuid.uuid4()
    owner_id = uuid.uuid4()
    now = datetime.now(UTC)

    summary = PlaylistSummary(
        id=playlist_id,
        owner_id=owner_id,
        owner_display_name="Listener One",
        name="Roadtrip",
        description=None,
        visibility="public",
        is_owner=True,
        track_count=1,
        created_at=now,
        updated_at=now,
    )
    assert summary.track_count == 1
    assert summary.is_owner is True

    item = PlaylistTrackItem(
        track=_sample_track_summary(),
        position=3,
        added_at=now,
    )
    assert item.position == 3

    detail = PlaylistDetail(
        **summary.model_dump(),
        tracks=[item],
    )
    assert len(detail.tracks) == 1
    assert detail.tracks[0].position == 3
    assert detail.tracks[0].track.title == "Signal Bloom"
