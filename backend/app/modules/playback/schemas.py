import uuid
from datetime import datetime

from pydantic import BaseModel


class PlaybackUrlResponse(BaseModel):
    """Response payload for POST /tracks/{track_id}/playback-url."""

    track_id: uuid.UUID
    url: str
    expires_at: datetime
    content_type: str
    duration_ms: int
