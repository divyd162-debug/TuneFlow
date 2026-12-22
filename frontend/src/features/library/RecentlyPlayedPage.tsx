import { ArrowLeft, Clock, Play } from "lucide-react";
import { Link, useSearchParams } from "react-router-dom";
import { TrackRow } from "@/features/catalog/TrackRow";
import {
  LibraryPagination,
  formatLibraryTimestamp,
  parseLibraryPage,
} from "@/features/library/LibraryPagination";
import { useAuthQuery } from "@/shared/api/auth";
import { ApiClientError } from "@/shared/api/client";
import { useRecentlyPlayedQuery } from "@/shared/api/library";
import { Button } from "@/shared/ui/Button";
import { EmptyState, ErrorState, Skeleton } from "@/shared/ui/States";
import { usePlayerStore } from "@/stores/playerStore";

const RECENTLY_PLAYED_PAGE_SIZE = 20;

export function RecentlyPlayedPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const page = parseLibraryPage(searchParams.get("page"));

  const { data: authUser } = useAuthQuery();
  const historyQuery = useRecentlyPlayedQuery(
    page,
    RECENTLY_PLAYED_PAGE_SIZE,
    Boolean(authUser)
  );
  const playTrack = usePlayerStore((s) => s.playTrack);

  if (!authUser) {
    return null;
  }

  const handlePageChange = (nextPage: number) => {
    const nextParams = new URLSearchParams(searchParams);
    if (nextPage <= 1) {
      nextParams.delete("page");
    } else {
      nextParams.set("page", String(nextPage));
    }
    setSearchParams(nextParams);
  };

  const items = historyQuery.data?.items ?? [];
  const tracks = items.map((item) => item.track);
  const total = historyQuery.data?.total ?? 0;
  const isAuthError =
    historyQuery.error instanceof ApiClientError && historyQuery.error.status === 401;

  return (
    <div className="mx-auto max-w-4xl space-y-6">
      <div className="flex flex-col gap-4">
        <Link
          to="/library"
          className="inline-flex w-fit items-center gap-1.5 text-xs font-medium text-zinc-400 transition-colors hover:text-zinc-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400 rounded"
        >
          <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
          Back to Library
        </Link>

        <header className="flex flex-wrap items-end justify-between gap-4 border-b border-zinc-800/80 pb-5">
          <div className="flex items-center gap-4">
            <div className="flex h-16 w-16 shrink-0 items-center justify-center rounded-xl bg-zinc-800 text-zinc-200">
              <Clock className="h-8 w-8" aria-hidden="true" />
            </div>
            <div className="space-y-1">
              <h1 className="text-3xl font-bold tracking-tight text-zinc-50">Recently Played</h1>
              <p className="text-sm text-zinc-400">
                {!historyQuery.isLoading && !historyQuery.isError
                  ? total === 1
                    ? "1 recently played track"
                    : `${total} recently played tracks`
                  : "Most recent completed listens, collapsed to the latest play per track."}
              </p>
            </div>
          </div>

          {tracks.length > 0 ? (
            <Button
              type="button"
              onClick={() => playTrack(tracks[0], tracks, "recently_played")}
              aria-label="Play recently played tracks"
              className="gap-2"
            >
              <Play className="h-4 w-4" aria-hidden="true" />
              Play
            </Button>
          ) : null}
        </header>
      </div>

      {historyQuery.isLoading ? (
        <div className="space-y-2" aria-label="Loading recently played tracks" aria-busy="true">
          {Array.from({ length: 5 }).map((_, idx) => (
            <Skeleton key={idx} className="h-14 w-full" />
          ))}
        </div>
      ) : historyQuery.isError && !isAuthError ? (
        <ErrorState
          title="Unable to load recently played"
          message={
            historyQuery.error instanceof Error
              ? historyQuery.error.message
              : "Failed to load your listening history."
          }
          onRetry={() => void historyQuery.refetch()}
        />
      ) : items.length === 0 && total > 0 && page > 1 ? (
        <div className="flex flex-col items-center gap-3 rounded-xl border border-zinc-800 bg-zinc-900/40 p-8 text-center">
          <p className="text-sm text-zinc-300">No listening history on page {page}.</p>
          <Button variant="secondary" onClick={() => handlePageChange(1)}>
            Back to page 1
          </Button>
        </div>
      ) : items.length === 0 ? (
        <div className="space-y-4">
          <EmptyState
            title="No recently played tracks yet"
            description="Play a published track past the listening threshold and it will appear here."
          />
          <div className="flex justify-center">
            <Link
              to="/"
              className="inline-flex items-center justify-center rounded-lg bg-zinc-800 px-4 py-2 text-sm font-medium text-zinc-100 transition-colors hover:bg-zinc-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400"
            >
              Browse catalog
            </Link>
          </div>
        </div>
      ) : (
        <section aria-label="Recently played tracks list" className="space-y-4">
          <div className="divide-y divide-zinc-800/60 rounded-xl border border-zinc-800/80 bg-zinc-900/30 p-2">
            {items.map((item) => (
              <TrackRow
                key={item.track.id}
                track={item.track}
                queue={tracks}
                playSource="recently_played"
                actions={
                  <time
                    dateTime={item.played_at}
                    className="hidden whitespace-nowrap text-xs text-zinc-500 sm:inline"
                  >
                    {formatLibraryTimestamp(item.played_at)}
                  </time>
                }
              />
            ))}
          </div>

          <LibraryPagination
            page={page}
            pageSize={RECENTLY_PLAYED_PAGE_SIZE}
            total={total}
            label="Recently played pagination"
            itemLabel="tracks"
            onPageChange={handlePageChange}
          />
        </section>
      )}
    </div>
  );
}
