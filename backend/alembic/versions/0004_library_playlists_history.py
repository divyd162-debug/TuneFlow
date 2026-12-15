"""library_playlists_history

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-15 22:25:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0004"
down_revision: str | Sequence[str] | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "playlists",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("owner_id", sa.UUID(), nullable=False),
        sa.Column("name", sa.String(length=150), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("visibility", sa.String(length=20), server_default="private", nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "length(btrim(name)) > 0 AND name !~ '^[[:space:]]*$'",
            name=op.f("ck_playlists_name_nonempty"),
        ),
        sa.CheckConstraint(
            "visibility IN ('private', 'public')",
            name=op.f("ck_playlists_visibility_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["owner_id"],
            ["users.id"],
            name=op.f("fk_playlists_owner_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_playlists")),
    )
    op.create_index(
        "ix_playlists_owner_id_updated_at",
        "playlists",
        ["owner_id", "updated_at"],
        unique=False,
    )

    op.create_table(
        "playlist_tracks",
        sa.Column("playlist_id", sa.UUID(), nullable=False),
        sa.Column("track_id", sa.UUID(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column(
            "added_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("added_by", sa.UUID(), nullable=True),
        sa.CheckConstraint(
            "position >= 0",
            name=op.f("ck_playlist_tracks_position_non_negative"),
        ),
        sa.ForeignKeyConstraint(
            ["added_by"],
            ["users.id"],
            name=op.f("fk_playlist_tracks_added_by_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["playlist_id"],
            ["playlists.id"],
            name=op.f("fk_playlist_tracks_playlist_id_playlists"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["track_id"],
            ["tracks.id"],
            name=op.f("fk_playlist_tracks_track_id_tracks"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("playlist_id", "track_id", name=op.f("pk_playlist_tracks")),
        sa.UniqueConstraint(
            "playlist_id",
            "position",
            name=op.f("uq_playlist_tracks_playlist_id_position"),
        ),
    )
    op.create_index(
        "ix_playlist_tracks_track_id",
        "playlist_tracks",
        ["track_id"],
        unique=False,
    )

    op.create_table(
        "liked_tracks",
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("track_id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["track_id"],
            ["tracks.id"],
            name=op.f("fk_liked_tracks_track_id_tracks"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_liked_tracks_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("user_id", "track_id", name=op.f("pk_liked_tracks")),
    )
    op.create_index(
        "ix_liked_tracks_user_id_created_at",
        "liked_tracks",
        ["user_id", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_liked_tracks_track_id",
        "liked_tracks",
        ["track_id"],
        unique=False,
    )

    op.create_table(
        "play_events",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("track_id", sa.UUID(), nullable=False),
        sa.Column("idempotency_key", sa.String(length=64), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("played_ms", sa.Integer(), nullable=False),
        sa.Column("source", sa.String(length=50), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "length(btrim(idempotency_key)) > 0",
            name=op.f("ck_play_events_idempotency_key_nonempty"),
        ),
        sa.CheckConstraint(
            "played_ms >= 0",
            name=op.f("ck_play_events_played_ms_non_negative"),
        ),
        sa.ForeignKeyConstraint(
            ["track_id"],
            ["tracks.id"],
            name=op.f("fk_play_events_track_id_tracks"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_play_events_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_play_events")),
        sa.UniqueConstraint(
            "user_id",
            "idempotency_key",
            name=op.f("uq_play_events_user_id_idempotency_key"),
        ),
    )
    op.create_index(
        "ix_play_events_user_id_created_at",
        "play_events",
        ["user_id", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_play_events_user_id_track_id_created_at",
        "play_events",
        ["user_id", "track_id", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_play_events_created_at",
        "play_events",
        ["created_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_play_events_created_at", table_name="play_events")
    op.drop_index("ix_play_events_user_id_track_id_created_at", table_name="play_events")
    op.drop_index("ix_play_events_user_id_created_at", table_name="play_events")
    op.drop_table("play_events")

    op.drop_index("ix_liked_tracks_track_id", table_name="liked_tracks")
    op.drop_index("ix_liked_tracks_user_id_created_at", table_name="liked_tracks")
    op.drop_table("liked_tracks")

    op.drop_index("ix_playlist_tracks_track_id", table_name="playlist_tracks")
    op.drop_table("playlist_tracks")

    op.drop_index("ix_playlists_owner_id_updated_at", table_name="playlists")
    op.drop_table("playlists")
