import { useEffect, useId, useMemo, useRef, useState } from "react";
import { Check, ListPlus, Loader2, X } from "lucide-react";
import { useAuthQuery } from "@/shared/api/auth";
import { ApiClientError } from "@/shared/api/client";
import {
  type PlaylistSummary,
  useAddPlaylistTrackMutation,
  useMyPlaylistsQuery,
} from "@/shared/api/library";
import { cn } from "@/shared/lib/utils";

const PLAYLIST_PAGE_SIZE = 50;
const MAX_PLAYLIST_ITEMS = 100;

type MenuFeedback = {
  tone: "success" | "error";
  message: string;
};

function isAbortError(err: unknown): boolean {
  return err instanceof DOMException && err.name === "AbortError";
}

export function AddToPlaylistMenu({
  trackId,
  trackTitle,
  className,
}: {
  trackId: string;
  trackTitle: string;
  className?: string;
}) {
  const { data: authUser } = useAuthQuery();
  const isAuthenticated = Boolean(authUser);
  const authUserId = authUser?.id ?? null;

  const menuId = useId();
  const containerRef = useRef<HTMLDivElement | null>(null);
  const triggerRef = useRef<HTMLButtonElement | null>(null);
  const menuRef = useRef<HTMLDivElement | null>(null);
  const pendingFocusRef = useRef(false);
  const isSubmittingRef = useRef(false);
  const authUserIdRef = useRef<string | null>(authUserId);
  authUserIdRef.current = authUserId;

  const [isOpen, setIsOpen] = useState(false);
  const [loadMoreEnabled, setLoadMoreEnabled] = useState(false);
  const [pendingPlaylistId, setPendingPlaylistId] = useState<string | null>(null);
  const [feedback, setFeedback] = useState<MenuFeedback | null>(null);

  const page1Query = useMyPlaylistsQuery(1, PLAYLIST_PAGE_SIZE, isOpen && isAuthenticated);
  const page2Query = useMyPlaylistsQuery(
    2,
    PLAYLIST_PAGE_SIZE,
    isOpen && isAuthenticated && loadMoreEnabled
  );
  const addMutation = useAddPlaylistTrackMutation();

  const playlists = useMemo<PlaylistSummary[]>(() => {
    const seen = new Set<string>();
    const merged: PlaylistSummary[] = [];
    for (const item of [
      ...(page1Query.data?.items ?? []),
      ...(page2Query.data?.items ?? []),
    ]) {
      if (!seen.has(item.id) && merged.length < MAX_PLAYLIST_ITEMS) {
        seen.add(item.id);
        merged.push(item);
      }
    }
    return merged;
  }, [page1Query.data, page2Query.data]);

  const totalPlaylists = page2Query.data?.total ?? page1Query.data?.total ?? 0;
  const hasMoreWithinCap =
    !loadMoreEnabled &&
    (page1Query.data?.items.length ?? 0) === PLAYLIST_PAGE_SIZE &&
    totalPlaylists > playlists.length &&
    playlists.length < MAX_PLAYLIST_ITEMS;
  const isCapped =
    totalPlaylists > MAX_PLAYLIST_ITEMS && playlists.length >= MAX_PLAYLIST_ITEMS;

  // Reset menu state on auth transition so no user-scoped UI feedback leaks across accounts.
  useEffect(() => {
    setIsOpen(false);
    setLoadMoreEnabled(false);
    setPendingPlaylistId(null);
    setFeedback(null);
    pendingFocusRef.current = false;
    isSubmittingRef.current = false;
  }, [authUserId]);

  // Close menu on outside click/pointerdown.
  useEffect(() => {
    if (!isOpen) return;
    const handleOutside = (event: MouseEvent) => {
      if (containerRef.current && !containerRef.current.contains(event.target as Node)) {
        setIsOpen(false);
      }
    };
    document.addEventListener("mousedown", handleOutside);
    return () => {
      document.removeEventListener("mousedown", handleOutside);
    };
  }, [isOpen]);

  // Move focus to the first enabled menuitem when opened and options finish loading.
  useEffect(() => {
    if (!isOpen || !pendingFocusRef.current || playlists.length === 0) {
      return;
    }
    const firstItem = menuRef.current?.querySelector<HTMLButtonElement>(
      '[role="menuitem"]:not(:disabled)'
    );
    if (firstItem) {
      firstItem.focus();
      pendingFocusRef.current = false;
    }
  }, [isOpen, playlists]);

  if (!isAuthenticated) {
    return null;
  }

  const closeMenu = (restoreFocus = false) => {
    setIsOpen(false);
    pendingFocusRef.current = false;
    if (restoreFocus) {
      triggerRef.current?.focus();
    }
  };

  const handleToggle = (event: React.MouseEvent<HTMLButtonElement>) => {
    event.stopPropagation();
    if (isOpen) {
      closeMenu(false);
    } else {
      setFeedback(null);
      pendingFocusRef.current = true;
      setIsOpen(true);
    }
  };

  const handleMenuKeyDown = (event: React.KeyboardEvent<HTMLDivElement>) => {
    event.stopPropagation();
    if (event.key === "Escape") {
      event.preventDefault();
      closeMenu(true);
      return;
    }

    const items = Array.from(
      menuRef.current?.querySelectorAll<HTMLButtonElement>('[role="menuitem"]:not(:disabled)') ?? []
    );
    if (items.length === 0) {
      return;
    }

    const currentIndex = items.indexOf(document.activeElement as HTMLButtonElement);
    if (event.key === "ArrowDown") {
      event.preventDefault();
      const nextIndex = currentIndex < 0 ? 0 : (currentIndex + 1) % items.length;
      items[nextIndex]?.focus();
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      const prevIndex =
        currentIndex < 0 ? items.length - 1 : (currentIndex - 1 + items.length) % items.length;
      items[prevIndex]?.focus();
    } else if (event.key === "Home") {
      event.preventDefault();
      items[0]?.focus();
    } else if (event.key === "End") {
      event.preventDefault();
      items[items.length - 1]?.focus();
    }
  };

  const handleSelectPlaylist = (
    event: React.MouseEvent<HTMLButtonElement>,
    playlist: PlaylistSummary
  ) => {
    event.stopPropagation();
    if (addMutation.isPending || isSubmittingRef.current || !authUserIdRef.current) {
      return;
    }

    const requestOwnerId = authUserIdRef.current;
    isSubmittingRef.current = true;
    setPendingPlaylistId(playlist.id);
    setFeedback(null);

    addMutation.mutate(
      { playlistId: playlist.id, trackId },
      {
        onSuccess: () => {
          if (authUserIdRef.current !== requestOwnerId) {
            return;
          }
          setFeedback({
            tone: "success",
            message: `Added to ${playlist.name}`,
          });
        },
        onError: (err) => {
          if (isAbortError(err) || authUserIdRef.current !== requestOwnerId) {
            return;
          }
          const fallback =
            err instanceof ApiClientError && err.status === 409
              ? "This track is already in that playlist."
              : "Failed to add track to playlist.";
          setFeedback({
            tone: "error",
            message: err instanceof Error && err.message ? err.message : fallback,
          });
        },
        onSettled: () => {
          if (authUserIdRef.current === requestOwnerId) {
            isSubmittingRef.current = false;
            setPendingPlaylistId(null);
          }
        },
      }
    );
  };

  return (
    <div
      ref={containerRef}
      className="relative inline-flex items-center"
      onClick={(e) => e.stopPropagation()}
      onKeyDown={isOpen ? handleMenuKeyDown : undefined}
    >
      <button
        ref={triggerRef}
        type="button"
        onClick={handleToggle}
        aria-label={`Add ${trackTitle} to playlist`}
        aria-haspopup="menu"
        aria-expanded={isOpen}
        aria-controls={isOpen ? menuId : undefined}
        className={cn(
          "flex h-7 w-7 items-center justify-center rounded-full text-zinc-400 transition-colors hover:bg-zinc-800 hover:text-zinc-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400",
          isOpen && "bg-zinc-800 text-zinc-100",
          className
        )}
      >
        <ListPlus className="h-4 w-4" aria-hidden="true" />
      </button>

      {isOpen ? (
        <div
          className="absolute right-0 top-full z-40 mt-1.5 w-64 rounded-xl border border-zinc-800 bg-zinc-950 p-2 shadow-xl"
          onClick={(e) => e.stopPropagation()}
        >
          <div className="mb-1.5 flex items-center justify-between px-2 py-1">
            <span className="text-xs font-semibold text-zinc-200">Add to playlist</span>
            <button
              type="button"
              onClick={(e) => {
                e.stopPropagation();
                closeMenu(true);
              }}
              aria-label="Close playlist menu"
              className="rounded p-0.5 text-zinc-400 hover:bg-zinc-800 hover:text-zinc-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400"
            >
              <X className="h-3.5 w-3.5" aria-hidden="true" />
            </button>
          </div>

          {page1Query.isLoading ? (
            <div className="flex items-center gap-2 px-2 py-3 text-xs text-zinc-400">
              <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
              <span>Loading playlists...</span>
            </div>
          ) : page1Query.isError ? (
            <div role="alert" className="space-y-2 px-2 py-2 text-xs text-rose-300">
              <p>
                {page1Query.error instanceof Error
                  ? page1Query.error.message
                  : "Unable to load playlists."}
              </p>
              <button
                type="button"
                onClick={(e) => {
                  e.stopPropagation();
                  void page1Query.refetch();
                }}
                className="rounded bg-zinc-800 px-2.5 py-1 text-xs font-medium text-zinc-100 hover:bg-zinc-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400"
              >
                Retry
              </button>
            </div>
          ) : playlists.length === 0 ? (
            <p className="px-2 py-3 text-xs text-zinc-400">
              No playlists yet. Create one in Library to add tracks.
            </p>
          ) : (
            <div
              ref={menuRef}
              id={menuId}
              role="menu"
              aria-label={`Playlists for ${trackTitle}`}
              className="max-h-60 space-y-0.5 overflow-y-auto"
            >
              {playlists.map((playlist) => {
                const isAddingThis = pendingPlaylistId === playlist.id && addMutation.isPending;
                return (
                  <button
                    key={playlist.id}
                    type="button"
                    role="menuitem"
                    disabled={addMutation.isPending}
                    onClick={(e) => handleSelectPlaylist(e, playlist)}
                    className="flex w-full items-center justify-between gap-2 rounded-lg px-2.5 py-2 text-left text-xs text-zinc-200 transition-colors hover:bg-zinc-800 focus-visible:bg-zinc-800 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400 disabled:pointer-events-none disabled:opacity-50"
                  >
                    <span className="truncate font-medium">{playlist.name}</span>
                    {isAddingThis ? (
                      <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin" aria-hidden="true" />
                    ) : (
                      <span className="shrink-0 text-[11px] text-zinc-500">
                        {playlist.track_count}
                      </span>
                    )}
                  </button>
                );
              })}
            </div>
          )}

          {loadMoreEnabled && page2Query.isLoading ? (
            <div className="flex items-center gap-2 px-2 py-2 text-xs text-zinc-400">
              <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
              <span>Loading more playlists...</span>
            </div>
          ) : null}

          {loadMoreEnabled && page2Query.isError ? (
            <div role="alert" className="mt-1 space-y-1.5 px-2 py-1 text-xs text-rose-300">
              <p>
                {page2Query.error instanceof Error
                  ? page2Query.error.message
                  : "Unable to load more playlists."}
              </p>
              <button
                type="button"
                onClick={(e) => {
                  e.stopPropagation();
                  void page2Query.refetch();
                }}
                className="rounded bg-zinc-800 px-2.5 py-1 text-xs font-medium text-zinc-100 hover:bg-zinc-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400"
              >
                Retry
              </button>
            </div>
          ) : null}

          {hasMoreWithinCap ? (
            <button
              type="button"
              onClick={(e) => {
                e.stopPropagation();
                setLoadMoreEnabled(true);
              }}
              className="mt-1.5 w-full rounded-lg border border-zinc-800 px-2.5 py-1.5 text-xs font-medium text-zinc-300 transition-colors hover:bg-zinc-800 hover:text-zinc-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400"
            >
              Load more playlists
            </button>
          ) : null}

          {isCapped ? (
            <p className="mt-1.5 px-2 text-[11px] text-zinc-500">
              Showing first {MAX_PLAYLIST_ITEMS} of {totalPlaylists} playlists.
            </p>
          ) : null}

          {feedback ? (
            <div
              role={feedback.tone === "error" ? "alert" : "status"}
              className={cn(
                "mt-2 flex items-center gap-1.5 rounded-md border px-2 py-1.5 text-[11px]",
                feedback.tone === "success"
                  ? "border-emerald-500/40 bg-emerald-950/40 text-emerald-300"
                  : "border-rose-500/40 bg-rose-950/40 text-rose-300"
              )}
            >
              {feedback.tone === "success" ? (
                <Check className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              ) : null}
              <span>{feedback.message}</span>
            </div>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}
