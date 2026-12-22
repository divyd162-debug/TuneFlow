import { type FormEvent, useEffect, useRef, useState } from "react";
import {
  ArrowDown,
  ArrowLeft,
  ArrowUp,
  Globe,
  ListMusic,
  Lock,
  Pencil,
  Play,
  Trash2,
} from "lucide-react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { TrackRow } from "@/features/catalog/TrackRow";
import { useAuthQuery } from "@/shared/api/auth";
import { ApiClientError } from "@/shared/api/client";
import {
  type PlaylistUpdatePayload,
  type PlaylistVisibility,
  useDeletePlaylistMutation,
  usePlaylistDetailQuery,
  useRemovePlaylistTrackMutation,
  useReorderPlaylistTracksMutation,
  useUpdatePlaylistMutation,
} from "@/shared/api/library";
import { Button } from "@/shared/ui/Button";
import { EmptyState, ErrorState, Skeleton } from "@/shared/ui/States";
import { usePlayerStore } from "@/stores/playerStore";

const MAX_PLAYLIST_NAME_LENGTH = 150;
const MAX_PLAYLIST_DESCRIPTION_LENGTH = 1000;

type TrackFocusTarget =
  | { type: "move"; trackId: string; preferred: "up" | "down" }
  | { type: "remove"; trackId: string | null };

function isAbortError(err: unknown): boolean {
  return err instanceof DOMException && err.name === "AbortError";
}

function formatTrackCount(count: number): string {
  return count === 1 ? "1 track" : `${count} tracks`;
}

export function PlaylistDetailPage() {
  const { playlistId } = useParams<{ playlistId: string }>();
  const navigate = useNavigate();
  const { data: authUser } = useAuthQuery();
  const authUserId = authUser?.id ?? null;

  const deleteMutation = useDeletePlaylistMutation();
  const removeMutation = useRemovePlaylistTrackMutation();
  const reorderMutation = useReorderPlaylistTracksMutation();
  const playTrack = usePlayerStore((s) => s.playTrack);
  const isDeletingCurrentPlaylist =
    deleteMutation.variables === playlistId &&
    (deleteMutation.isPending || deleteMutation.isSuccess);
  const isDeletedCurrentPlaylist =
    deleteMutation.variables === playlistId && deleteMutation.isSuccess;
  const playlistQuery = usePlaylistDetailQuery(playlistId, !isDeletingCurrentPlaylist);

  const updateMutation = useUpdatePlaylistMutation();
  const resetUpdateMutation = updateMutation.reset;
  const resetDeleteMutation = deleteMutation.reset;
  const resetRemoveMutation = removeMutation.reset;
  const resetReorderMutation = reorderMutation.reset;
  const refetchPlaylist = playlistQuery.refetch;

  const [isEditing, setIsEditing] = useState(false);
  const [editName, setEditName] = useState("");
  const [editDescription, setEditDescription] = useState("");
  const [editVisibility, setEditVisibility] = useState<PlaylistVisibility>("private");
  const [editError, setEditError] = useState<string | null>(null);

  const [isConfirmingDelete, setIsConfirmingDelete] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);

  const [actionStatus, setActionStatus] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [pendingTrackId, setPendingTrackId] = useState<string | null>(null);

  const authUserIdRef = useRef<string | null>(authUserId);
  authUserIdRef.current = authUserId;
  const playlistIdRef = useRef<string | undefined>(playlistId);
  playlistIdRef.current = playlistId;

  const submissionSeqRef = useRef(0);
  const activeSubmissionRef = useRef<number | null>(null);
  const deleteTriggerRef = useRef<HTMLButtonElement | null>(null);
  const cancelDeleteRef = useRef<HTMLButtonElement | null>(null);
  const editNameInputRef = useRef<HTMLInputElement | null>(null);
  const tracksSectionRef = useRef<HTMLElement | null>(null);
  const tracksHeadingRef = useRef<HTMLHeadingElement | null>(null);
  const pendingFocusTargetRef = useRef<TrackFocusTarget | null>(null);

  // Reset local interactive UI and mutation state across account or playlist transitions.
  useEffect(() => {
    setIsEditing(false);
    setEditName("");
    setEditDescription("");
    setEditVisibility("private");
    setEditError(null);
    setIsConfirmingDelete(false);
    setDeleteError(null);
    setActionStatus(null);
    setActionError(null);
    setPendingTrackId(null);
    activeSubmissionRef.current = null;
    pendingFocusTargetRef.current = null;
    resetUpdateMutation();
    resetDeleteMutation();
    resetRemoveMutation();
    resetReorderMutation();
  }, [
    authUserId,
    playlistId,
    resetUpdateMutation,
    resetDeleteMutation,
    resetRemoveMutation,
    resetReorderMutation,
  ]);

  // Focus the Cancel button when the accessible delete confirmation opens.
  useEffect(() => {
    if (isConfirmingDelete) {
      cancelDeleteRef.current?.focus();
    }
  }, [isConfirmingDelete]);

  // Focus the name input when the edit form opens.
  useEffect(() => {
    if (isEditing) {
      editNameInputRef.current?.focus();
    }
  }, [isEditing]);

  const currentTracks = playlistQuery.data?.tracks;
  const isMutatingNow =
    updateMutation.isPending ||
    deleteMutation.isPending ||
    removeMutation.isPending ||
    reorderMutation.isPending;

  // Restore focus to an available control or the Tracks heading after move/remove settles.
  useEffect(() => {
    if (isMutatingNow || !pendingFocusTargetRef.current || !currentTracks) {
      return;
    }
    const target = pendingFocusTargetRef.current;
    pendingFocusTargetRef.current = null;

    if (target.type === "move") {
      const idx = currentTracks.findIndex((item) => item.track.id === target.trackId);
      if (idx >= 0) {
        const preferredOrder: Array<"up" | "down"> =
          target.preferred === "up" ? ["up", "down"] : ["down", "up"];
        for (const dir of preferredOrder) {
          const btn = tracksSectionRef.current?.querySelector<HTMLButtonElement>(
            `[data-track-action="${target.trackId}:${dir}"]:not(:disabled)`
          );
          if (btn) {
            btn.focus();
            return;
          }
        }
      }
      tracksHeadingRef.current?.focus();
      return;
    }

    if (target.trackId) {
      const nextRemoveBtn = tracksSectionRef.current?.querySelector<HTMLButtonElement>(
        `[data-track-action="${target.trackId}:remove"]:not(:disabled)`
      );
      if (nextRemoveBtn) {
        nextRemoveBtn.focus();
        return;
      }
    }
    tracksHeadingRef.current?.focus();
  }, [currentTracks, isMutatingNow]);

  if (isDeletedCurrentPlaylist || (isDeletingCurrentPlaylist && !playlistQuery.data)) {
    return (
      <div
        role="status"
        aria-live="polite"
        className="mx-auto max-w-3xl rounded-xl border border-emerald-800/60 bg-emerald-950/30 p-8 text-center"
      >
        <p className="text-sm font-medium text-emerald-200">
          Playlist deleted. Returning to your library...
        </p>
      </div>
    );
  }

  if (playlistQuery.isLoading) {
    return (
      <div
        className="mx-auto max-w-4xl space-y-6"
        aria-label="Loading playlist"
        aria-busy="true"
      >
        <Skeleton className="h-4 w-28" />
        <div className="space-y-3 border-b border-zinc-800/80 pb-5">
          <Skeleton className="h-5 w-20 rounded-full" />
          <Skeleton className="h-9 w-72" />
          <Skeleton className="h-4 w-96 max-w-full" />
        </div>
        <div className="space-y-2">
          {Array.from({ length: 4 }).map((_, idx) => (
            <Skeleton key={idx} className="h-14 w-full" />
          ))}
        </div>
      </div>
    );
  }

  if (playlistQuery.isError) {
    const err = playlistQuery.error;
    if (err instanceof ApiClientError && err.status === 404) {
      return (
        <div className="mx-auto max-w-3xl space-y-4">
          <EmptyState
            title="Playlist not found"
            description="This playlist does not exist or is not available."
          />
          <div className="flex flex-wrap justify-center gap-3">
            {authUser ? (
              <Link
                to="/library"
                className="inline-flex items-center justify-center rounded-lg bg-zinc-800 px-4 py-2 text-sm font-medium text-zinc-100 transition-colors hover:bg-zinc-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400"
              >
                Back to Library
              </Link>
            ) : null}
            <Link
              to="/"
              className="inline-flex items-center justify-center rounded-lg bg-zinc-800 px-4 py-2 text-sm font-medium text-zinc-100 transition-colors hover:bg-zinc-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400"
            >
              Browse catalog
            </Link>
          </div>
        </div>
      );
    }

    if (err instanceof ApiClientError && err.status === 403) {
      return (
        <div className="mx-auto max-w-3xl">
          <ErrorState
            title="Access denied"
            message={err.message || "You do not have permission to view this playlist."}
          />
        </div>
      );
    }

    return (
      <div className="mx-auto max-w-3xl">
        <ErrorState
          title="Unable to load playlist"
          message={err instanceof Error ? err.message : "Failed to load playlist."}
          onRetry={() => void refetchPlaylist()}
        />
      </div>
    );
  }

  const playlist = playlistQuery.data;
  if (!playlist) {
    return (
      <div className="mx-auto max-w-3xl">
        <EmptyState
          title="Playlist not found"
          description="This playlist does not exist or is not available."
        />
      </div>
    );
  }

  const isOwner = playlist.is_owner === true;
  const tracks = playlist.tracks.map((item) => item.track);
  const isStructuralPending =
    deleteMutation.isPending || removeMutation.isPending || reorderMutation.isPending;
  const isAnyPending = updateMutation.isPending || isStructuralPending;

  const openEditForm = () => {
    setEditName(playlist.name);
    setEditDescription(playlist.description ?? "");
    setEditVisibility(playlist.visibility);
    setEditError(null);
    setActionStatus(null);
    setActionError(null);
    setIsConfirmingDelete(false);
    setDeleteError(null);
    setIsEditing(true);
  };

  const closeEditForm = () => {
    setIsEditing(false);
    setEditError(null);
  };

  const closeDeleteConfirm = (restoreFocus = false) => {
    setIsConfirmingDelete(false);
    setDeleteError(null);
    if (restoreFocus) {
      deleteTriggerRef.current?.focus();
    }
  };

  const trimmedEditName = editName.trim();
  const trimmedEditDescription = editDescription.trim();
  const currentDescription = playlist.description ?? "";

  const patchPayload: PlaylistUpdatePayload = {};
  if (trimmedEditName !== playlist.name) {
    patchPayload.name = trimmedEditName;
  }
  if (trimmedEditDescription !== currentDescription) {
    patchPayload.description = trimmedEditDescription === "" ? null : trimmedEditDescription;
  }
  if (editVisibility !== playlist.visibility) {
    patchPayload.visibility = editVisibility;
  }
  const hasMetadataChanges = Object.keys(patchPayload).length > 0;

  const isCurrentScope = (
    ownerId: string | null,
    targetPlaylistId: string,
    submissionId: number
  ) =>
    authUserIdRef.current === ownerId &&
    playlistIdRef.current === targetPlaylistId &&
    activeSubmissionRef.current === submissionId;

  const handleSaveEdit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!isOwner || isAnyPending || activeSubmissionRef.current !== null || !authUserIdRef.current) {
      return;
    }

    setEditError(null);
    setActionStatus(null);
    setActionError(null);
    updateMutation.reset();

    if (trimmedEditName.length === 0) {
      setEditError("Playlist name is required.");
      return;
    }
    if (trimmedEditName.length > MAX_PLAYLIST_NAME_LENGTH) {
      setEditError(`Playlist name must be ${MAX_PLAYLIST_NAME_LENGTH} characters or fewer.`);
      return;
    }
    if (trimmedEditDescription.length > MAX_PLAYLIST_DESCRIPTION_LENGTH) {
      setEditError(
        `Description must be ${MAX_PLAYLIST_DESCRIPTION_LENGTH.toLocaleString()} characters or fewer.`
      );
      return;
    }
    if (!hasMetadataChanges) {
      return;
    }

    const requestOwnerId = authUserIdRef.current;
    const targetPlaylistId = playlist.id;
    const submissionId = ++submissionSeqRef.current;
    activeSubmissionRef.current = submissionId;

    try {
      await updateMutation.mutateAsync({
        playlistId: targetPlaylistId,
        payload: patchPayload,
      });
      if (!isCurrentScope(requestOwnerId, targetPlaylistId, submissionId)) {
        return;
      }
      setIsEditing(false);
      setActionStatus("Playlist updated.");
    } catch (err) {
      if (isAbortError(err) || !isCurrentScope(requestOwnerId, targetPlaylistId, submissionId)) {
        return;
      }
      const message =
        err instanceof Error && err.message ? err.message : "Failed to update playlist.";
      if (err instanceof ApiClientError && err.status === 403) {
        setActionError(message);
        setEditError(null);
        setIsEditing(false);
        void refetchPlaylist();
      } else {
        setEditError(message);
        if (err instanceof ApiClientError && err.status === 404) {
          void refetchPlaylist();
        }
      }
    } finally {
      if (activeSubmissionRef.current === submissionId) {
        activeSubmissionRef.current = null;
      }
    }
  };

  const handleConfirmDelete = async () => {
    if (!isOwner || isAnyPending || activeSubmissionRef.current !== null || !authUserIdRef.current) {
      return;
    }

    setDeleteError(null);
    setActionStatus(null);
    setActionError(null);
    deleteMutation.reset();

    const requestOwnerId = authUserIdRef.current;
    const targetPlaylistId = playlist.id;
    const submissionId = ++submissionSeqRef.current;
    activeSubmissionRef.current = submissionId;

    try {
      await deleteMutation.mutateAsync(targetPlaylistId);
      if (!isCurrentScope(requestOwnerId, targetPlaylistId, submissionId)) {
        return;
      }
      navigate("/library", { replace: true });
    } catch (err) {
      if (isAbortError(err) || !isCurrentScope(requestOwnerId, targetPlaylistId, submissionId)) {
        return;
      }
      const message =
        err instanceof Error && err.message ? err.message : "Failed to delete playlist.";
      if (err instanceof ApiClientError && err.status === 403) {
        setActionError(message);
        setDeleteError(null);
        setIsConfirmingDelete(false);
        void refetchPlaylist();
      } else {
        setDeleteError(message);
        if (err instanceof ApiClientError && err.status === 404) {
          void refetchPlaylist();
        }
      }
    } finally {
      if (activeSubmissionRef.current === submissionId) {
        activeSubmissionRef.current = null;
      }
    }
  };

  const handleRemoveTrack = async (trackId: string, trackTitle: string) => {
    if (!isOwner || isAnyPending || activeSubmissionRef.current !== null || !authUserIdRef.current) {
      return;
    }

    const removedIndex = tracks.findIndex((t) => t.id === trackId);
    const nextFocusTrackId =
      removedIndex >= 0 ? (tracks[removedIndex + 1]?.id ?? tracks[removedIndex - 1]?.id ?? null) : null;

    setActionError(null);
    setActionStatus(null);
    removeMutation.reset();

    const requestOwnerId = authUserIdRef.current;
    const targetPlaylistId = playlist.id;
    const submissionId = ++submissionSeqRef.current;
    activeSubmissionRef.current = submissionId;
    setPendingTrackId(trackId);

    try {
      await removeMutation.mutateAsync({ playlistId: targetPlaylistId, trackId });
      if (!isCurrentScope(requestOwnerId, targetPlaylistId, submissionId)) {
        return;
      }
      pendingFocusTargetRef.current = { type: "remove", trackId: nextFocusTrackId };
      setActionStatus(`Removed "${trackTitle}" from playlist.`);
    } catch (err) {
      if (isAbortError(err) || !isCurrentScope(requestOwnerId, targetPlaylistId, submissionId)) {
        return;
      }
      setActionError(
        err instanceof Error && err.message ? err.message : "Failed to remove track from playlist."
      );
      if (err instanceof ApiClientError && (err.status === 403 || err.status === 404)) {
        void refetchPlaylist();
      }
    } finally {
      if (activeSubmissionRef.current === submissionId) {
        activeSubmissionRef.current = null;
        setPendingTrackId(null);
      }
    }
  };

  const handleMoveTrack = async (index: number, direction: "up" | "down") => {
    if (!isOwner || isAnyPending || activeSubmissionRef.current !== null || !authUserIdRef.current) {
      return;
    }

    const targetIndex = direction === "up" ? index - 1 : index + 1;
    if (targetIndex < 0 || targetIndex >= tracks.length) {
      return;
    }

    const nextIds = tracks.map((t) => t.id);
    const currentId = nextIds[index]!;
    nextIds[index] = nextIds[targetIndex]!;
    nextIds[targetIndex] = currentId;

    setActionError(null);
    setActionStatus(null);
    reorderMutation.reset();

    const requestOwnerId = authUserIdRef.current;
    const targetPlaylistId = playlist.id;
    const submissionId = ++submissionSeqRef.current;
    activeSubmissionRef.current = submissionId;
    setPendingTrackId(currentId);

    try {
      await reorderMutation.mutateAsync({
        playlistId: targetPlaylistId,
        trackIds: nextIds,
      });
      if (!isCurrentScope(requestOwnerId, targetPlaylistId, submissionId)) {
        return;
      }
      pendingFocusTargetRef.current = {
        type: "move",
        trackId: currentId,
        preferred: direction,
      };
      setActionStatus("Playlist order updated.");
    } catch (err) {
      if (isAbortError(err) || !isCurrentScope(requestOwnerId, targetPlaylistId, submissionId)) {
        return;
      }
      setActionError(
        err instanceof Error && err.message ? err.message : "Failed to reorder playlist tracks."
      );
      if (
        err instanceof ApiClientError &&
        (err.status === 409 || err.status === 403 || err.status === 404)
      ) {
        void refetchPlaylist();
      }
    } finally {
      if (activeSubmissionRef.current === submissionId) {
        activeSubmissionRef.current = null;
        setPendingTrackId(null);
      }
    }
  };

  return (
    <div className="mx-auto max-w-4xl space-y-6">
      <Link
        to={authUser ? "/library" : "/"}
        className="inline-flex w-fit items-center gap-1.5 rounded text-xs font-medium text-zinc-400 transition-colors hover:text-zinc-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400"
      >
        <ArrowLeft className="h-3.5 w-3.5" aria-hidden="true" />
        {authUser ? "Back to Library" : "Back to Home"}
      </Link>

      <header className="flex flex-col gap-4 border-b border-zinc-800/80 pb-6">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="flex items-start gap-4">
            <div className="flex h-20 w-20 shrink-0 items-center justify-center rounded-xl border border-zinc-800 bg-zinc-900 text-emerald-400">
              <ListMusic className="h-9 w-9" aria-hidden="true" />
            </div>
            <div className="space-y-1.5">
              <span className="inline-flex items-center gap-1 rounded-full bg-zinc-800 px-2.5 py-0.5 text-[11px] font-medium text-zinc-300">
                {playlist.visibility === "public" ? (
                  <Globe className="h-3 w-3 text-emerald-400" aria-hidden="true" />
                ) : (
                  <Lock className="h-3 w-3 text-zinc-400" aria-hidden="true" />
                )}
                <span className="capitalize">{playlist.visibility}</span>
              </span>
              <h1 className="text-3xl font-bold tracking-tight text-zinc-50">{playlist.name}</h1>
              {playlist.description ? (
                <p className="max-w-2xl text-sm text-zinc-300">{playlist.description}</p>
              ) : null}
              <p className="text-xs text-zinc-400">
                By {playlist.owner_display_name} • {formatTrackCount(playlist.track_count)}
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {tracks.length > 0 ? (
              <Button
                type="button"
                onClick={() => playTrack(tracks[0], tracks, "playlist")}
                aria-label={`Play playlist ${playlist.name}`}
                className="gap-2"
              >
                <Play className="h-4 w-4" aria-hidden="true" />
                Play
              </Button>
            ) : null}

            {isOwner ? (
              <>
                <Button
                  type="button"
                  variant="secondary"
                  aria-expanded={isEditing}
                  disabled={isAnyPending}
                  onClick={() => (isEditing ? closeEditForm() : openEditForm())}
                  className="gap-1.5"
                >
                  <Pencil className="h-4 w-4" aria-hidden="true" />
                  Edit details
                </Button>
                <button
                  ref={deleteTriggerRef}
                  type="button"
                  aria-expanded={isConfirmingDelete}
                  disabled={isAnyPending}
                  onClick={() => {
                    setDeleteError(null);
                    setIsEditing(false);
                    setIsConfirmingDelete(true);
                  }}
                  className="inline-flex items-center justify-center gap-1.5 rounded-lg px-4 py-2 text-sm font-medium text-rose-300 transition-colors hover:bg-rose-950/50 hover:text-rose-200 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400 disabled:pointer-events-none disabled:opacity-50"
                >
                  <Trash2 className="h-4 w-4" aria-hidden="true" />
                  Delete playlist
                </button>
              </>
            ) : null}
          </div>
        </div>

        {isOwner && isConfirmingDelete ? (
          <div
            role="alertdialog"
            aria-modal="false"
            aria-labelledby="delete-playlist-title"
            aria-describedby="delete-playlist-desc"
            onKeyDown={(event) => {
              if (event.key === "Escape" && !deleteMutation.isPending) {
                event.preventDefault();
                closeDeleteConfirm(true);
              }
            }}
            className="space-y-3 rounded-xl border border-rose-500/40 bg-rose-950/20 p-4"
          >
            <div className="space-y-1">
              <h2 id="delete-playlist-title" className="text-sm font-semibold text-rose-100">
                Delete &ldquo;{playlist.name}&rdquo;?
              </h2>
              <p id="delete-playlist-desc" className="text-xs text-rose-200/80">
                This permanently removes the playlist and its track order. This cannot be undone.
              </p>
            </div>
            {deleteError ? (
              <p role="alert" className="text-xs text-rose-300">
                {deleteError}
              </p>
            ) : null}
            <div className="flex flex-wrap items-center gap-2">
              <button
                ref={cancelDeleteRef}
                type="button"
                disabled={deleteMutation.isPending}
                onClick={() => closeDeleteConfirm(true)}
                className="inline-flex items-center justify-center rounded-lg bg-zinc-800 px-3 py-1.5 text-xs font-medium text-zinc-100 transition-colors hover:bg-zinc-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400 disabled:pointer-events-none disabled:opacity-50"
              >
                Cancel
              </button>
              <Button
                type="button"
                disabled={deleteMutation.isPending}
                onClick={() => void handleConfirmDelete()}
                className="bg-rose-600 px-3 py-1.5 text-xs text-white hover:bg-rose-500 focus-visible:ring-rose-400"
              >
                {deleteMutation.isPending ? "Deleting..." : "Confirm delete"}
              </Button>
            </div>
          </div>
        ) : null}

        {isOwner && isEditing ? (
          <form
            noValidate
            aria-label="Edit playlist details"
            onSubmit={(e) => void handleSaveEdit(e)}
            className="space-y-4 rounded-xl border border-zinc-800 bg-zinc-900/50 p-5"
          >
            <h2 className="text-base font-semibold text-zinc-100">Edit playlist details</h2>

            {editError ? (
              <div
                role="alert"
                className="rounded-lg border border-red-900/60 bg-red-950/40 px-4 py-3 text-sm text-red-200"
              >
                {editError}
              </div>
            ) : null}

            <div className="grid gap-4 sm:grid-cols-2">
              <div className="space-y-1.5">
                <label
                  htmlFor="edit-playlist-name"
                  className="block text-sm font-medium text-zinc-200"
                >
                  Playlist name
                </label>
                <input
                  ref={editNameInputRef}
                  id="edit-playlist-name"
                  name="name"
                  type="text"
                  required
                  maxLength={MAX_PLAYLIST_NAME_LENGTH}
                  disabled={updateMutation.isPending}
                  value={editName}
                  onChange={(event) => {
                    setEditName(event.target.value);
                    if (editError) setEditError(null);
                  }}
                  className="w-full rounded-lg border border-zinc-700 bg-zinc-950 px-3 py-2 text-sm text-zinc-100 placeholder:text-zinc-500 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400 disabled:opacity-50"
                />
              </div>

              <div className="space-y-1.5">
                <label
                  htmlFor="edit-playlist-visibility"
                  className="block text-sm font-medium text-zinc-200"
                >
                  Visibility
                </label>
                <select
                  id="edit-playlist-visibility"
                  name="visibility"
                  disabled={updateMutation.isPending}
                  value={editVisibility}
                  onChange={(event) => setEditVisibility(event.target.value as PlaylistVisibility)}
                  className="w-full rounded-lg border border-zinc-700 bg-zinc-950 px-3 py-2 text-sm text-zinc-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400 disabled:opacity-50"
                >
                  <option value="private">Private</option>
                  <option value="public">Public (shareable link)</option>
                </select>
              </div>
            </div>

            <div className="space-y-1.5">
              <label
                htmlFor="edit-playlist-description"
                className="block text-sm font-medium text-zinc-200"
              >
                Description <span className="text-zinc-500">(optional)</span>
              </label>
              <textarea
                id="edit-playlist-description"
                name="description"
                rows={2}
                maxLength={MAX_PLAYLIST_DESCRIPTION_LENGTH}
                disabled={updateMutation.isPending}
                value={editDescription}
                onChange={(event) => {
                  setEditDescription(event.target.value);
                  if (editError) setEditError(null);
                }}
                placeholder="Add a description or leave blank to clear"
                className="w-full rounded-lg border border-zinc-700 bg-zinc-950 px-3 py-2 text-sm text-zinc-100 placeholder:text-zinc-500 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400 disabled:opacity-50"
              />
            </div>

            <div className="flex flex-wrap justify-end gap-2">
              <Button
                type="button"
                variant="secondary"
                disabled={updateMutation.isPending}
                onClick={closeEditForm}
              >
                Cancel
              </Button>
              <Button
                type="submit"
                disabled={updateMutation.isPending || !hasMetadataChanges}
              >
                {updateMutation.isPending ? "Saving..." : "Save changes"}
              </Button>
            </div>
          </form>
        ) : null}
      </header>

      {actionError ? (
        <div
          role="alert"
          className="rounded-lg border border-red-900/60 bg-red-950/40 px-4 py-3 text-sm text-red-200"
        >
          {actionError}
        </div>
      ) : null}

      {actionStatus ? (
        <div
          role="status"
          className="rounded-lg border border-emerald-800/60 bg-emerald-950/40 px-4 py-3 text-sm text-emerald-200"
        >
          {actionStatus}
        </div>
      ) : null}

      <section ref={tracksSectionRef} aria-label="Playlist tracks" className="space-y-3">
        <h2
          ref={tracksHeadingRef}
          tabIndex={-1}
          className="text-lg font-semibold text-zinc-100 focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400 rounded"
        >
          Tracks
        </h2>

        {playlist.tracks.length === 0 ? (
          <EmptyState
            title="This playlist is empty"
            description={
              isOwner
                ? "Use the Add to playlist button on any track across TuneFlow to populate this playlist."
                : "No published tracks have been added to this playlist yet."
            }
          />
        ) : (
          <div className="divide-y divide-zinc-800/60 rounded-xl border border-zinc-800/80 bg-zinc-900/30 p-2">
            {playlist.tracks.map((item, index) => {
              const isRowPending = isAnyPending && pendingTrackId === item.track.id;
              return (
                <TrackRow
                  key={item.track.id}
                  track={item.track}
                  queue={tracks}
                  playSource="playlist"
                  actions={
                    isOwner ? (
                      <div className="flex items-center gap-0.5">
                        <button
                          type="button"
                          data-track-action={`${item.track.id}:up`}
                          onClick={(event) => {
                            event.stopPropagation();
                            void handleMoveTrack(index, "up");
                          }}
                          disabled={index === 0 || isAnyPending}
                          aria-label={`Move ${item.track.title} up`}
                          className="flex h-7 w-7 items-center justify-center rounded-full text-zinc-400 transition-colors hover:bg-zinc-800 hover:text-zinc-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400 disabled:pointer-events-none disabled:opacity-40"
                        >
                          <ArrowUp className="h-3.5 w-3.5" aria-hidden="true" />
                        </button>
                        <button
                          type="button"
                          data-track-action={`${item.track.id}:down`}
                          onClick={(event) => {
                            event.stopPropagation();
                            void handleMoveTrack(index, "down");
                          }}
                          disabled={index === playlist.tracks.length - 1 || isAnyPending}
                          aria-label={`Move ${item.track.title} down`}
                          className="flex h-7 w-7 items-center justify-center rounded-full text-zinc-400 transition-colors hover:bg-zinc-800 hover:text-zinc-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400 disabled:pointer-events-none disabled:opacity-40"
                        >
                          <ArrowDown className="h-3.5 w-3.5" aria-hidden="true" />
                        </button>
                        <button
                          type="button"
                          data-track-action={`${item.track.id}:remove`}
                          onClick={(event) => {
                            event.stopPropagation();
                            void handleRemoveTrack(item.track.id, item.track.title);
                          }}
                          disabled={isAnyPending}
                          aria-label={`Remove ${item.track.title} from playlist`}
                          className="flex h-7 w-7 items-center justify-center rounded-full text-zinc-400 transition-colors hover:bg-rose-950/60 hover:text-rose-300 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-rose-400 disabled:pointer-events-none disabled:opacity-40"
                        >
                          <Trash2
                            className={isRowPending ? "h-3.5 w-3.5 animate-pulse" : "h-3.5 w-3.5"}
                            aria-hidden="true"
                          />
                        </button>
                      </div>
                    ) : undefined
                  }
                />
              );
            })}
          </div>
        )}
      </section>
    </div>
  );
}
