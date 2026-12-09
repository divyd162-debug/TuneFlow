import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    func,
    literal_column,
    text,
)
from sqlalchemy.dialects.postgresql import TSVECTOR, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


class Artist(Base):
    """Music artist or creator."""

    __tablename__ = "artists"
    __table_args__ = (
        Index("ix_artists_name", "name"),
        Index("ix_artists_search_vector", "search_vector", postgresql_using="gin"),
        Index(
            "ix_artists_name_lower_prefix",
            func.lower(literal_column("name")).label("lower_name"),
            postgresql_ops={"lower_name": "text_pattern_ops"},
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    bio: Mapped[str | None] = mapped_column(Text, nullable=True)
    image_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    search_vector: Mapped[Any] = mapped_column(
        TSVECTOR,
        nullable=False,
        server_default=text("''::tsvector"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    album_credits: Mapped[list["AlbumArtist"]] = relationship(back_populates="artist", lazy="raise")
    track_credits: Mapped[list["TrackArtist"]] = relationship(back_populates="artist", lazy="raise")


class Album(Base):
    """Release container (album, EP, or single) with many-to-many artist credits."""

    __tablename__ = "albums"
    __table_args__ = (
        CheckConstraint("album_type IN ('album', 'single', 'ep')", name="album_type_valid"),
        Index("ix_albums_title", "title"),
        Index("ix_albums_search_vector", "search_vector", postgresql_using="gin"),
        Index(
            "ix_albums_title_lower_prefix",
            func.lower(literal_column("title")).label("lower_title"),
            postgresql_ops={"lower_title": "text_pattern_ops"},
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    release_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    cover_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    album_type: Mapped[str] = mapped_column(String(20), nullable=False, server_default="album")
    search_vector: Mapped[Any] = mapped_column(
        TSVECTOR,
        nullable=False,
        server_default=text("''::tsvector"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    artist_credits: Mapped[list["AlbumArtist"]] = relationship(
        back_populates="album",
        cascade="all, delete-orphan",
        order_by="AlbumArtist.artist_order",
        lazy="raise",
    )
    tracks: Mapped[list["Track"]] = relationship(
        back_populates="album",
        order_by="Track.disc_number, Track.track_number",
        lazy="raise",
    )


class AlbumArtist(Base):
    """Many-to-many ordered artist credits for an album."""

    __tablename__ = "album_artists"
    __table_args__ = (
        CheckConstraint("artist_order >= 0", name="artist_order_non_negative"),
        CheckConstraint(
            "credit_role IN ('primary', 'featured', 'compilation')",
            name="credit_role_valid",
        ),
        Index("ix_album_artists_artist_id", "artist_id"),
    )

    album_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("albums.id", ondelete="CASCADE"),
        primary_key=True,
    )
    artist_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("artists.id", ondelete="RESTRICT"),
        primary_key=True,
    )
    artist_order: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    credit_role: Mapped[str] = mapped_column(String(30), nullable=False, server_default="primary")

    album: Mapped["Album"] = relationship(back_populates="artist_credits", lazy="raise")
    artist: Mapped["Artist"] = relationship(back_populates="album_credits", lazy="raise")


class Track(Base):
    """Audio track with publication and licensing completeness constraints."""

    __tablename__ = "tracks"
    __table_args__ = (
        CheckConstraint("status IN ('draft', 'published', 'archived')", name="status_valid"),
        CheckConstraint("track_number > 0", name="track_number_positive"),
        CheckConstraint("disc_number > 0", name="disc_number_positive"),
        CheckConstraint(
            "status <> 'published' OR ("
            "duration_ms IS NOT NULL AND duration_ms > 0 AND "
            "size_bytes IS NOT NULL AND size_bytes > 0 AND "
            "audio_key IS NOT NULL AND length(btrim(audio_key)) > 0 AND "
            "license_name IS NOT NULL AND length(btrim(license_name)) > 0 AND "
            "license_url IS NOT NULL AND length(btrim(license_url)) > 0 AND "
            "attribution IS NOT NULL AND length(btrim(attribution)) > 0"
            ")",
            name="published_complete",
        ),
        Index("ix_tracks_status", "status"),
        Index("ix_tracks_album_id", "album_id"),
        Index("ix_tracks_search_vector", "search_vector", postgresql_using="gin"),
        Index(
            "ix_tracks_title_lower_prefix",
            func.lower(literal_column("title")).label("lower_title"),
            postgresql_ops={"lower_title": "text_pattern_ops"},
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    album_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("albums.id", ondelete="RESTRICT"),
        nullable=False,
    )
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    track_number: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    disc_number: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    audio_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    artwork_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    content_type: Mapped[str | None] = mapped_column(String(100), nullable=True)
    size_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, server_default="draft")
    is_explicit: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false")
    license_name: Mapped[str | None] = mapped_column(String(150), nullable=True)
    license_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    attribution: Mapped[str | None] = mapped_column(Text, nullable=True)
    search_vector: Mapped[Any] = mapped_column(
        TSVECTOR,
        nullable=False,
        server_default=text("''::tsvector"),
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )

    album: Mapped["Album"] = relationship(back_populates="tracks", lazy="raise")
    artist_credits: Mapped[list["TrackArtist"]] = relationship(
        back_populates="track",
        cascade="all, delete-orphan",
        order_by="TrackArtist.artist_order",
        lazy="raise",
    )
    track_genres: Mapped[list["TrackGenre"]] = relationship(
        back_populates="track",
        cascade="all, delete-orphan",
        lazy="raise",
    )


class TrackArtist(Base):
    """Many-to-many ordered artist credits for a track."""

    __tablename__ = "track_artists"
    __table_args__ = (
        CheckConstraint("artist_order >= 0", name="artist_order_non_negative"),
        CheckConstraint(
            "credit_role IN ('primary', 'featured', 'producer')",
            name="credit_role_valid",
        ),
        Index("ix_track_artists_artist_id", "artist_id"),
    )

    track_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tracks.id", ondelete="CASCADE"),
        primary_key=True,
    )
    artist_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("artists.id", ondelete="RESTRICT"),
        primary_key=True,
    )
    artist_order: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    credit_role: Mapped[str] = mapped_column(String(30), nullable=False, server_default="primary")

    track: Mapped["Track"] = relationship(back_populates="artist_credits", lazy="raise")
    artist: Mapped["Artist"] = relationship(back_populates="track_credits", lazy="raise")


class Genre(Base):
    """Music genre taxonomy."""

    __tablename__ = "genres"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)
    slug: Mapped[str] = mapped_column(String(100), nullable=False, unique=True)

    track_genres: Mapped[list["TrackGenre"]] = relationship(
        back_populates="genre",
        cascade="all, delete-orphan",
        lazy="raise",
    )


class TrackGenre(Base):
    """Many-to-many association between tracks and genres."""

    __tablename__ = "track_genres"

    track_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tracks.id", ondelete="CASCADE"),
        primary_key=True,
    )
    genre_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("genres.id", ondelete="CASCADE"),
        primary_key=True,
    )

    track: Mapped["Track"] = relationship(back_populates="track_genres", lazy="raise")
    genre: Mapped["Genre"] = relationship(back_populates="track_genres", lazy="raise")
