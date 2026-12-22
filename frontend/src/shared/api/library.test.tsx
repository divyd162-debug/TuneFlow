import { MutationCache, QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { TrackSummary } from "@/shared/api/catalog";
import { clearCsrfToken, setUnauthenticatedHandler } from "@/shared/api/client";
import {
  type PlaylistDetail,
  addTrackToPlaylist,
  createPlaylist,
  deletePlaylist,
  fetchLikedTrackIds,
  fetchLikedTracks,
  fetchMyPlaylists,
  fetchPlaylistDetail,
  fetchRecentlyPlayed,
  libraryQueryKeys,
  likeTrack,
  removeTrackFromPlaylist,
  reorderPlaylistTracks,
  unlikeTrack,
  updatePlaylist,
  useAddPlaylistTrackMutation,
  useCreatePlaylistMutation,
  useDeletePlaylistMutation,
  useLikedTrackIdsQuery,
  useLikedTracksQuery,
  useLikeTrackMutation,
  useMyPlaylistsQuery,
  usePlaylistDetailQuery,
  useRecentlyPlayedQuery,
  useRecordPlayEventMutation,
  useRemovePlaylistTrackMutation,
  useReorderPlaylistTracksMutation,
  useUnlikeTrackMutation,
  useUpdatePlaylistMutation,
} from "@/shared/api/library";
import { computePlayThresholdMs, recordPlayEvent } from "@/shared/api/playback";

const sampleTrack: TrackSummary = {
  id: "11111111-1111-1111-1111-111111111111",
  title: "Glass Skyline",
  duration_ms: 214_000,
  track_number: 1,
  disc_number: 1,
  is_explicit: false,
  artwork_url: null,
  album: { id: "album-1", title: "Neon Horizons", cover_url: null },
  artists: [{ id: "artist-1", name: "Mira Solis", credit_role: "primary", artist_order: 0 }],
  genres: [],
};

const samplePlaylistDetail: PlaylistDetail = {
  id: "pl-1",
  owner_id: "user-a",
  owner_display_name: "User A",
  name: "Night Drive",
  description: "Synths",
  visibility: "private",
  is_owner: true,
  track_count: 1,
  created_at: "2026-12-20T00:00:00Z",
  updated_at: "2026-12-20T01:00:00Z",
  tracks: [{ track: sampleTrack, position: 0, added_at: "2026-12-20T01:00:00Z" }],
};

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function createWrapper(queryClient: QueryClient) {
  return function Wrapper({ children }: { children: ReactNode }) {
    return <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>;
  };
}

describe("Library API, playback helpers, session guard, and cache invalidations", () => {
  beforeEach(() => {
    clearCsrfToken();
    setUnauthenticatedHandler(null);
  });

  afterEach(() => {
    vi.restoreAllMocks();
    clearCsrfToken();
    setUnauthenticatedHandler(null);
  });

  it("defines exact documented libraryQueryKeys structures", () => {
    expect(libraryQueryKeys.all).toEqual(["library"]);
    expect(libraryQueryKeys.likedIds).toEqual(["library", "likedIds"]);
    expect(libraryQueryKeys.likedTracksRoot).toEqual(["library", "likedTracks"]);
    expect(libraryQueryKeys.likedTracks(2, 50)).toEqual([
      "library",
      "likedTracks",
      { page: 2, pageSize: 50 },
    ]);
    expect(libraryQueryKeys.myPlaylistsRoot).toEqual(["library", "playlists", "mine"]);
    expect(libraryQueryKeys.myPlaylists(1, 20)).toEqual([
      "library",
      "playlists",
      "mine",
      { page: 1, pageSize: 20 },
    ]);
    expect(libraryQueryKeys.playlistDetailsRoot).toEqual(["library", "playlists", "detail"]);
    expect(libraryQueryKeys.playlistDetail("pl-9")).toEqual([
      "library",
      "playlists",
      "detail",
      "pl-9",
    ]);
    expect(libraryQueryKeys.recentlyPlayedRoot).toEqual(["library", "recentlyPlayed"]);
    expect(libraryQueryKeys.recentlyPlayed(3, 10)).toEqual([
      "library",
      "recentlyPlayed",
      { page: 3, pageSize: 10 },
    ]);
  });

  it("computes meaningful-play thresholds at all documented boundaries and rejects invalid values", () => {
    const cases: Array<[number, number]> = [
      [800, 800],
      [999, 999],
      [1_000, 1_000],
      [1_500, 1_000],
      [40_000, 20_000],
      [59_999, 29_999],
      [60_000, 30_000],
      [240_000, 30_000],
    ];
    for (const [durationMs, expected] of cases) {
      expect(computePlayThresholdMs(durationMs)).toBe(expected);
    }

    for (const invalid of [0, -1, -5000, Number.NaN, Number.POSITIVE_INFINITY, Number.NEGATIVE_INFINITY]) {
      expect(() => computePlayThresholdMs(invalid)).toThrow(RangeError);
    }
  });

  it("forwards AbortSignal and CSRF token in recordPlayEvent", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, _init?: RequestInit) => {
      void _init;
      if (String(input).endsWith("/auth/csrf")) {
        return jsonResponse({ csrf_token: "v1.s.evtok" });
      }
      return jsonResponse(
        {
          recorded: true,
          reason: "recorded",
          event: {
            id: "ev-1",
            track_id: sampleTrack.id,
            idempotency_key: "idem_key_0001",
            started_at: "2026-12-22T10:00:00Z",
            played_ms: 30_000,
            source: "playlist",
            created_at: "2026-12-22T10:00:30Z",
          },
        },
        201
      );
    });
    vi.stubGlobal("fetch", fetchMock);

    const controller = new AbortController();
    const payload = {
      track_id: sampleTrack.id,
      idempotency_key: "idem_key_0001",
      played_ms: 30_000,
      started_at: "2026-12-22T10:00:00Z",
      source: "playlist" as const,
    };

    const res = await recordPlayEvent(payload, controller.signal);
    expect(res.recorded).toBe(true);
    expect(res.reason).toBe("recorded");

    const eventCall = fetchMock.mock.calls.find(([u]) => String(u).endsWith("/playback/events"));
    expect(eventCall).toBeDefined();
    const init = eventCall?.[1] as RequestInit;
    expect(init.method).toBe("POST");
    expect(init.signal).toBe(controller.signal);
    expect(init.credentials).toBe("include");
    expect((init.headers as Record<string, string>)["X-CSRF-Token"]).toBe("v1.s.evtok");
    expect(init.body).toBe(JSON.stringify(payload));
  });

  it("calls library, playlist, and history endpoints with exact paths, methods, pagination, and bodyless 204 semantics", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/auth/csrf")) {
        return jsonResponse({ csrf_token: "v1.s.lib" });
      }
      if (url.includes("/me/liked-tracks/ids")) {
        return jsonResponse({ track_ids: [sampleTrack.id] });
      }
      if (url.includes("/me/liked-tracks?")) {
        return jsonResponse({ items: [], page: 2, page_size: 10, total: 0 });
      }
      if (url.includes("/me/liked-tracks/") && (init?.method === "PUT" || init?.method === "DELETE")) {
        return new Response(null, { status: 204 });
      }
      if (url.includes("/me/playlists?")) {
        return jsonResponse({ items: [], page: 1, page_size: 50, total: 0 });
      }
      if (url.endsWith("/playlists") && init?.method === "POST") {
        return jsonResponse(samplePlaylistDetail, 201);
      }
      if (url.endsWith("/playlists/pl-1") && init?.method === "GET") {
        return jsonResponse(samplePlaylistDetail);
      }
      if (url.endsWith("/playlists/pl-1") && init?.method === "PATCH") {
        return jsonResponse({ ...samplePlaylistDetail, name: "Renamed" });
      }
      if (url.endsWith("/playlists/pl-1") && init?.method === "DELETE") {
        return new Response(null, { status: 204 });
      }
      if (url.endsWith("/playlists/pl-1/tracks") && init?.method === "POST") {
        return jsonResponse({ track: sampleTrack, position: 0, added_at: "2026-12-20T01:00:00Z" }, 201);
      }
      if (url.endsWith(`/playlists/pl-1/tracks/${sampleTrack.id}`) && init?.method === "DELETE") {
        return new Response(null, { status: 204 });
      }
      if (url.endsWith("/playlists/pl-1/tracks/order") && init?.method === "PUT") {
        return jsonResponse(samplePlaylistDetail);
      }
      if (url.includes("/me/recently-played?")) {
        return jsonResponse({ items: [], page: 1, page_size: 15, total: 0 });
      }
      return jsonResponse({});
    });
    vi.stubGlobal("fetch", fetchMock);

    const ctrl = new AbortController();
    expect(await fetchLikedTrackIds(ctrl.signal)).toEqual({ track_ids: [sampleTrack.id] });
    expect(await fetchLikedTracks(2, 10, ctrl.signal)).toEqual({ items: [], page: 2, page_size: 10, total: 0 });
    expect(await likeTrack(sampleTrack.id, ctrl.signal)).toBeUndefined();
    expect(await unlikeTrack(sampleTrack.id, ctrl.signal)).toBeUndefined();
    expect(await fetchMyPlaylists(1, 50, ctrl.signal)).toEqual({ items: [], page: 1, page_size: 50, total: 0 });
    expect(await fetchPlaylistDetail("pl-1", ctrl.signal)).toEqual(samplePlaylistDetail);
    expect(await createPlaylist({ name: "Night Drive" }, ctrl.signal)).toEqual(samplePlaylistDetail);
    expect(await updatePlaylist("pl-1", { name: "Renamed", description: null }, ctrl.signal)).toMatchObject({
      name: "Renamed",
    });
    expect(await addTrackToPlaylist("pl-1", { track_id: sampleTrack.id }, ctrl.signal)).toMatchObject({
      position: 0,
    });
    expect(await reorderPlaylistTracks("pl-1", { track_ids: [sampleTrack.id] }, ctrl.signal)).toEqual(
      samplePlaylistDetail
    );
    expect(await removeTrackFromPlaylist("pl-1", sampleTrack.id, ctrl.signal)).toBeUndefined();
    expect(await deletePlaylist("pl-1", ctrl.signal)).toBeUndefined();
    expect(await fetchRecentlyPlayed(1, 15, ctrl.signal)).toEqual({
      items: [],
      page: 1,
      page_size: 15,
      total: 0,
    });

    const calls = fetchMock.mock.calls.filter(([u]) => !String(u).endsWith("/auth/csrf"));
    expect(calls).toHaveLength(13);

    const likeCall = calls.find(([u, i]) => String(u).includes(`/me/liked-tracks/${sampleTrack.id}`) && i?.method === "PUT");
    const unlikeCall = calls.find(([u, i]) => String(u).includes(`/me/liked-tracks/${sampleTrack.id}`) && i?.method === "DELETE");
    expect(likeCall?.[1]?.body).toBeUndefined();
    expect((likeCall?.[1]?.headers as Record<string, string>)["Content-Type"]).toBeUndefined();
    expect(unlikeCall?.[1]?.body).toBeUndefined();
    expect((unlikeCall?.[1]?.headers as Record<string, string>)["Content-Type"]).toBeUndefined();

    const likedPageCall = calls.find(([u]) => String(u).includes("/me/liked-tracks?"));
    expect(String(likedPageCall?.[0])).toContain("page=2&page_size=10");
    const playlistsPageCall = calls.find(([u]) => String(u).includes("/me/playlists?"));
    expect(String(playlistsPageCall?.[0])).toContain("page=1&page_size=50");
    const recentPageCall = calls.find(([u]) => String(u).includes("/me/recently-played?"));
    expect(String(recentPageCall?.[0])).toContain("page=1&page_size=15");
  });

  it("forwards TanStack Query AbortSignal, disables retries, and rejects late responses across session changes", async () => {
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: 2 } },
    });
    const wrapper = createWrapper(queryClient);

    // 1. Verify AbortSignal forwarding and retry: false across all 5 query hooks.
    const seenSignals: Array<{ url: string; signal: AbortSignal | null | undefined }> = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        seenSignals.push({ url: String(input), signal: init?.signal });
        return jsonResponse({ error: { code: "not_found", message: "Missing", request_id: "r1" } }, 404);
      })
    );

    const h1 = renderHook(() => useLikedTrackIdsQuery(true), { wrapper });
    const h2 = renderHook(() => useLikedTracksQuery(1, 20, true), { wrapper });
    const h3 = renderHook(() => useMyPlaylistsQuery(1, 20, true), { wrapper });
    const h4 = renderHook(() => usePlaylistDetailQuery("pl-404"), { wrapper });
    const h5 = renderHook(() => useRecentlyPlayedQuery(1, 20, true), { wrapper });

    await waitFor(() => {
      expect(h1.result.current.isError).toBe(true);
      expect(h2.result.current.isError).toBe(true);
      expect(h3.result.current.isError).toBe(true);
      expect(h4.result.current.isError).toBe(true);
      expect(h5.result.current.isError).toBe(true);
    });

    // Global retry: 2 must be overridden by retry: false -> 5 calls total, all with AbortSignal.
    expect(seenSignals).toHaveLength(5);
    for (const entry of seenSignals) {
      expect(entry.signal).toBeInstanceOf(AbortSignal);
    }

    // 2. Verify session-generation guard rejects a late response even if fetch ignores abort.
    let resolveLate!: (res: Response) => void;
    vi.stubGlobal(
      "fetch",
      vi.fn(
        () =>
          new Promise<Response>((resolve) => {
            resolveLate = resolve;
          })
      )
    );

    const fetchPromise = fetchLikedTrackIds();
    clearCsrfToken();
    resolveLate(jsonResponse({ track_ids: ["secret-user-a-track"] }));

    await expect(fetchPromise).rejects.toMatchObject({ name: "AbortError" });
  });

  it("applies exact invalidation and setQueryData rules for all library, playlist, and play-event mutations", async () => {
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });
    const invalidateSpy = vi.spyOn(queryClient, "invalidateQueries");
    const removeSpy = vi.spyOn(queryClient, "removeQueries");
    const wrapper = createWrapper(queryClient);

    let eventRecorded = true;
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (url.endsWith("/auth/csrf")) {
          return jsonResponse({ csrf_token: "v1.s.mut" });
        }
        if (url.endsWith("/playback/events")) {
          return jsonResponse(
            {
              recorded: eventRecorded,
              reason: eventRecorded ? "recorded" : "below_threshold",
              event: null,
            },
            eventRecorded ? 201 : 200
          );
        }
        if (url.endsWith("/playlists/pl-1") && init?.method === "PATCH") {
          return jsonResponse({ ...samplePlaylistDetail, name: "Updated Name" });
        }
        if (url.endsWith("/playlists/pl-1/tracks/order")) {
          return jsonResponse({ ...samplePlaylistDetail, name: "Reordered" });
        }
        if (url.endsWith("/playlists") && init?.method === "POST") {
          return jsonResponse(samplePlaylistDetail, 201);
        }
        if (url.endsWith("/playlists/pl-1/tracks") && init?.method === "POST") {
          return jsonResponse({ track: sampleTrack, position: 0, added_at: "2026-12-20T01:00:00Z" }, 201);
        }
        if (init?.method === "DELETE" || init?.method === "PUT") {
          return new Response(null, { status: 204 });
        }
        return jsonResponse({});
      })
    );

    const likeHook = renderHook(() => useLikeTrackMutation(), { wrapper });
    await act(async () => {
      await likeHook.result.current.mutateAsync(sampleTrack.id);
    });
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: libraryQueryKeys.likedIds });
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: libraryQueryKeys.likedTracksRoot });

    invalidateSpy.mockClear();
    const unlikeHook = renderHook(() => useUnlikeTrackMutation(), { wrapper });
    await act(async () => {
      await unlikeHook.result.current.mutateAsync(sampleTrack.id);
    });
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: libraryQueryKeys.likedIds });
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: libraryQueryKeys.likedTracksRoot });

    invalidateSpy.mockClear();
    const createHook = renderHook(() => useCreatePlaylistMutation(), { wrapper });
    await act(async () => {
      await createHook.result.current.mutateAsync({ name: "Night Drive" });
    });
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: libraryQueryKeys.myPlaylistsRoot });

    invalidateSpy.mockClear();
    const updateHook = renderHook(() => useUpdatePlaylistMutation(), { wrapper });
    await act(async () => {
      await updateHook.result.current.mutateAsync({ playlistId: "pl-1", payload: { name: "Updated Name" } });
    });
    expect(queryClient.getQueryData(libraryQueryKeys.playlistDetail("pl-1"))).toMatchObject({
      name: "Updated Name",
    });
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: libraryQueryKeys.myPlaylistsRoot });

    invalidateSpy.mockClear();
    const addHook = renderHook(() => useAddPlaylistTrackMutation(), { wrapper });
    await act(async () => {
      await addHook.result.current.mutateAsync({ playlistId: "pl-1", trackId: sampleTrack.id });
    });
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: libraryQueryKeys.playlistDetail("pl-1") });
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: libraryQueryKeys.myPlaylistsRoot });

    invalidateSpy.mockClear();
    const removeHook = renderHook(() => useRemovePlaylistTrackMutation(), { wrapper });
    await act(async () => {
      await removeHook.result.current.mutateAsync({ playlistId: "pl-1", trackId: sampleTrack.id });
    });
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: libraryQueryKeys.playlistDetail("pl-1") });
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: libraryQueryKeys.myPlaylistsRoot });

    invalidateSpy.mockClear();
    const reorderHook = renderHook(() => useReorderPlaylistTracksMutation(), { wrapper });
    await act(async () => {
      await reorderHook.result.current.mutateAsync({ playlistId: "pl-1", trackIds: [sampleTrack.id] });
    });
    expect(queryClient.getQueryData(libraryQueryKeys.playlistDetail("pl-1"))).toMatchObject({
      name: "Reordered",
    });
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: libraryQueryKeys.myPlaylistsRoot });

    invalidateSpy.mockClear();
    const deleteHook = renderHook(() => useDeletePlaylistMutation(), { wrapper });
    await act(async () => {
      await deleteHook.result.current.mutateAsync("pl-1");
    });
    expect(removeSpy).toHaveBeenCalledWith({ queryKey: libraryQueryKeys.playlistDetail("pl-1") });
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: libraryQueryKeys.myPlaylistsRoot });

    // Recently played invalidates ONLY when recorded: true.
    invalidateSpy.mockClear();
    const recordHook = renderHook(() => useRecordPlayEventMutation(), { wrapper });
    eventRecorded = false;
    await act(async () => {
      await recordHook.result.current.mutateAsync({
        payload: {
          track_id: sampleTrack.id,
          idempotency_key: "idem_below_0001",
          played_ms: 5_000,
          started_at: "2026-12-22T10:00:00Z",
          source: "home",
        },
      });
    });
    expect(invalidateSpy).not.toHaveBeenCalled();

    eventRecorded = true;
    await act(async () => {
      await recordHook.result.current.mutateAsync({
        payload: {
          track_id: sampleTrack.id,
          idempotency_key: "idem_rec_0001",
          played_ms: 35_000,
          started_at: "2026-12-22T10:00:00Z",
          source: "home",
        },
      });
    });
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: libraryQueryKeys.recentlyPlayedRoot });
  });

  it("ignores stale mutation completion after session transition so User A cannot overwrite User B cache", async () => {
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const wrapper = createWrapper(queryClient);

    let resolvePatch!: (res: Response) => void;
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL) => {
        if (String(input).endsWith("/auth/csrf")) {
          return Promise.resolve(jsonResponse({ csrf_token: "v1.s.userA" }));
        }
        return new Promise<Response>((resolve) => {
          resolvePatch = resolve;
        });
      })
    );

    const userBPlaylist = { ...samplePlaylistDetail, owner_id: "user-b", name: "User B Copy", is_owner: false };
    queryClient.setQueryData(libraryQueryKeys.playlistDetail("pl-1"), userBPlaylist);

    const updateHook = renderHook(() => useUpdatePlaylistMutation(), { wrapper });
    const patchPromise = updateHook.result.current.mutateAsync({
      playlistId: "pl-1",
      payload: { name: "User A Stale Write" },
    });
    await waitFor(() => expect(resolvePatch).toBeDefined());

    clearCsrfToken();
    resolvePatch(jsonResponse({ ...samplePlaylistDetail, name: "User A Stale Write" }));
    await act(async () => {
      await patchPromise;
    });

    expect(queryClient.getQueryData(libraryQueryKeys.playlistDetail("pl-1"))).toEqual(userBPlaylist);
  });

  it("aborts mutation before dispatch when session changes between invocation/onMutate and mutationFn", async () => {
    const onMutateEntered: Array<() => void> = [];
    const releaseOnMutate: Array<() => void> = [];
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
      mutationCache: new MutationCache({
        onMutate: () => {
          const entered = onMutateEntered.shift();
          entered?.();
          return new Promise<void>((resolve) => {
            releaseOnMutate.push(resolve);
          });
        },
      }),
    });
    const wrapper = createWrapper(queryClient);

    const userBPlaylist: PlaylistDetail = {
      ...samplePlaylistDetail,
      owner_id: "user-b",
      name: "User B Copy",
      is_owner: false,
    };
    queryClient.setQueryData(libraryQueryKeys.playlistDetail("pl-1"), userBPlaylist);

    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      if (String(input).endsWith("/auth/csrf")) {
        return jsonResponse({ csrf_token: "v1.s.userB" });
      }
      return jsonResponse({ ...samplePlaylistDetail, name: "Should Never Send" });
    });
    vi.stubGlobal("fetch", fetchMock);

    // 1. Paused deterministically inside MutationCache.onMutate before mutationFn runs.
    const enteredPromise = new Promise<void>((resolve) => {
      onMutateEntered.push(resolve);
    });
    const updateHook = renderHook(() => useUpdatePlaylistMutation(), { wrapper });
    const onErrorSpy = vi.fn();
    let stalePromise!: Promise<PlaylistDetail>;
    act(() => {
      stalePromise = updateHook.result.current.mutateAsync(
        { playlistId: "pl-1", payload: { name: "User A Before Switch" } },
        { onError: onErrorSpy }
      );
    });
    await enteredPromise;

    // Session transitions to User B while User A's mutation is paused before mutationFn.
    clearCsrfToken();
    releaseOnMutate.shift()?.();

    await act(async () => {
      await expect(stalePromise).rejects.toMatchObject({ name: "AbortError" });
    });

    expect(fetchMock).not.toHaveBeenCalled();
    expect(onErrorSpy).toHaveBeenCalledTimes(1);
    expect(onErrorSpy.mock.calls[0]?.[0]).toMatchObject({ name: "AbortError" });
    expect(onErrorSpy.mock.calls[0]?.[1]).toEqual({
      playlistId: "pl-1",
      payload: { name: "User A Before Switch" },
    });
    await waitFor(() => {
      expect(updateHook.result.current.isError).toBe(true);
      expect(updateHook.result.current.error).toMatchObject({ name: "AbortError" });
      expect(updateHook.result.current.variables).toEqual({
        playlistId: "pl-1",
        payload: { name: "User A Before Switch" },
      });
    });
    expect(queryClient.getQueryData(libraryQueryKeys.playlistDetail("pl-1"))).toEqual(userBPlaylist);

    // 2. Also verify the single-microtask yield with a standard QueryClient (no custom MutationCache).
    const plainQueryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const plainWrapper = createWrapper(plainQueryClient);
    plainQueryClient.setQueryData(libraryQueryKeys.likedIds, { track_ids: ["user-b-track"] });

    const likeHook = renderHook(() => useLikeTrackMutation(), { wrapper: plainWrapper });
    let microtaskPromise!: Promise<void>;
    act(() => {
      microtaskPromise = likeHook.result.current.mutateAsync(sampleTrack.id);
      // Synchronous session transition before awaited onMutate resolves into mutationFn.
      clearCsrfToken();
    });

    await act(async () => {
      await expect(microtaskPromise).rejects.toMatchObject({ name: "AbortError" });
    });

    // 3. Also verify fire-and-forget mutate() aborts before dispatch with unwrapped callback variables.
    const mutateOnError = vi.fn();
    act(() => {
      likeHook.result.current.mutate(sampleTrack.id, { onError: mutateOnError });
      clearCsrfToken();
    });
    await waitFor(() => expect(mutateOnError).toHaveBeenCalledTimes(1));
    expect(mutateOnError.mock.calls[0]?.[0]).toMatchObject({ name: "AbortError" });
    expect(mutateOnError.mock.calls[0]?.[1]).toBe(sampleTrack.id);

    expect(fetchMock).not.toHaveBeenCalled();
    expect(plainQueryClient.getQueryData(libraryQueryKeys.likedIds)).toEqual({
      track_ids: ["user-b-track"],
    });
  });

  it("isolates invocation epochs for overlapping mutations reusing the same variables object and dispatches same-session calls normally", async () => {
    const releaseGates: Array<() => void> = [];
    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
      mutationCache: new MutationCache({
        onMutate: () =>
          new Promise<void>((resolve) => {
            releaseGates.push(resolve);
          }),
      }),
    });
    const wrapper = createWrapper(queryClient);

    const dispatchedNames: string[] = [];
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/auth/csrf")) {
        return jsonResponse({ csrf_token: "v1.s.curr" });
      }
      if (url.endsWith("/playlists/pl-1") && init?.method === "PATCH") {
        const body = JSON.parse(String(init.body)) as { name?: string };
        dispatchedNames.push(body.name ?? "");
        return jsonResponse({ ...samplePlaylistDetail, name: body.name ?? "" });
      }
      if (url.includes("/me/liked-tracks/") && init?.method === "PUT") {
        return new Response(null, { status: 204 });
      }
      return jsonResponse({});
    });
    vi.stubGlobal("fetch", fetchMock);

    // Part A: Reusing the exact same variables object across a session transition;
    // User B's onMutate resolves BEFORE User A's onMutate, and User A must NOT inherit User B's epoch.
    const sharedVariables = { playlistId: "pl-1", payload: { name: "Shared Payload" } };
    const updateHook = renderHook(() => useUpdatePlaylistMutation(), { wrapper });

    let userAPromise!: Promise<PlaylistDetail>;
    let userBPromise!: Promise<PlaylistDetail>;
    act(() => {
      userAPromise = updateHook.result.current.mutateAsync(sharedVariables);
      clearCsrfToken();
      userBPromise = updateHook.result.current.mutateAsync(sharedVariables);
    });
    expect(releaseGates).toHaveLength(2);

    // Resolve User B (index 1) first, then User A (index 0).
    releaseGates[1]?.();
    await act(async () => {
      const resB = await userBPromise;
      expect(resB.name).toBe("Shared Payload");
    });

    releaseGates[0]?.();
    await act(async () => {
      await expect(userAPromise).rejects.toMatchObject({ name: "AbortError" });
    });

    expect(dispatchedNames).toEqual(["Shared Payload"]);
    expect(queryClient.getQueryData(libraryQueryKeys.playlistDetail("pl-1"))).toMatchObject({
      name: "Shared Payload",
    });

    // Part B: Two concurrent same-session mutations on the same hook both dispatch normally.
    const likeHook = renderHook(() => useLikeTrackMutation(), { wrapper });
    let like1!: Promise<void>;
    let like2!: Promise<void>;
    act(() => {
      like1 = likeHook.result.current.mutateAsync("track-a");
      like2 = likeHook.result.current.mutateAsync("track-b");
    });
    expect(releaseGates).toHaveLength(4);
    releaseGates[2]?.();
    releaseGates[3]?.();

    await act(async () => {
      await Promise.all([like1, like2]);
    });

    const likeCalls = fetchMock.mock.calls.filter(
      ([u, i]) => String(u).includes("/me/liked-tracks/") && i?.method === "PUT"
    );
    expect(likeCalls).toHaveLength(2);
    expect(String(likeCalls[0]?.[0])).toContain("/me/liked-tracks/track-a");
    expect(String(likeCalls[1]?.[0])).toContain("/me/liked-tracks/track-b");
  });

  it("enforces invocation-to-dispatch epoch abort across all nine mutation hooks", async () => {
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const wrapper = createWrapper(queryClient);
    const fetchMock = vi.fn(async () => jsonResponse({}));
    vi.stubGlobal("fetch", fetchMock);

    const hooks = {
      like: renderHook(() => useLikeTrackMutation(), { wrapper }),
      unlike: renderHook(() => useUnlikeTrackMutation(), { wrapper }),
      create: renderHook(() => useCreatePlaylistMutation(), { wrapper }),
      update: renderHook(() => useUpdatePlaylistMutation(), { wrapper }),
      remove: renderHook(() => useDeletePlaylistMutation(), { wrapper }),
      addTrack: renderHook(() => useAddPlaylistTrackMutation(), { wrapper }),
      removeTrack: renderHook(() => useRemovePlaylistTrackMutation(), { wrapper }),
      reorder: renderHook(() => useReorderPlaylistTracksMutation(), { wrapper }),
      playEvent: renderHook(() => useRecordPlayEventMutation(), { wrapper }),
    };

    const promises: Array<Promise<unknown>> = [];
    act(() => {
      promises.push(hooks.like.result.current.mutateAsync("t-1"));
      promises.push(hooks.unlike.result.current.mutateAsync("t-1"));
      promises.push(hooks.create.result.current.mutateAsync({ name: "PL" }));
      promises.push(
        hooks.update.result.current.mutateAsync({ playlistId: "pl-1", payload: { name: "PL2" } })
      );
      promises.push(hooks.remove.result.current.mutateAsync("pl-1"));
      promises.push(
        hooks.addTrack.result.current.mutateAsync({ playlistId: "pl-1", trackId: "t-1" })
      );
      promises.push(
        hooks.removeTrack.result.current.mutateAsync({ playlistId: "pl-1", trackId: "t-1" })
      );
      promises.push(
        hooks.reorder.result.current.mutateAsync({ playlistId: "pl-1", trackIds: ["t-1"] })
      );
      promises.push(
        hooks.playEvent.result.current.mutateAsync({
          payload: {
            track_id: sampleTrack.id,
            idempotency_key: "idem_abort_0001",
            played_ms: 30_000,
            started_at: "2026-12-22T10:00:00Z",
            source: "home",
          },
        })
      );
      clearCsrfToken();
    });

    await act(async () => {
      const results = await Promise.allSettled(promises);
      expect(results).toHaveLength(9);
      for (const result of results) {
        expect(result.status).toBe("rejected");
        if (result.status === "rejected") {
          expect(result.reason).toMatchObject({ name: "AbortError" });
        }
      }
    });

    expect(fetchMock).not.toHaveBeenCalled();
  });
});
