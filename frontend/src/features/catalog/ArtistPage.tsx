import { UserRound } from "lucide-react";
import { useParams } from "react-router-dom";
import { AlbumCard } from "@/features/catalog/AlbumCard";
import { TrackRow } from "@/features/catalog/TrackRow";
import { useArtistQuery } from "@/shared/api/catalog";
import { EmptyState, ErrorState, Skeleton } from "@/shared/ui/States";

export function ArtistPage() {
  const { artistId } = useParams<{ artistId: string }>();
  const { data: artist, isLoading, isError, error, refetch } = useArtistQuery(artistId);

  if (isLoading) {
    return (
      <div className="mx-auto max-w-5xl space-y-6" aria-label="Loading artist">
        <Skeleton className="h-28 w-full" />
        <div className="grid grid-cols-2 gap-4 sm:grid-cols-3">
          {Array.from({ length: 3 }).map((_, idx) => (
            <Skeleton key={idx} className="h-56 w-full" />
          ))}
        </div>
      </div>
    );
  }

  if (isError) {
    return (
      <div className="mx-auto max-w-3xl">
        <ErrorState
          title="Unable to load artist"
          message={error instanceof Error ? error.message : "Failed to load artist."}
          onRetry={() => void refetch()}
        />
      </div>
    );
  }

  if (!artist) {
    return (
      <div className="mx-auto max-w-3xl">
        <EmptyState title="Artist not found" description="This artist profile is unavailable." />
      </div>
    );
  }

  return (
    <div className="mx-auto max-w-5xl space-y-10">
      <header className="flex flex-col gap-5 sm:flex-row sm:items-center">
        <div className="flex h-28 w-28 shrink-0 items-center justify-center overflow-hidden rounded-full border border-zinc-800 bg-zinc-900 text-zinc-500">
          {artist.image_url ? (
            <img src={artist.image_url} alt={artist.name} className="h-full w-full object-cover" />
          ) : (
            <UserRound className="h-12 w-12" aria-hidden="true" />
          )}
        </div>
        <div className="space-y-2">
          <p className="text-xs font-semibold uppercase tracking-wider text-emerald-400">Artist</p>
          <h1 className="text-3xl font-bold tracking-tight text-zinc-50">{artist.name}</h1>
          {artist.bio ? <p className="max-w-2xl text-sm text-zinc-400">{artist.bio}</p> : null}
        </div>
      </header>

      <section aria-labelledby="artist-albums-heading" className="space-y-4">
        <h2 id="artist-albums-heading" className="text-xl font-semibold text-zinc-100">
          Releases
        </h2>
        {artist.albums.length === 0 ? (
          <EmptyState
            title="No published releases"
            description="No published albums are credited to this artist."
          />
        ) : (
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
            {artist.albums.map((album) => (
              <AlbumCard key={album.id} album={album} />
            ))}
          </div>
        )}
      </section>

      <section aria-labelledby="artist-tracks-heading" className="space-y-3">
        <h2 id="artist-tracks-heading" className="text-xl font-semibold text-zinc-100">
          Tracks
        </h2>
        {artist.tracks.length === 0 ? (
          <EmptyState
            title="No published tracks"
            description="No published tracks are credited to this artist."
          />
        ) : (
          <div className="divide-y divide-zinc-800/60 rounded-xl border border-zinc-800/80 bg-zinc-900/30 p-2">
            {artist.tracks.map((track) => (
              <TrackRow key={track.id} track={track} queue={artist.tracks} playSource="artist" />
            ))}
          </div>
        )}
      </section>
    </div>
  );
}
