import uuid
from datetime import datetime

from pydantic import BaseModel

from app.modules.catalog.schemas import TrackSummary


class LikedTrackItem(BaseModel):
    """Single liked track entry paired with the server-recorded like timestamp."""

    track: TrackSummary
    liked_at: datetime


class LikedTrackIdsResponse(BaseModel):
    """Compact list of published liked track UUIDs for the authenticated user."""

    track_ids: list[uuid.UUID]
