"""search_vectors

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-07 22:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0002"
down_revision: str | Sequence[str] | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "artists",
        sa.Column(
            "search_vector",
            postgresql.TSVECTOR(),
            server_default=sa.text("''::tsvector"),
            nullable=False,
        ),
    )
    op.add_column(
        "albums",
        sa.Column(
            "search_vector",
            postgresql.TSVECTOR(),
            server_default=sa.text("''::tsvector"),
            nullable=False,
        ),
    )
    op.add_column(
        "tracks",
        sa.Column(
            "search_vector",
            postgresql.TSVECTOR(),
            server_default=sa.text("''::tsvector"),
            nullable=False,
        ),
    )

    # Backfill existing catalog records deterministically before creating GIN indexes.
    op.execute(
        """
        UPDATE artists
        SET search_vector =
            setweight(to_tsvector('simple', coalesce(artists.name, '')), 'A')
            || setweight(to_tsvector('simple', coalesce(artists.bio, '')), 'D')
        """
    )

    op.execute(
        """
        UPDATE albums
        SET search_vector =
            setweight(to_tsvector('simple', coalesce(albums.title, '')), 'A')
            || setweight(
                to_tsvector(
                    'simple',
                    coalesce(
                        (
                            SELECT string_agg(ar.name, ' ' ORDER BY aa.artist_order)
                            FROM album_artists aa
                            JOIN artists ar ON ar.id = aa.artist_id
                            WHERE aa.album_id = albums.id
                        ),
                        ''
                    )
                ),
                'B'
            )
        """
    )

    op.execute(
        """
        UPDATE tracks
        SET search_vector =
            setweight(to_tsvector('simple', coalesce(tracks.title, '')), 'A')
            || setweight(
                to_tsvector(
                    'simple',
                    coalesce(
                        (
                            SELECT string_agg(ar.name, ' ' ORDER BY ta.artist_order)
                            FROM track_artists ta
                            JOIN artists ar ON ar.id = ta.artist_id
                            WHERE ta.track_id = tracks.id
                        ),
                        ''
                    )
                ),
                'B'
            )
            || setweight(
                to_tsvector(
                    'simple',
                    coalesce(
                        (
                            SELECT al.title
                            FROM albums al
                            WHERE al.id = tracks.album_id
                        ),
                        ''
                    )
                ),
                'C'
            )
            || setweight(
                to_tsvector(
                    'simple',
                    coalesce(
                        (
                            SELECT string_agg(ar.name, ' ' ORDER BY aa.artist_order)
                            FROM album_artists aa
                            JOIN artists ar ON ar.id = aa.artist_id
                            WHERE aa.album_id = tracks.album_id
                        ),
                        ''
                    )
                ),
                'C'
            )
            || setweight(
                to_tsvector(
                    'simple',
                    coalesce(
                        (
                            SELECT string_agg(g.name, ' ' ORDER BY g.name)
                            FROM track_genres tg
                            JOIN genres g ON g.id = tg.genre_id
                            WHERE tg.track_id = tracks.id
                        ),
                        ''
                    )
                ),
                'D'
            )
        """
    )

    op.create_index(
        "ix_artists_search_vector",
        "artists",
        ["search_vector"],
        unique=False,
        postgresql_using="gin",
    )
    op.create_index(
        "ix_artists_name_lower_prefix",
        "artists",
        [sa.func.lower(sa.literal_column("name")).label("lower_name")],
        unique=False,
        postgresql_ops={"lower_name": "text_pattern_ops"},
    )

    op.create_index(
        "ix_albums_search_vector",
        "albums",
        ["search_vector"],
        unique=False,
        postgresql_using="gin",
    )
    op.create_index(
        "ix_albums_title_lower_prefix",
        "albums",
        [sa.func.lower(sa.literal_column("title")).label("lower_title")],
        unique=False,
        postgresql_ops={"lower_title": "text_pattern_ops"},
    )

    op.create_index(
        "ix_tracks_search_vector",
        "tracks",
        ["search_vector"],
        unique=False,
        postgresql_using="gin",
    )
    op.create_index(
        "ix_tracks_title_lower_prefix",
        "tracks",
        [sa.func.lower(sa.literal_column("title")).label("lower_title")],
        unique=False,
        postgresql_ops={"lower_title": "text_pattern_ops"},
    )


def downgrade() -> None:
    op.drop_index("ix_tracks_title_lower_prefix", table_name="tracks")
    op.drop_index("ix_tracks_search_vector", table_name="tracks", postgresql_using="gin")
    op.drop_index("ix_albums_title_lower_prefix", table_name="albums")
    op.drop_index("ix_albums_search_vector", table_name="albums", postgresql_using="gin")
    op.drop_index("ix_artists_name_lower_prefix", table_name="artists")
    op.drop_index("ix_artists_search_vector", table_name="artists", postgresql_using="gin")
    op.drop_column("tracks", "search_vector")
    op.drop_column("albums", "search_vector")
    op.drop_column("artists", "search_vector")
