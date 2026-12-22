import { type FormEvent, useEffect, useRef, useState } from "react";
import { Clock, Globe, Heart, ListMusic, Lock, Plus } from "lucide-react";
import { Link, useSearchParams } from "react-router-dom";
import { LibraryPagination, parseLibraryPage } from "@/features/library/LibraryPagination";
import { useAuthQuery } from "@/shared/api/auth";
import { ApiClientError } from "@/shared/api/client";
import {
  type PlaylistVisibility,
  useCreatePlaylistMutation,
  useMyPlaylistsQuery,
} from "@/shared/api/library";
import { Button } from "@/shared/ui/Button";
import { EmptyState, ErrorState, Skeleton } from "@/shared/ui/States";

const PLAYLISTS_PAGE_SIZE = 20;
const MAX_PLAYLIST_NAME_LENGTH = 150;
const MAX_PLAYLIST_DESCRIPTION_LENGTH = 1000;

function isAbortError(err: unknown): boolean {
  return err instanceof DOMException && err.name === "AbortError";
}

function formatTrackCount(count: number): string {
  return count === 1 ? "1 track" : `${count} tracks`;
}

export function LibraryPage() {
  const [searchParams, setSearchParams] = useSearchParams();
  const page = parseLibraryPage(searchParams.get("page"));

  const { data: authUser } = useAuthQuery();
  const authUserId = authUser?.id ?? null;
  const authUserIdRef = useRef<string | null>(authUserId);
  authUserIdRef.current = authUserId;

  const playlistsQuery = useMyPlaylistsQuery(page, PLAYLISTS_PAGE_SIZE, Boolean(authUser));
  const createMutation = useCreatePlaylistMutation();
  const resetCreateMutation = createMutation.reset;

  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [visibility, setVisibility] = useState<PlaylistVisibility>("private");
  const [formError, setFormError] = useState<string | null>(null);
  const [createdPlaylist, setCreatedPlaylist] = useState<{ id: string; name: string } | null>(null);

  const submissionSeqRef = useRef(0);
  const activeSubmissionRef = useRef<number | null>(null);

  // Clear local form state on auth transitions so nothing leaks across accounts.
  useEffect(() => {
    setName("");
    setDescription("");
    setVisibility("private");
    setFormError(null);
    setCreatedPlaylist(null);
    activeSubmissionRef.current = null;
    resetCreateMutation();
  }, [authUserId, resetCreateMutation]);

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

  const handleCreatePlaylist = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (createMutation.isPending || activeSubmissionRef.current !== null || !authUserIdRef.current) {
      return;
    }

    setFormError(null);
    setCreatedPlaylist(null);
    createMutation.reset();

    const trimmedName = name.trim();
    const trimmedDescription = description.trim();

    if (trimmedName.length === 0) {
      setFormError("Playlist name is required.");
      return;
    }
    if (trimmedName.length > MAX_PLAYLIST_NAME_LENGTH) {
      setFormError(`Playlist name must be ${MAX_PLAYLIST_NAME_LENGTH} characters or fewer.`);
      return;
    }
    if (trimmedDescription.length > MAX_PLAYLIST_DESCRIPTION_LENGTH) {
      setFormError(
        `Description must be ${MAX_PLAYLIST_DESCRIPTION_LENGTH.toLocaleString()} characters or fewer.`
      );
      return;
    }

    const requestOwnerId = authUserIdRef.current;
    const submissionId = ++submissionSeqRef.current;
    activeSubmissionRef.current = submissionId;

    try {
      const created = await createMutation.mutateAsync({
        name: trimmedName,
        description: trimmedDescription || null,
        visibility,
      });
      if (authUserIdRef.current !== requestOwnerId || activeSubmissionRef.current !== submissionId) {
        return;
      }
      setName("");
      setDescription("");
      setVisibility("private");
      setCreatedPlaylist({ id: created.id, name: created.name });
      if (page !== 1) {
        handlePageChange(1);
      }
    } catch (err) {
      if (
        isAbortError(err) ||
        authUserIdRef.current !== requestOwnerId ||
        activeSubmissionRef.current !== submissionId
      ) {
        return;
      }
      setFormError(err instanceof Error && err.message ? err.message : "Failed to create playlist.");
    } finally {
      if (activeSubmissionRef.current === submissionId) {
        activeSubmissionRef.current = null;
      }
    }
  };

  const playlists = playlistsQuery.data?.items ?? [];
  const total = playlistsQuery.data?.total ?? 0;
  const isAuthError =
    playlistsQuery.error instanceof ApiClientError && playlistsQuery.error.status === 401;

  return (
    <div className="mx-auto max-w-5xl space-y-8">
      <header className="space-y-2">
        <h1 className="text-3xl font-bold tracking-tight text-zinc-50">Your Library</h1>
        <p className="text-sm text-zinc-400">
          Access your liked tracks, listening history, and personal playlists.
        </p>
      </header>

      <section aria-labelledby="library-quick-links-heading" className="space-y-3">
        <h2 id="library-quick-links-heading" className="sr-only">
          Quick library links
        </h2>
        <div className="grid gap-4 sm:grid-cols-2">
          <Link
            to="/liked"
            className="group flex items-center gap-4 rounded-xl border border-zinc-800 bg-zinc-900/50 p-5 transition-colors hover:border-emerald-500/40 hover:bg-zinc-900 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400"
          >
            <div className="flex h-12 w-12 shrink-0 items-center justify-center rounded-lg bg-emerald-500/15 text-emerald-400">
              <Heart className="h-6 w-6" aria-hidden="true" />
            </div>
            <div className="min-w-0">
              <p className="font-semibold text-zinc-100 group-hover:text-emerald-300">
                Liked Tracks
              </p>
              <p className="text-xs text-zinc-400">Songs you have saved to your collection.</p>
            </div>
          </Link>

          <Link
            to="/recently-played"
            className="group flex items-center gap-4 rounded-xl border border-zinc-800 bg-zinc-900/50 p-5 transition-colors hover:border-emerald-500/40 hover:bg-zinc-900 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400"
          >
            <div className="flex h-12 w-12 shrink-0 items-center justify-center rounded-lg bg-zinc-800 text-zinc-200">
              <Clock className="h-6 w-6" aria-hidden="true" />
            </div>
            <div className="min-w-0">
              <p className="font-semibold text-zinc-100 group-hover:text-emerald-300">
                Recently Played
              </p>
              <p className="text-xs text-zinc-400">Your latest listening history by track.</p>
            </div>
          </Link>
        </div>
      </section>

      <section
        aria-labelledby="create-playlist-heading"
        className="rounded-xl border border-zinc-800 bg-zinc-900/40 p-5 space-y-4"
      >
        <div className="flex items-center gap-2">
          <Plus className="h-4 w-4 text-emerald-400" aria-hidden="true" />
          <h2 id="create-playlist-heading" className="text-lg font-semibold text-zinc-100">
            Create playlist
          </h2>
        </div>

        {formError ? (
          <div
            role="alert"
            className="rounded-lg border border-red-900/60 bg-red-950/40 px-4 py-3 text-sm text-red-200"
          >
            {formError}
          </div>
        ) : null}

        {createdPlaylist ? (
          <div
            role="status"
            className="rounded-lg border border-emerald-800/60 bg-emerald-950/40 px-4 py-3 text-sm text-emerald-200"
          >
            Created playlist{" "}
            <Link
              to={`/playlist/${createdPlaylist.id}`}
              className="font-semibold underline underline-offset-2 hover:text-emerald-100"
            >
              {createdPlaylist.name}
            </Link>
            .
          </div>
        ) : null}

        <form noValidate onSubmit={(e) => void handleCreatePlaylist(e)} className="space-y-4">
          <div className="grid gap-4 sm:grid-cols-2">
            <div className="space-y-1.5">
              <label htmlFor="playlist-name" className="block text-sm font-medium text-zinc-200">
                Playlist name
              </label>
              <input
                id="playlist-name"
                name="name"
                type="text"
                required
                maxLength={MAX_PLAYLIST_NAME_LENGTH}
                disabled={createMutation.isPending}
                value={name}
                onChange={(event) => {
                  setName(event.target.value);
                  if (formError) setFormError(null);
                  if (createdPlaylist) setCreatedPlaylist(null);
                }}
                placeholder="Late Night Coding"
                className="w-full rounded-lg border border-zinc-700 bg-zinc-950 px-3 py-2 text-sm text-zinc-100 placeholder:text-zinc-500 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400 disabled:opacity-50"
              />
            </div>

            <div className="space-y-1.5">
              <label
                htmlFor="playlist-visibility"
                className="block text-sm font-medium text-zinc-200"
              >
                Visibility
              </label>
              <select
                id="playlist-visibility"
                name="visibility"
                disabled={createMutation.isPending}
                value={visibility}
                onChange={(event) => setVisibility(event.target.value as PlaylistVisibility)}
                className="w-full rounded-lg border border-zinc-700 bg-zinc-950 px-3 py-2 text-sm text-zinc-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400 disabled:opacity-50"
              >
                <option value="private">Private</option>
                <option value="public">Public (shareable link)</option>
              </select>
            </div>
          </div>

          <div className="space-y-1.5">
            <label
              htmlFor="playlist-description"
              className="block text-sm font-medium text-zinc-200"
            >
              Description <span className="text-zinc-500">(optional)</span>
            </label>
            <textarea
              id="playlist-description"
              name="description"
              rows={2}
              maxLength={MAX_PLAYLIST_DESCRIPTION_LENGTH}
              disabled={createMutation.isPending}
              value={description}
              onChange={(event) => {
                setDescription(event.target.value);
                if (formError) setFormError(null);
                if (createdPlaylist) setCreatedPlaylist(null);
              }}
              placeholder="A short note about this playlist"
              className="w-full rounded-lg border border-zinc-700 bg-zinc-950 px-3 py-2 text-sm text-zinc-100 placeholder:text-zinc-500 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400 disabled:opacity-50"
            />
          </div>

          <div className="flex justify-end">
            <Button type="submit" disabled={createMutation.isPending} className="gap-2">
              <Plus className="h-4 w-4" aria-hidden="true" />
              {createMutation.isPending ? "Creating..." : "Create playlist"}
            </Button>
          </div>
        </form>
      </section>

      <section aria-labelledby="your-playlists-heading" className="space-y-4">
        <div className="flex items-center justify-between gap-4">
          <h2 id="your-playlists-heading" className="text-xl font-semibold text-zinc-100">
            Playlists
          </h2>
          {!playlistsQuery.isLoading && !playlistsQuery.isError && total > 0 ? (
            <span className="text-xs text-zinc-400">
              {total} {total === 1 ? "playlist" : "playlists"}
            </span>
          ) : null}
        </div>

        {playlistsQuery.isLoading ? (
          <div className="grid gap-4 sm:grid-cols-2" aria-label="Loading playlists" aria-busy="true">
            {Array.from({ length: 4 }).map((_, idx) => (
              <Skeleton key={idx} className="h-28 w-full rounded-xl" />
            ))}
          </div>
        ) : playlistsQuery.isError && !isAuthError ? (
          <ErrorState
            title="Unable to load playlists"
            message={
              playlistsQuery.error instanceof Error
                ? playlistsQuery.error.message
                : "Failed to load your playlists."
            }
            onRetry={() => void playlistsQuery.refetch()}
          />
        ) : playlists.length === 0 && total > 0 && page > 1 ? (
          <div className="flex flex-col items-center gap-3 rounded-xl border border-zinc-800 bg-zinc-900/40 p-8 text-center">
            <p className="text-sm text-zinc-300">No playlists on page {page}.</p>
            <Button variant="secondary" onClick={() => handlePageChange(1)}>
              Back to page 1
            </Button>
          </div>
        ) : playlists.length === 0 ? (
          <EmptyState
            title="No playlists yet"
            description="Create your first playlist above to organize tracks from the catalog."
          />
        ) : (
          <>
            <div className="grid gap-4 sm:grid-cols-2">
              {playlists.map((playlist) => (
                <Link
                  key={playlist.id}
                  to={`/playlist/${playlist.id}`}
                  className="group flex flex-col justify-between gap-3 rounded-xl border border-zinc-800 bg-zinc-900/40 p-5 transition-colors hover:border-emerald-500/40 hover:bg-zinc-900 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400"
                >
                  <div className="space-y-1.5">
                    <div className="flex items-start justify-between gap-3">
                      <div className="flex min-w-0 items-center gap-2.5">
                        <ListMusic
                          className="h-4 w-4 shrink-0 text-emerald-400"
                          aria-hidden="true"
                        />
                        <h3 className="truncate font-semibold text-zinc-100 group-hover:text-emerald-300">
                          {playlist.name}
                        </h3>
                      </div>
                      <span className="inline-flex shrink-0 items-center gap-1 rounded-full bg-zinc-800 px-2 py-0.5 text-[11px] font-medium text-zinc-300">
                        {playlist.visibility === "public" ? (
                          <Globe className="h-3 w-3 text-emerald-400" aria-hidden="true" />
                        ) : (
                          <Lock className="h-3 w-3 text-zinc-400" aria-hidden="true" />
                        )}
                        <span className="capitalize">{playlist.visibility}</span>
                      </span>
                    </div>
                    {playlist.description ? (
                      <p className="line-clamp-2 text-xs text-zinc-400">{playlist.description}</p>
                    ) : null}
                  </div>
                  <p className="text-xs text-zinc-500">{formatTrackCount(playlist.track_count)}</p>
                </Link>
              ))}
            </div>

            <LibraryPagination
              page={page}
              pageSize={PLAYLISTS_PAGE_SIZE}
              total={total}
              label="Playlists pagination"
              itemLabel="playlists"
              onPageChange={handlePageChange}
            />
          </>
        )}
      </section>
    </div>
  );
}
