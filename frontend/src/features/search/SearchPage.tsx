import { type FormEvent, type KeyboardEvent, useEffect, useRef, useState } from "react";
import { ChevronLeft, ChevronRight, Search, X } from "lucide-react";
import { useSearchParams } from "react-router-dom";
import { AlbumCard } from "@/features/catalog/AlbumCard";
import { TrackRow } from "@/features/catalog/TrackRow";
import { ArtistCard } from "@/features/search/ArtistCard";
import { type SearchType, useSearchQuery } from "@/shared/api/search";
import { cn } from "@/shared/lib/utils";
import { Button } from "@/shared/ui/Button";
import { EmptyState, ErrorState, Skeleton } from "@/shared/ui/States";

const SEARCH_DEBOUNCE_MS = 300;
const ALL_PREVIEW_PAGE_SIZE = 6;
const CATEGORY_PAGE_SIZE = 20;

const SEARCH_TABS: ReadonlyArray<{ value: SearchType; label: string }> = [
  { value: "all", label: "All" },
  { value: "tracks", label: "Tracks" },
  { value: "albums", label: "Albums" },
  { value: "artists", label: "Artists" },
];

function parseSearchType(raw: string | null): SearchType {
  if (raw === "tracks" || raw === "albums" || raw === "artists") {
    return raw;
  }
  return "all";
}

function parsePage(raw: string | null): number {
  const parsed = Number.parseInt(raw ?? "1", 10);
  return Number.isFinite(parsed) && parsed >= 1 ? parsed : 1;
}

function PaginationControls({
  page,
  pageSize,
  total,
  onPageChange,
}: {
  page: number;
  pageSize: number;
  total: number;
  onPageChange: (nextPage: number) => void;
}) {
  const totalPages = Math.ceil(total / pageSize);
  if (totalPages <= 1) {
    return null;
  }

  const start = (page - 1) * pageSize + 1;
  const end = Math.min(page * pageSize, total);

  return (
    <nav
      aria-label="Search results pagination"
      className="flex flex-wrap items-center justify-between gap-4 border-t border-zinc-800/80 pt-4"
    >
      <p className="text-xs text-zinc-400">
        Showing {start}–{end} of {total} results
      </p>
      <div className="flex items-center gap-2">
        <Button
          variant="secondary"
          disabled={page <= 1}
          onClick={() => onPageChange(page - 1)}
          aria-label="Previous page"
          className="gap-1.5 px-3 py-1.5 text-xs"
        >
          <ChevronLeft className="h-4 w-4" aria-hidden="true" />
          Previous
        </Button>
        <span className="px-2 text-xs font-medium text-zinc-300">
          Page {page} of {totalPages}
        </span>
        <Button
          variant="secondary"
          disabled={page >= totalPages}
          onClick={() => onPageChange(page + 1)}
          aria-label="Next page"
          className="gap-1.5 px-3 py-1.5 text-xs"
        >
          Next
          <ChevronRight className="h-4 w-4" aria-hidden="true" />
        </Button>
      </div>
    </nav>
  );
}

export function SearchPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const urlQuery = searchParams.get("q") ?? "";
  const committedQuery = urlQuery.trim();
  const activeType = parseSearchType(searchParams.get("type"));
  const activePage = activeType === "all" ? 1 : parsePage(searchParams.get("page"));
  const pageSize = activeType === "all" ? ALL_PREVIEW_PAGE_SIZE : CATEGORY_PAGE_SIZE;

  const [inputValue, setInputValue] = useState(urlQuery);
  const tabRefs = useRef<Array<HTMLButtonElement | null>>([]);

  useEffect(() => {
    setInputValue(urlQuery);
  }, [urlQuery]);

  useEffect(() => {
    const trimmedInput = inputValue.trim();
    if (trimmedInput === committedQuery) {
      return;
    }

    const timer = window.setTimeout(() => {
      setSearchParams(
        (prev) => {
          const next = new URLSearchParams(prev);
          if (trimmedInput) {
            next.set("q", trimmedInput);
            next.set("page", "1");
          } else {
            next.delete("q");
            next.delete("page");
          }
          return next;
        },
        { replace: true }
      );
    }, SEARCH_DEBOUNCE_MS);

    return () => window.clearTimeout(timer);
  }, [inputValue, committedQuery, setSearchParams]);

  const { data, isLoading, isError, error, refetch, isFetching, isPlaceholderData } =
    useSearchQuery({
      q: committedQuery,
      type: activeType,
      page: activePage,
      pageSize,
    });

  const handleSubmit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const trimmedInput = inputValue.trim();
    if (trimmedInput === committedQuery) {
      return;
    }
    setSearchParams((prev) => {
      const next = new URLSearchParams(prev);
      if (trimmedInput) {
        next.set("q", trimmedInput);
        next.set("page", "1");
      } else {
        next.delete("q");
        next.delete("page");
      }
      return next;
    });
  };

  const handleClear = () => {
    setInputValue("");
    setSearchParams((prev) => {
      const next = new URLSearchParams(prev);
      next.delete("q");
      next.delete("page");
      return next;
    });
  };

  const handleTypeChange = (nextType: SearchType) => {
    const trimmedInput = inputValue.trim();
    if (nextType === activeType && trimmedInput === committedQuery) {
      return;
    }
    setSearchParams((prev) => {
      const next = new URLSearchParams(prev);
      if (trimmedInput) {
        next.set("q", trimmedInput);
      } else {
        next.delete("q");
      }
      next.set("type", nextType);
      next.set("page", "1");
      return next;
    });
  };

  const handlePageChange = (nextPage: number) => {
    setSearchParams((prev) => {
      const next = new URLSearchParams(prev);
      next.set("page", String(Math.max(1, nextPage)));
      return next;
    });
  };

  const handleTabKeyDown = (event: KeyboardEvent<HTMLButtonElement>, index: number) => {
    let targetIndex: number | null = null;
    if (event.key === "ArrowRight") {
      targetIndex = (index + 1) % SEARCH_TABS.length;
    } else if (event.key === "ArrowLeft") {
      targetIndex = (index - 1 + SEARCH_TABS.length) % SEARCH_TABS.length;
    } else if (event.key === "Home") {
      targetIndex = 0;
    } else if (event.key === "End") {
      targetIndex = SEARCH_TABS.length - 1;
    }
    if (targetIndex === null) {
      return;
    }
    event.preventDefault();
    const targetTab = SEARCH_TABS[targetIndex];
    if (targetTab) {
      tabRefs.current[targetIndex]?.focus();
      handleTypeChange(targetTab.value);
    }
  };

  const artists = data?.artists.items ?? [];
  const albums = data?.albums.items ?? [];
  const tracks = data?.tracks.items ?? [];

  const artistsTotal = data?.artists.total ?? 0;
  const albumsTotal = data?.albums.total ?? 0;
  const tracksTotal = data?.tracks.total ?? 0;
  const hasAnyResults = artistsTotal > 0 || albumsTotal > 0 || tracksTotal > 0;

  return (
    <div className="mx-auto max-w-6xl space-y-8">
      <header className="space-y-2">
        <h1 className="text-3xl font-bold tracking-tight text-zinc-50">Search</h1>
        <p className="text-sm text-zinc-400">
          Discover published tracks, albums, and artists across the TuneFlow catalog.
        </p>
      </header>

      <div className="space-y-4">
        <form onSubmit={handleSubmit} role="search" className="relative">
          <label htmlFor="catalog-search-input" className="sr-only">
            Search tracks, albums, or artists
          </label>
          <Search
            className="pointer-events-none absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-zinc-400"
            aria-hidden="true"
          />
          <input
            id="catalog-search-input"
            type="search"
            value={inputValue}
            onChange={(e) => setInputValue(e.target.value)}
            placeholder="Search tracks, albums, or artists"
            maxLength={100}
            className="w-full rounded-xl border border-zinc-800 bg-zinc-900/80 py-3 pl-10 pr-11 text-sm text-zinc-100 placeholder:text-zinc-500 transition-colors focus:border-emerald-500 focus:outline-none focus:ring-2 focus:ring-emerald-400/40"
          />
          {inputValue.length > 0 ? (
            <button
              type="button"
              onClick={handleClear}
              aria-label="Clear search"
              className="absolute right-2.5 top-1/2 flex h-7 w-7 -translate-y-1/2 items-center justify-center rounded-lg text-zinc-400 transition-colors hover:bg-zinc-800 hover:text-zinc-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400"
            >
              <X className="h-4 w-4" aria-hidden="true" />
            </button>
          ) : null}
        </form>

        <div
          role="tablist"
          aria-label="Search categories"
          className="flex flex-wrap items-center gap-2"
        >
          {SEARCH_TABS.map((tab, index) => {
            const isSelected = activeType === tab.value;
            return (
              <button
                key={tab.value}
                ref={(el) => {
                  tabRefs.current[index] = el;
                }}
                type="button"
                role="tab"
                aria-selected={isSelected}
                onClick={() => handleTypeChange(tab.value)}
                onKeyDown={(e) => handleTabKeyDown(e, index)}
                className={cn(
                  "rounded-full px-4 py-1.5 text-sm font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400",
                  isSelected
                    ? "bg-emerald-500 text-zinc-950"
                    : "border border-zinc-800 bg-zinc-900/60 text-zinc-300 hover:border-zinc-700 hover:bg-zinc-800 hover:text-zinc-100"
                )}
              >
                {tab.label}
              </button>
            );
          })}
        </div>
      </div>

      {committedQuery.length === 0 ? (
        <EmptyState
          title="Search the catalog"
          description="Type a song title, artist name, album, or genre to start listening."
        />
      ) : isLoading ? (
        <div className="space-y-8" aria-label="Searching catalog" aria-busy="true">
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
            {Array.from({ length: 3 }).map((_, idx) => (
              <Skeleton key={idx} className="h-60 w-full" />
            ))}
          </div>
          <div className="space-y-2">
            {Array.from({ length: 4 }).map((_, idx) => (
              <Skeleton key={idx} className="h-12 w-full" />
            ))}
          </div>
        </div>
      ) : isError ? (
        <ErrorState
          title="Unable to search catalog"
          message={error instanceof Error ? error.message : "Failed to load search results."}
          onRetry={() => void refetch()}
        />
      ) : activeType === "all" && !hasAnyResults ? (
        <div className="flex flex-col items-center justify-center gap-4 rounded-xl border border-zinc-800 bg-zinc-900/40 p-10 text-center">
          <h2 className="text-lg font-semibold text-zinc-100">
            No results found for &ldquo;{committedQuery}&rdquo;
          </h2>
          <p className="max-w-md text-sm text-zinc-400">
            Try checking your spelling or searching for another track, album, artist, or genre.
          </p>
          <Button variant="secondary" onClick={handleClear}>
            Clear search
          </Button>
        </div>
      ) : activeType !== "all" &&
        ((activeType === "tracks" && tracksTotal === 0) ||
          (activeType === "albums" && albumsTotal === 0) ||
          (activeType === "artists" && artistsTotal === 0)) ? (
        <div className="flex flex-col items-center justify-center gap-4 rounded-xl border border-zinc-800 bg-zinc-900/40 p-10 text-center">
          <h2 className="text-lg font-semibold text-zinc-100">
            No {activeType} found for &ldquo;{committedQuery}&rdquo;
          </h2>
          <p className="max-w-md text-sm text-zinc-400">
            Switch to All results or try a different search query.
          </p>
          <div className="flex flex-wrap items-center justify-center gap-2">
            <Button variant="secondary" onClick={() => handleTypeChange("all")}>
              Show all categories
            </Button>
            <Button variant="ghost" onClick={handleClear}>
              Clear search
            </Button>
          </div>
        </div>
      ) : (
        <div className={cn("space-y-10", isFetching && isPlaceholderData && "opacity-75")}>
          {(activeType === "all" && artists.length > 0) ||
          (activeType === "artists" && artistsTotal > 0) ? (
            <section aria-labelledby="search-artists-heading" className="space-y-4">
              <div className="flex items-center justify-between gap-4">
                <h2 id="search-artists-heading" className="text-xl font-semibold text-zinc-100">
                  Artists
                </h2>
                {activeType === "all" && artistsTotal > artists.length ? (
                  <Button
                    variant="ghost"
                    onClick={() => handleTypeChange("artists")}
                    className="px-2.5 py-1 text-xs text-emerald-400 hover:text-emerald-300"
                  >
                    View all ({artistsTotal})
                  </Button>
                ) : null}
              </div>
              {artists.length > 0 ? (
                <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
                  {artists.map((artist) => (
                    <ArtistCard key={artist.id} artist={artist} />
                  ))}
                </div>
              ) : (
                <div className="flex flex-col items-center gap-3 rounded-xl border border-zinc-800 bg-zinc-900/40 p-8 text-center">
                  <p className="text-sm text-zinc-300">No artists on page {activePage}.</p>
                  <Button variant="secondary" onClick={() => handlePageChange(1)}>
                    Go to page 1
                  </Button>
                </div>
              )}
              {activeType === "artists" ? (
                <PaginationControls
                  page={activePage}
                  pageSize={pageSize}
                  total={artistsTotal}
                  onPageChange={handlePageChange}
                />
              ) : null}
            </section>
          ) : null}

          {(activeType === "all" && albums.length > 0) ||
          (activeType === "albums" && albumsTotal > 0) ? (
            <section aria-labelledby="search-albums-heading" className="space-y-4">
              <div className="flex items-center justify-between gap-4">
                <h2 id="search-albums-heading" className="text-xl font-semibold text-zinc-100">
                  Albums
                </h2>
                {activeType === "all" && albumsTotal > albums.length ? (
                  <Button
                    variant="ghost"
                    onClick={() => handleTypeChange("albums")}
                    className="px-2.5 py-1 text-xs text-emerald-400 hover:text-emerald-300"
                  >
                    View all ({albumsTotal})
                  </Button>
                ) : null}
              </div>
              {albums.length > 0 ? (
                <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
                  {albums.map((album) => (
                    <AlbumCard key={album.id} album={album} />
                  ))}
                </div>
              ) : (
                <div className="flex flex-col items-center gap-3 rounded-xl border border-zinc-800 bg-zinc-900/40 p-8 text-center">
                  <p className="text-sm text-zinc-300">No albums on page {activePage}.</p>
                  <Button variant="secondary" onClick={() => handlePageChange(1)}>
                    Go to page 1
                  </Button>
                </div>
              )}
              {activeType === "albums" ? (
                <PaginationControls
                  page={activePage}
                  pageSize={pageSize}
                  total={albumsTotal}
                  onPageChange={handlePageChange}
                />
              ) : null}
            </section>
          ) : null}

          {(activeType === "all" && tracks.length > 0) ||
          (activeType === "tracks" && tracksTotal > 0) ? (
            <section aria-labelledby="search-tracks-heading" className="space-y-3">
              <div className="flex items-center justify-between gap-4">
                <h2 id="search-tracks-heading" className="text-xl font-semibold text-zinc-100">
                  Tracks
                </h2>
                {activeType === "all" && tracksTotal > tracks.length ? (
                  <Button
                    variant="ghost"
                    onClick={() => handleTypeChange("tracks")}
                    className="px-2.5 py-1 text-xs text-emerald-400 hover:text-emerald-300"
                  >
                    View all ({tracksTotal})
                  </Button>
                ) : null}
              </div>
              {tracks.length > 0 ? (
                <div className="divide-y divide-zinc-800/60 rounded-xl border border-zinc-800/80 bg-zinc-900/30 p-2">
                  {tracks.map((track) => (
                    <TrackRow key={track.id} track={track} queue={tracks} playSource="search" />
                  ))}
                </div>
              ) : (
                <div className="flex flex-col items-center gap-3 rounded-xl border border-zinc-800 bg-zinc-900/40 p-8 text-center">
                  <p className="text-sm text-zinc-300">No tracks on page {activePage}.</p>
                  <Button variant="secondary" onClick={() => handlePageChange(1)}>
                    Go to page 1
                  </Button>
                </div>
              )}
              {activeType === "tracks" ? (
                <PaginationControls
                  page={activePage}
                  pageSize={pageSize}
                  total={tracksTotal}
                  onPageChange={handlePageChange}
                />
              ) : null}
            </section>
          ) : null}
        </div>
      )}
    </div>
  );
}
