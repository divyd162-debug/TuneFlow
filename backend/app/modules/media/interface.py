from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol


@dataclass(frozen=True, slots=True)
class MediaObjectInfo:
    """Metadata for a stored media object."""

    size_bytes: int
    content_type: str


class MediaStorage(Protocol):
    """Storage abstraction for signed media URLs and range streaming."""

    def create_read_url(self, object_key: str, expires_in_seconds: int) -> tuple[str, datetime]:
        """Create a time-limited GET-capability URL for reading an object."""
        ...

    async def head_object(self, object_key: str) -> MediaObjectInfo | None:
        """Return object metadata if the object exists, otherwise None."""
        ...

    def open_range_stream(
        self,
        object_key: str,
        start: int,
        end: int,
        chunk_size: int = 65536,
    ) -> AsyncIterator[bytes]:
        """Yield byte chunks for the inclusive range [start, end] without buffering."""
        ...
