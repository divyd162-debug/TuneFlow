import { Disc3, Play } from "lucide-react";
import { Link, useParams } from "react-router-dom";
import { TrackRow } from "@/features/catalog/TrackRow";
import { useAlbumQuery } from "@/shared/api/catalog";
import { Button } from "@/shared/ui/Button";
import { EmptyState, ErrorState, Skeleton } from "@/shared/ui/States";
import { usePlayerStore } from "@/stores/playerStore";

export function AlbumPage() {
  const { albumId } = useParams<{ albumId: string }>();
  const { data: album, isLoading, isError, error, refetch } = useAlbumQuery(albumId);
  const playTrack = usePlayerStore((s) => s.playTrack);

  if (isLoading) {
    return (
      <div className="mx-auto max-w-4xl space-y-6" aria-label="Loading album">
        <div className="flex flex-col gap-6 sm:flex-row sm:items-end">
          <Skeleton className="h-44 w-44 shrink-0" />
          <div className="flex-1 space-y-3">
            <Skeleton className="h-8 w-64" />
            <Skeleton className="h-4 w-40" />
          </div>
        </div>
        <Skeleton className="h-60 w-full" />
      </div>
    );
  }

  if (isError) {
    return (
      <div className="mx-auto max-w-3xl">
        <ErrorState
          title="Unable to load album"
          message={error instanceof Error ? error.message : "Failed to load album."}
          onRetry={() => void refetch()}
        />
      </div>
    );
  }

  if (!album) {
    return (
      <div className="mx-auto max-w-3xl">
        <EmptyState title="Album not found" description="This release is unavailable." />
      </div>
    );
  }

  return (
    <div className="mx-auto max-w-4xl space-y-8">
      <header className="flex flex-col gap-6 sm:flex-row sm:items-end">
        <div className="flex h-44 w-44 shrink-0 items-center justify-center overflow-hidden rounded-xl border border-zinc-800 bg-zinc-900 text-zinc-500">
          {album.cover_url ? (
            <img src={album.cover_url} alt={album.title} className="h-full w-full object-cover" />
          ) : (
            <Disc3 className="h-16 w-16" aria-hidden="true" />
          )}
        </div>

        <div className="space-y-2">
          <p className="text-xs font-semibold uppercase tracking-wider text-emerald-400">
            {album.album_type}
          </p>
          <h1 className="text-3xl font-bold tracking-tight text-zinc-50">{album.title}</h1>
          <p className="text-sm text-zinc-300">
            {album.artists.map((artist, index) => (
              <span key={artist.id}>
                {index > 0 ? ", " : ""}
                <Link
                  to={`/artist/${artist.id}`}
                  className="font-medium hover:text-emerald-400 hover:underline"
                >
                  {artist.name}
                </Link>
              </span>
            ))}
            {album.release_date ? (
              <span className="ml-2 text-zinc-500">• {album.release_date}</span>
            ) : null}
          </p>
          {album.tracks.length > 0 ? (
            <div className="pt-2">
              <Button
                type="button"
                onClick={() => playTrack(album.tracks[0], album.tracks, "album")}
                aria-label={`Play album ${album.title}`}
                className="gap-2"
              >
                <Play className="h-4 w-4" aria-hidden="true" />
                Play Album
              </Button>
            </div>
          ) : null}
        </div>
      </header>

      <section aria-labelledby="album-tracks-heading" className="space-y-3">
        <h2 id="album-tracks-heading" className="text-lg font-semibold text-zinc-100">
          Tracks
        </h2>
        {album.tracks.length === 0 ? (
          <EmptyState
            title="No published tracks"
            description="This album does not have any published tracks yet."
          />
        ) : (
          <div className="divide-y divide-zinc-800/60 rounded-xl border border-zinc-800/80 bg-zinc-900/30 p-2">
            {album.tracks.map((track) => (
              <TrackRow
                key={track.id}
                track={track}
                showAlbum={false}
                queue={album.tracks}
                playSource="album"
              />
            ))}
          </div>
        )}
      </section>
    </div>
  );
}
