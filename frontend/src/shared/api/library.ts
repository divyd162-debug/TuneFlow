import { useCallback } from "react";
import {
  type MutateOptions,
  type QueryClient,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import type { TrackSummary } from "@/shared/api/catalog";
import {
  type ApiClientError,
  apiDelete,
  apiGet,
  apiPatch,
  apiPost,
  apiPut,
  getSessionEpoch,
} from "@/shared/api/client";
import {
  type PlayEventCreatePayload,
  type PlayEventRecordResponse,
  recordPlayEvent,
} from "@/shared/api/playback";
import type { PaginatedResponse } from "@/shared/api/search";

export type LikedTrackItem = {
  track: TrackSummary;
  liked_at: string;
};

export type LikedTrackIdsResponse = {
  track_ids: string[];
};

export type PlaylistVisibility = "private" | "public";

export type PlaylistSummary = {
  id: string;
  owner_id: string;
  owner_display_name: string;
  name: string;
  description: string | null;
  visibility: PlaylistVisibility;
  is_owner: boolean;
  track_count: number;
  created_at: string;
  updated_at: string;
};

export type PlaylistTrackItem = {
  track: TrackSummary;
  position: number;
  added_at: string;
};

export type PlaylistDetail = PlaylistSummary & {
  tracks: PlaylistTrackItem[];
};

export type PlaylistCreatePayload = {
  name: string;
  description?: string | null;
  visibility?: PlaylistVisibility;
};

export type PlaylistUpdatePayload = {
  name?: string;
  description?: string | null;
  visibility?: PlaylistVisibility;
};

export type PlaylistTrackAddPayload = {
  track_id: string;
};

export type PlaylistReorderPayload = {
  track_ids: string[];
};

export type RecentlyPlayedItem = {
  track: TrackSummary;
  played_at: string;
  played_ms: number;
  source: string | null;
};

type MutationEpochContext = {
  epoch: number;
};

type SessionScopedInvocation<TVariables> = {
  readonly epoch: number;
  readonly variables: TVariables;
};

type SessionScopedMutationOptions<TData, TVariables> = {
  mutationFn: (variables: TVariables) => Promise<TData>;
  onSuccess: (data: TData, variables: TVariables) => Promise<void> | void;
};

function createSessionChangedAbortError(message: string): DOMException {
  return new DOMException(message, "AbortError");
}

function wrapSessionScopedCallOptions<TData, TVariables>(
  callOptions:
    | MutateOptions<TData, ApiClientError, TVariables, MutationEpochContext>
    | undefined
):
  | MutateOptions<
      TData,
      ApiClientError,
      SessionScopedInvocation<TVariables>,
      MutationEpochContext
    >
  | undefined {
  if (!callOptions) {
    return undefined;
  }
  const { onSuccess, onError, onSettled } = callOptions;
  return {
    onSuccess: onSuccess
      ? (data, invocation, onMutateResult, context) =>
          onSuccess(data, invocation.variables, onMutateResult, context)
      : undefined,
    onError: onError
      ? (error, invocation, onMutateResult, context) =>
          onError(error, invocation.variables, onMutateResult, context)
      : undefined,
    onSettled: onSettled
      ? (data, error, invocation, onMutateResult, context) =>
          onSettled(data, error, invocation.variables, onMutateResult, context)
      : undefined,
  };
}

function useSessionScopedMutation<TData, TVariables>(
  options: SessionScopedMutationOptions<TData, TVariables>
) {
  const mutation = useMutation<
    TData,
    ApiClientError,
    SessionScopedInvocation<TVariables>,
    MutationEpochContext
  >({
    onMutate: (invocation) => ({ epoch: invocation.epoch }),
    mutationFn: (invocation) => {
      if (invocation.epoch !== getSessionEpoch()) {
        return Promise.reject(
          createSessionChangedAbortError("Session changed before mutation was dispatched")
        );
      }
      return options.mutationFn(invocation.variables);
    },
    onSuccess: async (data, invocation, context) => {
      if (invocation.epoch !== getSessionEpoch() || context.epoch !== getSessionEpoch()) {
        return;
      }
      await options.onSuccess(data, invocation.variables);
    },
  });

  const baseMutate = mutation.mutate;
  const baseMutateAsync = mutation.mutateAsync;

  const mutate = useCallback(
    (
      variables: TVariables,
      callOptions?: MutateOptions<TData, ApiClientError, TVariables, MutationEpochContext>
    ): void => {
      const invocation: SessionScopedInvocation<TVariables> = {
        epoch: getSessionEpoch(),
        variables,
      };
      baseMutate(invocation, wrapSessionScopedCallOptions(callOptions));
    },
    [baseMutate]
  );

  const mutateAsync = useCallback(
    (
      variables: TVariables,
      callOptions?: MutateOptions<TData, ApiClientError, TVariables, MutationEpochContext>
    ): Promise<TData> => {
      const invocation: SessionScopedInvocation<TVariables> = {
        epoch: getSessionEpoch(),
        variables,
      };
      return baseMutateAsync(invocation, wrapSessionScopedCallOptions(callOptions));
    },
    [baseMutateAsync]
  );

  if (mutation.isIdle) {
    return {
      ...mutation,
      variables: undefined,
      mutate,
      mutateAsync,
    };
  }

  return {
    ...mutation,
    variables: mutation.variables.variables,
    mutate,
    mutateAsync,
  };
}

export const libraryQueryKeys = {
  all: ["library"] as const,
  likedIds: ["library", "likedIds"] as const,
  likedTracksRoot: ["library", "likedTracks"] as const,
  likedTracks: (page: number, pageSize: number) =>
    ["library", "likedTracks", { page, pageSize }] as const,
  myPlaylistsRoot: ["library", "playlists", "mine"] as const,
  myPlaylists: (page: number, pageSize: number) =>
    ["library", "playlists", "mine", { page, pageSize }] as const,
  playlistDetailsRoot: ["library", "playlists", "detail"] as const,
  playlistDetail: (playlistId: string) =>
    ["library", "playlists", "detail", playlistId] as const,
  recentlyPlayedRoot: ["library", "recentlyPlayed"] as const,
  recentlyPlayed: (page: number, pageSize: number) =>
    ["library", "recentlyPlayed", { page, pageSize }] as const,
} as const;

function buildPaginationQuery(page: number, pageSize: number): string {
  const params = new URLSearchParams({
    page: String(page),
    page_size: String(pageSize),
  });
  return params.toString();
}

async function runWithSessionGuard<T>(
  request: (signal?: AbortSignal) => Promise<T>,
  signal?: AbortSignal
): Promise<T> {
  const epoch = getSessionEpoch();
  const data = await request(signal);
  if (epoch !== getSessionEpoch()) {
    throw createSessionChangedAbortError("Session changed while request was in flight");
  }
  return data;
}

export function purgeLibraryCache(queryClient: QueryClient): void {
  void queryClient.cancelQueries({ queryKey: libraryQueryKeys.all });
  queryClient.removeQueries({ queryKey: libraryQueryKeys.likedIds });
  queryClient.removeQueries({ queryKey: libraryQueryKeys.likedTracksRoot });
  queryClient.removeQueries({ queryKey: libraryQueryKeys.myPlaylistsRoot });
  queryClient.removeQueries({ queryKey: libraryQueryKeys.recentlyPlayedRoot });
  queryClient.removeQueries({
    queryKey: libraryQueryKeys.playlistDetailsRoot,
    predicate: (query) => {
      const data = query.state.data as { visibility?: string } | undefined;
      return data?.visibility !== "public";
    },
  });
  void queryClient.resetQueries({ queryKey: libraryQueryKeys.playlistDetailsRoot });
}

export async function fetchLikedTrackIds(signal?: AbortSignal): Promise<LikedTrackIdsResponse> {
  return runWithSessionGuard(
    (reqSignal) => apiGet<LikedTrackIdsResponse>("/me/liked-tracks/ids", { signal: reqSignal }),
    signal
  );
}

export async function fetchLikedTracks(
  page = 1,
  pageSize = 20,
  signal?: AbortSignal
): Promise<PaginatedResponse<LikedTrackItem>> {
  return runWithSessionGuard(
    (reqSignal) =>
      apiGet<PaginatedResponse<LikedTrackItem>>(
        `/me/liked-tracks?${buildPaginationQuery(page, pageSize)}`,
        { signal: reqSignal }
      ),
    signal
  );
}

export async function likeTrack(trackId: string, signal?: AbortSignal): Promise<void> {
  return apiPut<void>(`/me/liked-tracks/${trackId}`, undefined, { signal });
}

export async function unlikeTrack(trackId: string, signal?: AbortSignal): Promise<void> {
  return apiDelete<void>(`/me/liked-tracks/${trackId}`, undefined, { signal });
}

export async function fetchMyPlaylists(
  page = 1,
  pageSize = 20,
  signal?: AbortSignal
): Promise<PaginatedResponse<PlaylistSummary>> {
  return runWithSessionGuard(
    (reqSignal) =>
      apiGet<PaginatedResponse<PlaylistSummary>>(
        `/me/playlists?${buildPaginationQuery(page, pageSize)}`,
        { signal: reqSignal }
      ),
    signal
  );
}

export async function fetchPlaylistDetail(
  playlistId: string,
  signal?: AbortSignal
): Promise<PlaylistDetail> {
  return runWithSessionGuard(
    (reqSignal) => apiGet<PlaylistDetail>(`/playlists/${playlistId}`, { signal: reqSignal }),
    signal
  );
}

export async function createPlaylist(
  payload: PlaylistCreatePayload,
  signal?: AbortSignal
): Promise<PlaylistDetail> {
  return apiPost<PlaylistDetail>("/playlists", payload, { signal });
}

export async function updatePlaylist(
  playlistId: string,
  payload: PlaylistUpdatePayload,
  signal?: AbortSignal
): Promise<PlaylistDetail> {
  return apiPatch<PlaylistDetail>(`/playlists/${playlistId}`, payload, { signal });
}

export async function deletePlaylist(playlistId: string, signal?: AbortSignal): Promise<void> {
  return apiDelete<void>(`/playlists/${playlistId}`, undefined, { signal });
}

export async function addTrackToPlaylist(
  playlistId: string,
  payload: PlaylistTrackAddPayload,
  signal?: AbortSignal
): Promise<PlaylistTrackItem> {
  return apiPost<PlaylistTrackItem>(`/playlists/${playlistId}/tracks`, payload, { signal });
}

export async function removeTrackFromPlaylist(
  playlistId: string,
  trackId: string,
  signal?: AbortSignal
): Promise<void> {
  return apiDelete<void>(`/playlists/${playlistId}/tracks/${trackId}`, undefined, { signal });
}

export async function reorderPlaylistTracks(
  playlistId: string,
  payload: PlaylistReorderPayload,
  signal?: AbortSignal
): Promise<PlaylistDetail> {
  return apiPut<PlaylistDetail>(`/playlists/${playlistId}/tracks/order`, payload, { signal });
}

export async function fetchRecentlyPlayed(
  page = 1,
  pageSize = 20,
  signal?: AbortSignal
): Promise<PaginatedResponse<RecentlyPlayedItem>> {
  return runWithSessionGuard(
    (reqSignal) =>
      apiGet<PaginatedResponse<RecentlyPlayedItem>>(
        `/me/recently-played?${buildPaginationQuery(page, pageSize)}`,
        { signal: reqSignal }
      ),
    signal
  );
}

export function useLikedTrackIdsQuery(enabled = true) {
  return useQuery<LikedTrackIdsResponse, ApiClientError>({
    queryKey: libraryQueryKeys.likedIds,
    queryFn: ({ signal }) => fetchLikedTrackIds(signal),
    enabled,
    retry: false,
  });
}

export function useLikedTracksQuery(page = 1, pageSize = 20, enabled = true) {
  return useQuery<PaginatedResponse<LikedTrackItem>, ApiClientError>({
    queryKey: libraryQueryKeys.likedTracks(page, pageSize),
    queryFn: ({ signal }) => fetchLikedTracks(page, pageSize, signal),
    enabled,
    retry: false,
  });
}

export function useMyPlaylistsQuery(page = 1, pageSize = 20, enabled = true) {
  return useQuery<PaginatedResponse<PlaylistSummary>, ApiClientError>({
    queryKey: libraryQueryKeys.myPlaylists(page, pageSize),
    queryFn: ({ signal }) => fetchMyPlaylists(page, pageSize, signal),
    enabled,
    retry: false,
  });
}

export function usePlaylistDetailQuery(playlistId: string | undefined, enabled = true) {
  return useQuery<PlaylistDetail, ApiClientError>({
    queryKey: libraryQueryKeys.playlistDetail(playlistId ?? ""),
    queryFn: ({ signal }) => fetchPlaylistDetail(playlistId!, signal),
    enabled: Boolean(playlistId) && enabled,
    retry: false,
  });
}

export function useRecentlyPlayedQuery(page = 1, pageSize = 20, enabled = true) {
  return useQuery<PaginatedResponse<RecentlyPlayedItem>, ApiClientError>({
    queryKey: libraryQueryKeys.recentlyPlayed(page, pageSize),
    queryFn: ({ signal }) => fetchRecentlyPlayed(page, pageSize, signal),
    enabled,
    retry: false,
  });
}

export function useLikeTrackMutation() {
  const queryClient = useQueryClient();

  return useSessionScopedMutation<void, string>({
    mutationFn: (trackId) => likeTrack(trackId),
    onSuccess: async () => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: libraryQueryKeys.likedIds }),
        queryClient.invalidateQueries({ queryKey: libraryQueryKeys.likedTracksRoot }),
      ]);
    },
  });
}

export function useUnlikeTrackMutation() {
  const queryClient = useQueryClient();

  return useSessionScopedMutation<void, string>({
    mutationFn: (trackId) => unlikeTrack(trackId),
    onSuccess: async () => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: libraryQueryKeys.likedIds }),
        queryClient.invalidateQueries({ queryKey: libraryQueryKeys.likedTracksRoot }),
      ]);
    },
  });
}

export function useCreatePlaylistMutation() {
  const queryClient = useQueryClient();

  return useSessionScopedMutation<PlaylistDetail, PlaylistCreatePayload>({
    mutationFn: (payload) => createPlaylist(payload),
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: libraryQueryKeys.myPlaylistsRoot });
    },
  });
}

export function useUpdatePlaylistMutation() {
  const queryClient = useQueryClient();

  return useSessionScopedMutation<
    PlaylistDetail,
    { playlistId: string; payload: PlaylistUpdatePayload }
  >({
    mutationFn: ({ playlistId, payload }) => updatePlaylist(playlistId, payload),
    onSuccess: async (updated, { playlistId }) => {
      queryClient.setQueryData<PlaylistDetail>(
        libraryQueryKeys.playlistDetail(playlistId),
        updated
      );
      await queryClient.invalidateQueries({ queryKey: libraryQueryKeys.myPlaylistsRoot });
    },
  });
}

export function useDeletePlaylistMutation() {
  const queryClient = useQueryClient();

  return useSessionScopedMutation<void, string>({
    mutationFn: (playlistId) => deletePlaylist(playlistId),
    onSuccess: async (_data, playlistId) => {
      queryClient.removeQueries({ queryKey: libraryQueryKeys.playlistDetail(playlistId) });
      await queryClient.invalidateQueries({ queryKey: libraryQueryKeys.myPlaylistsRoot });
    },
  });
}

export function useAddPlaylistTrackMutation() {
  const queryClient = useQueryClient();

  return useSessionScopedMutation<
    PlaylistTrackItem,
    { playlistId: string; trackId: string }
  >({
    mutationFn: ({ playlistId, trackId }) =>
      addTrackToPlaylist(playlistId, { track_id: trackId }),
    onSuccess: async (_item, { playlistId }) => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: libraryQueryKeys.playlistDetail(playlistId) }),
        queryClient.invalidateQueries({ queryKey: libraryQueryKeys.myPlaylistsRoot }),
      ]);
    },
  });
}

export function useRemovePlaylistTrackMutation() {
  const queryClient = useQueryClient();

  return useSessionScopedMutation<
    void,
    { playlistId: string; trackId: string }
  >({
    mutationFn: ({ playlistId, trackId }) => removeTrackFromPlaylist(playlistId, trackId),
    onSuccess: async (_data, { playlistId }) => {
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: libraryQueryKeys.playlistDetail(playlistId) }),
        queryClient.invalidateQueries({ queryKey: libraryQueryKeys.myPlaylistsRoot }),
      ]);
    },
  });
}

export function useReorderPlaylistTracksMutation() {
  const queryClient = useQueryClient();

  return useSessionScopedMutation<
    PlaylistDetail,
    { playlistId: string; trackIds: string[] }
  >({
    mutationFn: ({ playlistId, trackIds }) =>
      reorderPlaylistTracks(playlistId, { track_ids: trackIds }),
    onSuccess: async (updated, { playlistId }) => {
      queryClient.setQueryData<PlaylistDetail>(
        libraryQueryKeys.playlistDetail(playlistId),
        updated
      );
      await queryClient.invalidateQueries({ queryKey: libraryQueryKeys.myPlaylistsRoot });
    },
  });
}

export function useRecordPlayEventMutation() {
  const queryClient = useQueryClient();

  return useSessionScopedMutation<
    PlayEventRecordResponse,
    { payload: PlayEventCreatePayload; signal?: AbortSignal }
  >({
    mutationFn: ({ payload, signal }) => recordPlayEvent(payload, signal),
    onSuccess: async (response) => {
      if (response.recorded) {
        await queryClient.invalidateQueries({ queryKey: libraryQueryKeys.recentlyPlayedRoot });
      }
    },
  });
}
