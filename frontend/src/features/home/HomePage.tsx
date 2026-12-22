import { AlbumCard } from "@/features/catalog/AlbumCard";
import { TrackRow } from "@/features/catalog/TrackRow";
import { useHomeQuery } from "@/shared/api/catalog";
import { EmptyState, ErrorState, Skeleton } from "@/shared/ui/States";

export function HomePage() {
  const { data, isLoading, isError, error, refetch } = useHomeQuery();

  if (isLoading) {
    return (
      <div className="mx-auto max-w-6xl space-y-8" aria-label="Loading catalog">
        <Skeleton className="h-9 w-56" />
        <div className="grid grid-cols-2 gap-4 sm:grid-cols-3 lg:grid-cols-4">
          {Array.from({ length: 4 }).map((_, idx) => (
            <Skeleton key={idx} className="h-64 w-full" />
          ))}
        </div>
        <div className="space-y-2">
          {Array.from({ length: 5 }).map((_, idx) => (
            <Skeleton key={idx} className="h-12 w-full" />
          ))}
        </div>
      </div>
    );
  }

  if (isError) {
    return (
      <div className="mx-auto max-w-3xl">
        <ErrorState
          message={error instanceof Error ? error.message : "Failed to load home catalog."}
          onRetry={() => void refetch()}
        />
      </div>
    );
  }

  const albums = data?.featured_albums ?? [];
  const tracks = data?.recent_tracks ?? [];
  const genres = data?.genres ?? [];

  if (albums.length === 0 && tracks.length === 0) {
    return (
      <div className="mx-auto max-w-3xl">
        <EmptyState
          title="No published music yet"
          description="Published albums and tracks will appear here once catalog items are seeded."
        />
      </div>
    );
  }

  return (
    <div className="mx-auto max-w-6xl space-y-10">
      <header className="space-y-2">
        <h1 className="text-3xl font-bold tracking-tight text-zinc-50">Discover TuneFlow</h1>
        <p className="text-sm text-zinc-400">
          Browse published releases, multi-artist collaborations, and genres from the catalog.
        </p>
      </header>

      {genres.length > 0 ? (
        <section aria-labelledby="genres-heading" className="space-y-3">
          <h2 id="genres-heading" className="text-lg font-semibold text-zinc-100">
            Genres
          </h2>
          <div className="flex flex-wrap gap-2">
            {genres.map((genre) => (
              <span
                key={genre.id}
                className="rounded-full border border-zinc-800 bg-zinc-900 px-3.5 py-1 text-xs font-medium text-zinc-300"
              >
                {genre.name}
              </span>
            ))}
          </div>
        </section>
      ) : null}

      <section aria-labelledby="albums-heading" className="space-y-4">
        <h2 id="albums-heading" className="text-xl font-semibold text-zinc-100">
          Featured Releases
        </h2>
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
          {albums.map((album) => (
            <AlbumCard key={album.id} album={album} />
          ))}
        </div>
      </section>

      <section aria-labelledby="tracks-heading" className="space-y-3">
        <h2 id="tracks-heading" className="text-xl font-semibold text-zinc-100">
          Recent Tracks
        </h2>
        <div className="divide-y divide-zinc-800/60 rounded-xl border border-zinc-800/80 bg-zinc-900/30 p-2">
          {tracks.map((track) => (
            <TrackRow key={track.id} track={track} queue={tracks} playSource="home" />
          ))}
        </div>
      </section>
    </div>
  );
}
