import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  authQueryKeys,
  registerAuthUnauthenticatedHandler,
  useAuthQuery,
  useLoginMutation,
  useLogoutMutation,
  useRegisterMutation,
  useUpdateProfileMutation,
  useUserProfileQuery,
} from "@/shared/api/auth";
import { clearCsrfToken, fetchCsrfToken } from "@/shared/api/client";
import {
  type PlaylistDetail,
  libraryQueryKeys,
  useLikedTrackIdsQuery,
  usePlaylistDetailQuery,
} from "@/shared/api/library";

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

describe("Auth TanStack Query hooks", () => {
  beforeEach(() => {
    clearCsrfToken();
  });

  afterEach(() => {
    vi.restoreAllMocks();
    clearCsrfToken();
  });

  it("maps anonymous 401 on /auth/me to null without retries", async () => {
    const queryClient = new QueryClient();
    const fetchMock = vi.fn().mockResolvedValue(
      jsonResponse(
        { error: { code: "unauthenticated", message: "Authentication required", request_id: "r1" } },
        401
      )
    );
    vi.stubGlobal("fetch", fetchMock);

    const { result } = renderHook(() => useAuthQuery(), { wrapper: createWrapper(queryClient) });
    await waitFor(() => expect(result.current.isSuccess).toBe(true));

    expect(result.current.data).toBeNull();
    expect(result.current.isError).toBe(false);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("rotates CSRF token on login and register and updates auth cache", async () => {
    const queryClient = new QueryClient();
    let csrfSequence = 0;
    const userPayload = {
      id: "user-1",
      email: "mira@example.com",
      display_name: "Mira Listener",
      role: "listener",
      created_at: "2026-12-15T00:00:00Z",
    };

    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/auth/csrf")) {
        csrfSequence += 1;
        return jsonResponse({ csrf_token: `v1.ctx.tok${csrfSequence}` });
      }
      if (url.endsWith("/auth/register")) {
        return jsonResponse(userPayload, 201);
      }
      if (url.endsWith("/auth/login")) {
        return jsonResponse(userPayload, 200);
      }
      return jsonResponse({});
    });
    vi.stubGlobal("fetch", fetchMock);

    const wrapper = createWrapper(queryClient);
    const { result: registerHook } = renderHook(() => useRegisterMutation(), { wrapper });

    await act(async () => {
      await registerHook.current.mutateAsync({
        email: "mira@example.com",
        password: "correct horse battery staple",
        display_name: "Mira Listener",
      });
    });

    expect(queryClient.getQueryData(authQueryKeys.me)).toEqual(userPayload);
    // Token 1 was pre-auth; post-register refreshed token 2 immediately into memory
    expect(await fetchCsrfToken()).toBe("v1.ctx.tok2");

    const { result: loginHook } = renderHook(() => useLoginMutation(), { wrapper });
    await act(async () => {
      await loginHook.current.mutateAsync({
        email: "mira@example.com",
        password: "correct horse battery staple",
      });
    });
    expect(await fetchCsrfToken()).toBe("v1.ctx.tok3");
  });

  it("updates caches on profile edit, clears caches on logout, and handles 401 session expiry", async () => {
    const queryClient = new QueryClient();
    const unregister = registerAuthUnauthenticatedHandler(queryClient);

    const initialUser = {
      id: "user-1",
      email: "mira@example.com",
      display_name: "Mira Listener",
      role: "listener" as const,
      created_at: "2026-12-15T00:00:00Z",
    };
    queryClient.setQueryData(authQueryKeys.me, initialUser);

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/auth/csrf")) {
        return jsonResponse({ csrf_token: "v1.s.session" });
      }
      if (url.endsWith("/users/me") && init?.method === "PATCH") {
        return jsonResponse({
          ...initialUser,
          display_name: "Mira Updated",
          is_active: true,
          updated_at: "2026-12-15T01:00:00Z",
        });
      }
      if (url.endsWith("/auth/logout")) {
        return new Response(null, { status: 204 });
      }
      if (url.endsWith("/users/me") && init?.method === "GET") {
        return jsonResponse(
          { error: { code: "unauthenticated", message: "Expired", request_id: "r5" } },
          401
        );
      }
      return jsonResponse({});
    });
    vi.stubGlobal("fetch", fetchMock);

    const wrapper = createWrapper(queryClient);
    const { result: updateHook } = renderHook(() => useUpdateProfileMutation(), { wrapper });

    await act(async () => {
      await updateHook.current.mutateAsync({ display_name: "Mira Updated" });
    });
    expect(queryClient.getQueryData(authQueryKeys.me)).toMatchObject({
      display_name: "Mira Updated",
    });

    const { result: logoutHook } = renderHook(() => useLogoutMutation(), { wrapper });
    await act(async () => {
      await logoutHook.current.mutateAsync();
    });
    expect(queryClient.getQueryData(authQueryKeys.me)).toBeNull();
    expect(queryClient.getQueryData(authQueryKeys.profile)).toBeUndefined();

    // Simulate expired session hitting /users/me triggers unauthenticated handler
    queryClient.setQueryData(authQueryKeys.me, initialUser);
    renderHook(() => useUserProfileQuery(true), { wrapper });
    await waitFor(() => expect(queryClient.getQueryData(authQueryKeys.me)).toBeNull());
    expect(queryClient.getQueryData(authQueryKeys.profile)).toBeUndefined();

    unregister();
  });

  it("cancels in-flight library queries, purges private cache, preserves public catalog, and resets public playlist detail on logout, login, register, and 401", async () => {
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const unregister = registerAuthUnauthenticatedHandler(queryClient);
    const wrapper = createWrapper(queryClient);

    const userA = {
      id: "user-a",
      email: "a@example.com",
      display_name: "User A",
      role: "listener" as const,
      created_at: "2026-12-15T00:00:00Z",
    };
    const userB = {
      id: "user-b",
      email: "b@example.com",
      display_name: "User B",
      role: "listener" as const,
      created_at: "2026-12-16T00:00:00Z",
    };
    const publicPlaylistBase: PlaylistDetail = {
      id: "pl-pub",
      owner_id: "user-a",
      owner_display_name: "User A",
      name: "Shared Mix",
      description: null,
      visibility: "public",
      is_owner: true,
      track_count: 0,
      created_at: "2026-12-15T00:00:00Z",
      updated_at: "2026-12-15T00:00:00Z",
      tracks: [],
    };
    const privatePlaylist: PlaylistDetail = {
      ...publicPlaylistBase,
      id: "pl-priv",
      name: "Secret Mix",
      visibility: "private",
    };

    const seedPrivateAndPublicCaches = () => {
      queryClient.setQueryData(authQueryKeys.me, userA);
      queryClient.setQueryData(libraryQueryKeys.likedIds, { track_ids: ["t-a"] });
      queryClient.setQueryData(libraryQueryKeys.likedTracks(1, 20), {
        items: [],
        page: 1,
        page_size: 20,
        total: 1,
      });
      queryClient.setQueryData(libraryQueryKeys.myPlaylists(1, 20), {
        items: [],
        page: 1,
        page_size: 20,
        total: 1,
      });
      queryClient.setQueryData(libraryQueryKeys.recentlyPlayed(1, 20), {
        items: [],
        page: 1,
        page_size: 20,
        total: 1,
      });
      queryClient.setQueryData(libraryQueryKeys.playlistDetail("pl-priv"), privatePlaylist);
      queryClient.setQueryData(libraryQueryKeys.playlistDetail("pl-pub"), publicPlaylistBase);
      // Loading/undefined entry must also be removed.
      queryClient.getQueryCache().build(queryClient, {
        queryKey: libraryQueryKeys.playlistDetail("pl-loading"),
      });
      // Public catalog/search caches must stay intact.
      queryClient.setQueryData(["catalog", "home"], { featured_albums: [], recent_tracks: [], genres: [] });
      queryClient.setQueryData(["catalog", "search", { q: "sky" }], { query: "sky" });
    };

    let currentViewerIsOwner = true;
    let publicFetchObservedMe: unknown = "unset";
    const likedIdsCalls: Array<{
      signal: AbortSignal | null | undefined;
      resolve: (res: Response) => void;
    }> = [];
    let csrfSeq = 0;

    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (url.endsWith("/auth/csrf")) {
          csrfSeq += 1;
          return Promise.resolve(jsonResponse({ csrf_token: `v1.s.tok${csrfSeq}` }));
        }
        if (url.endsWith("/playlists/pl-pub")) {
          publicFetchObservedMe = queryClient.getQueryData(authQueryKeys.me);
          return Promise.resolve(
            jsonResponse({ ...publicPlaylistBase, is_owner: currentViewerIsOwner })
          );
        }
        if (url.endsWith("/me/liked-tracks/ids")) {
          return new Promise<Response>((resolve) => {
            likedIdsCalls.push({ signal: init?.signal, resolve });
          });
        }
        if (url.endsWith("/auth/logout")) {
          return Promise.resolve(new Response(null, { status: 204 }));
        }
        if (url.endsWith("/auth/login")) {
          return Promise.resolve(jsonResponse(userB, 200));
        }
        if (url.endsWith("/auth/register")) {
          return Promise.resolve(jsonResponse(userB, 201));
        }
        if (url.endsWith("/users/me")) {
          return Promise.resolve(
            jsonResponse(
              { error: { code: "unauthenticated", message: "Expired", request_id: "r-exp" } },
              401
            )
          );
        }
        return Promise.resolve(jsonResponse({}));
      })
    );

    const cancelSpy = vi.spyOn(queryClient, "cancelQueries");

    // Mount active public playlist detail observer and verify initial owner state.
    seedPrivateAndPublicCaches();
    const pubHook = renderHook(() => usePlaylistDetailQuery("pl-pub"), { wrapper });
    expect(pubHook.result.current.data?.is_owner).toBe(true);

    // 1. Login switch (User A -> User B) with an in-flight private likedIds query.
    const likesHook = renderHook(() => useLikedTrackIdsQuery(true), { wrapper });
    await waitFor(() => expect(likedIdsCalls).toHaveLength(1));
    const userALikesCall = likedIdsCalls[0]!;
    // Replace cached value after starting fetch so removal assertion is unambiguous.
    queryClient.setQueryData(libraryQueryKeys.likedIds, { track_ids: ["t-a"] });

    currentViewerIsOwner = false;
    const loginHook = renderHook(() => useLoginMutation(), { wrapper });
    await act(async () => {
      await loginHook.result.current.mutateAsync({ email: "b@example.com", password: "pw" });
    });

    expect(cancelSpy).toHaveBeenCalledWith({ queryKey: libraryQueryKeys.all });
    expect(userALikesCall.signal?.aborted).toBe(true);
    expect(publicFetchObservedMe).toEqual(userB);
    await waitFor(() => expect(pubHook.result.current.data?.is_owner).toBe(false));

    expect(queryClient.getQueryData(libraryQueryKeys.likedIds)).toBeUndefined();
    expect(queryClient.getQueryData(libraryQueryKeys.likedTracks(1, 20))).toBeUndefined();
    expect(queryClient.getQueryData(libraryQueryKeys.myPlaylists(1, 20))).toBeUndefined();
    expect(queryClient.getQueryData(libraryQueryKeys.recentlyPlayed(1, 20))).toBeUndefined();
    expect(queryClient.getQueryData(libraryQueryKeys.playlistDetail("pl-priv"))).toBeUndefined();
    expect(queryClient.getQueryCache().find({ queryKey: libraryQueryKeys.playlistDetail("pl-loading") })).toBeUndefined();
    expect(queryClient.getQueryData(["catalog", "home"])).toBeDefined();
    expect(queryClient.getQueryData(["catalog", "search", { q: "sky" }])).toBeDefined();

    // Even if User A's cancelled likedIds fetch ignores abort and resolves late, it cannot repopulate cache.
    userALikesCall.resolve(jsonResponse({ track_ids: ["leaked-user-a-id"] }));
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(queryClient.getQueryData(libraryQueryKeys.likedIds)).toBeUndefined();
    likesHook.unmount();

    // 2. Logout clears private data, sets me=null before public refetch, and refreshes is_owner.
    seedPrivateAndPublicCaches();
    currentViewerIsOwner = false;
    publicFetchObservedMe = "unset";
    const logoutHook = renderHook(() => useLogoutMutation(), { wrapper });
    await act(async () => {
      await logoutHook.result.current.mutateAsync();
    });
    expect(publicFetchObservedMe).toBeNull();
    await waitFor(() => expect(pubHook.result.current.data?.is_owner).toBe(false));
    expect(queryClient.getQueryData(libraryQueryKeys.playlistDetail("pl-priv"))).toBeUndefined();
    expect(queryClient.getQueryData(libraryQueryKeys.likedIds)).toBeUndefined();

    // 3. Register transition purges prior user's private cache and updates public detail for User B.
    seedPrivateAndPublicCaches();
    publicFetchObservedMe = "unset";
    const registerHook = renderHook(() => useRegisterMutation(), { wrapper });
    await act(async () => {
      await registerHook.result.current.mutateAsync({
        email: "b@example.com",
        password: "valid long password",
        display_name: "User B",
      });
    });
    expect(publicFetchObservedMe).toEqual(userB);
    await waitFor(() => expect(pubHook.result.current.data?.is_owner).toBe(false));
    expect(queryClient.getQueryData(libraryQueryKeys.playlistDetail("pl-priv"))).toBeUndefined();

    // 4. 401 session expiry triggers clearAuthState purge and sets me=null before refetch.
    seedPrivateAndPublicCaches();
    publicFetchObservedMe = "unset";
    renderHook(() => useUserProfileQuery(true), { wrapper });
    await waitFor(() => expect(queryClient.getQueryData(authQueryKeys.me)).toBeNull());
    expect(publicFetchObservedMe).toBeNull();
    expect(queryClient.getQueryData(libraryQueryKeys.playlistDetail("pl-priv"))).toBeUndefined();
    expect(queryClient.getQueryData(libraryQueryKeys.recentlyPlayed(1, 20))).toBeUndefined();
    expect(queryClient.getQueryData(["catalog", "home"])).toBeDefined();

    unregister();
  });
});
