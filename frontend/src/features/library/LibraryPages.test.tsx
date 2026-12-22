import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, useNavigate } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AppRoutes } from "@/app/routes";
import { type AuthUser, authQueryKeys, clearAuthState } from "@/shared/api/auth";
import type { TrackSummary } from "@/shared/api/catalog";
import { clearCsrfToken } from "@/shared/api/client";
import {
  type LikedTrackItem,
  type PlaylistDetail,
  type PlaylistSummary,
  type RecentlyPlayedItem,
  libraryQueryKeys,
  purgeLibraryCache,
} from "@/shared/api/library";
import { selectCurrentTrack, usePlayerStore } from "@/stores/playerStore";

const userA: AuthUser = {
  id: "user-a",
  email: "a@example.com",
  display_name: "User A",
  role: "listener",
  created_at: "2026-12-20T00:00:00Z",
};

const userB: AuthUser = {
  id: "user-b",
  email: "b@example.com",
  display_name: "User B",
  role: "listener",
  created_at: "2026-12-21T00:00:00Z",
};

function makeTrack(id: string, title: string): TrackSummary {
  return {
    id,
    title,
    duration_ms: 214_000,
    track_number: 1,
    disc_number: 1,
    is_explicit: false,
    artwork_url: null,
    album: { id: "alb-1", title: "Neon Horizons", cover_url: null },
    artists: [{ id: "art-1", name: "Mira Solis", credit_role: "primary", artist_order: 0 }],
    genres: [],
  };
}

function makePlaylist(index: number, overrides: Partial<PlaylistSummary> = {}): PlaylistSummary {
  return {
    id: `pl-${index}`,
    owner_id: userA.id,
    owner_display_name: userA.display_name,
    name: `Playlist ${index}`,
    description: index === 1 ? "Evening synths" : null,
    visibility: index % 2 === 0 ? "public" : "private",
    is_owner: true,
    track_count: index === 1 ? 1 : index,
    created_at: "2026-12-20T00:00:00Z",
    updated_at: "2026-12-20T00:00:00Z",
    ...overrides,
  };
}

const track1 = makeTrack("11111111-1111-1111-1111-111111111111", "Glass Skyline");
const track2 = makeTrack("22222222-2222-2222-2222-222222222222", "Signal Drift");
const track3 = makeTrack("33333333-3333-3333-3333-333333333333", "Aurora Pulse");

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function createQueryClient(initialUser: AuthUser | null) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  queryClient.setQueryData(authQueryKeys.me, initialUser);
  return queryClient;
}

function HistoryProbe({ onReady }: { onReady: (navigate: ReturnType<typeof useNavigate>) => void }) {
  const navigate = useNavigate();
  onReady(navigate);
  return null;
}

function renderRoutes(
  initialEntries: string[],
  queryClient: QueryClient,
  onNavigateReady?: (navigate: ReturnType<typeof useNavigate>) => void
) {
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={initialEntries}>
        {onNavigateReady ? <HistoryProbe onReady={onNavigateReady} /> : null}
        <AppRoutes />
      </MemoryRouter>
    </QueryClientProvider>
  );
}

describe("Slice D — Library, Liked Tracks, Recently Played, routes, and navigation", () => {
  beforeEach(() => {
    clearCsrfToken();
    usePlayerStore.getState().reset();
  });

  afterEach(() => {
    usePlayerStore.getState().reset();
    clearCsrfToken();
    vi.restoreAllMocks();
  });

  it.each([
    ["/library", /next=%2Flibrary/],
    ["/liked", /next=%2Fliked/],
    ["/recently-played", /next=%2Frecently-played/],
  ])("redirects anonymous visitors from %s to /login without calling /me/*", async (route) => {
    const queryClient = createQueryClient(null);
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      void input;
      return jsonResponse({});
    });
    vi.stubGlobal("fetch", fetchMock);

    renderRoutes([route], queryClient);

    expect(await screen.findByRole("heading", { name: /sign in/i })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: /your library/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: /liked tracks/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: /recently played/i })).not.toBeInTheDocument();
    expect(
      fetchMock.mock.calls.filter(([u]) => String(u).includes("/me/"))
    ).toHaveLength(0);
  });

  it("wires desktop/mobile navigation, active states, back/forward history, and avoids duplicate /auth/me calls", async () => {
    const queryClient = createQueryClient(userA);
    let navigateFn!: ReturnType<typeof useNavigate>;
    let authMeCalls = 0;

    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL) => {
        const url = String(input);
        if (url.endsWith("/auth/me")) {
          authMeCalls += 1;
          return Promise.resolve(jsonResponse(userA));
        }
        if (url.includes("/me/playlists?")) {
          return Promise.resolve(jsonResponse({ items: [], page: 1, page_size: 20, total: 0 }));
        }
        if (url.endsWith("/me/liked-tracks/ids")) {
          return Promise.resolve(jsonResponse({ track_ids: [] }));
        }
        if (url.includes("/me/liked-tracks?")) {
          return Promise.resolve(jsonResponse({ items: [], page: 1, page_size: 20, total: 0 }));
        }
        if (url.includes("/me/recently-played?")) {
          return Promise.resolve(jsonResponse({ items: [], page: 1, page_size: 20, total: 0 }));
        }
        if (url.includes("/home")) {
          return Promise.resolve(
            jsonResponse({ featured_albums: [], recent_tracks: [], genres: [] })
          );
        }
        return Promise.resolve(jsonResponse({}));
      })
    );

    renderRoutes(["/library"], queryClient, (nav) => {
      navigateFn = nav;
    });

    expect(await screen.findByRole("heading", { name: "Your Library" })).toBeInTheDocument();

    const sidebarNav = screen.getByRole("navigation", { name: /primary navigation/i });
    const mobileNav = screen.getByRole("navigation", { name: /mobile navigation/i });

    expect(within(sidebarNav).getByRole("link", { name: "Library" })).toHaveAttribute(
      "aria-current",
      "page"
    );
    expect(within(mobileNav).getByRole("link", { name: "Home" })).toBeInTheDocument();
    expect(within(mobileNav).getByRole("link", { name: "Search" })).toBeInTheDocument();
    expect(within(mobileNav).getByRole("link", { name: "Library" })).toHaveAttribute(
      "aria-current",
      "page"
    );

    // Navigate to Liked Tracks via sidebar
    fireEvent.click(within(sidebarNav).getByRole("link", { name: "Liked Tracks" }));
    expect(await screen.findByRole("heading", { name: "Liked Tracks" })).toBeInTheDocument();
    expect(within(sidebarNav).getByRole("link", { name: "Liked Tracks" })).toHaveAttribute(
      "aria-current",
      "page"
    );
    expect(within(sidebarNav).getByRole("link", { name: "Library" })).not.toHaveAttribute(
      "aria-current"
    );

    // Navigate to Recently Played via sidebar
    fireEvent.click(within(sidebarNav).getByRole("link", { name: "Recently Played" }));
    expect(await screen.findByRole("heading", { name: "Recently Played" })).toBeInTheDocument();
    expect(within(sidebarNav).getByRole("link", { name: "Recently Played" })).toHaveAttribute(
      "aria-current",
      "page"
    );

    // Back / forward history works across library views
    act(() => {
      navigateFn(-1);
    });
    expect(await screen.findByRole("heading", { name: "Liked Tracks" })).toBeInTheDocument();

    act(() => {
      navigateFn(-1);
    });
    expect(await screen.findByRole("heading", { name: "Your Library" })).toBeInTheDocument();

    act(() => {
      navigateFn(1);
    });
    expect(await screen.findByRole("heading", { name: "Liked Tracks" })).toBeInTheDocument();

    // Existing Search and Home routes remain intact
    fireEvent.click(within(sidebarNav).getByRole("link", { name: "Search" }));
    expect(await screen.findByText(/search the catalog/i)).toBeInTheDocument();

    fireEvent.click(within(sidebarNav).getByRole("link", { name: "Home" }));
    expect(await screen.findByText(/no published music yet/i)).toBeInTheDocument();

    // Auth query was already cached — zero redundant /auth/me fetches during navigation
    expect(authMeCalls).toBe(0);
  });

  it("renders LibraryPage loading, error/retry, empty, pagination, out-of-range recovery, and playlist creation", async () => {
    const queryClient = createQueryClient(userA);
    let failFirstLoad = true;
    let createCalls = 0;
    let createMode: "success" | "limit" = "success";
    let playlists: PlaylistSummary[] = [];
    const playlistRequests: string[] = [];

    const allPlaylistsPage1 = Array.from({ length: 20 }, (_, i) => makePlaylist(i + 1));
    const allPlaylistsPage2 = [makePlaylist(21)];

    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (url.endsWith("/auth/csrf")) {
          return Promise.resolve(jsonResponse({ csrf_token: "v1.s.lib" }));
        }
        if (url.includes("/me/playlists?")) {
          playlistRequests.push(url);
          if (failFirstLoad) {
            failFirstLoad = false;
            return Promise.resolve(
              jsonResponse(
                { error: { code: "internal_error", message: "Library offline", request_id: "l1" } },
                500
              )
            );
          }
          const parsed = new URL(url);
          const page = Number(parsed.searchParams.get("page") ?? "1");
          if (playlists.length === 0) {
            return Promise.resolve(jsonResponse({ items: [], page, page_size: 20, total: 0 }));
          }
          if (page === 1) {
            return Promise.resolve(
              jsonResponse({ items: playlists.slice(0, 20), page: 1, page_size: 20, total: playlists.length })
            );
          }
          return Promise.resolve(
            jsonResponse({
              items: playlists.slice((page - 1) * 20, page * 20),
              page,
              page_size: 20,
              total: playlists.length,
            })
          );
        }
        if (url.endsWith("/playlists") && init?.method === "POST") {
          createCalls += 1;
          const body = JSON.parse(String(init.body)) as {
            name: string;
            description: string | null;
            visibility: "private" | "public";
          };
          if (createMode === "limit") {
            return Promise.resolve(
              jsonResponse(
                {
                  error: {
                    code: "playlist_limit_exceeded",
                    message: "Playlist limit reached",
                    request_id: "c1",
                  },
                },
                409
              )
            );
          }
          const created: PlaylistDetail = {
            id: "pl-created",
            owner_id: userA.id,
            owner_display_name: userA.display_name,
            name: body.name,
            description: body.description,
            visibility: body.visibility,
            is_owner: true,
            track_count: 0,
            created_at: "2026-12-22T00:00:00Z",
            updated_at: "2026-12-22T00:00:00Z",
            tracks: [],
          };
          playlists = [created, ...playlists];
          return Promise.resolve(jsonResponse(created, 201));
        }
        return Promise.resolve(jsonResponse({}));
      })
    );

    const firstLibraryView = renderRoutes(["/library"], queryClient);

    // Loading -> error state -> retry into empty state
    expect(screen.getByLabelText("Loading playlists")).toBeInTheDocument();
    expect(await screen.findByRole("alert")).toHaveTextContent("Library offline");

    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("No playlists yet")).toBeInTheDocument();

    // Quick links present on /library
    const main = screen.getByRole("main");
    expect(within(main).getByRole("link", { name: /liked tracks/i })).toHaveAttribute("href", "/liked");
    expect(within(main).getByRole("link", { name: /recently played/i })).toHaveAttribute(
      "href",
      "/recently-played"
    );

    // Validation rejects blank name without POST
    fireEvent.change(screen.getByLabelText(/playlist name/i), { target: { value: "   " } });
    fireEvent.click(screen.getByRole("button", { name: /create playlist/i }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Playlist name is required.");
    expect(createCalls).toBe(0);

    // Server 409 error surfaces cleanly
    createMode = "limit";
    fireEvent.change(screen.getByLabelText(/playlist name/i), { target: { value: "Focus Mix" } });
    fireEvent.click(screen.getByRole("button", { name: /create playlist/i }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Playlist limit reached");
    expect(createCalls).toBe(1);

    // Successful create sends normalized payload, shows status, and refetches list
    createMode = "success";
    playlists = [...allPlaylistsPage1, ...allPlaylistsPage2];
    fireEvent.change(screen.getByLabelText(/playlist name/i), {
      target: { value: "  Night Drive  " },
    });
    fireEvent.change(screen.getByLabelText(/description/i), { target: { value: "   " } });
    fireEvent.change(screen.getByLabelText(/visibility/i), { target: { value: "public" } });

    const submitBtn = screen.getByRole("button", { name: /create playlist/i });
    act(() => {
      fireEvent.click(submitBtn);
      fireEvent.click(submitBtn);
    });

    expect(await screen.findByRole("status")).toHaveTextContent("Created playlist Night Drive");
    expect(createCalls).toBe(2);
    expect(await screen.findByRole("heading", { name: "Night Drive" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /playlist 1\b/i })).toHaveAttribute(
      "href",
      "/playlist/pl-1"
    );
    expect(screen.getByText("1 track")).toBeInTheDocument();

    // Pagination page 1 -> page 2 -> page 1
    expect(playlistRequests[0]).toContain("page=1&page_size=20");
    fireEvent.click(screen.getByRole("button", { name: "Next page" }));
    expect(await screen.findByRole("heading", { name: "Playlist 20" })).toBeInTheDocument();
    expect(playlistRequests.some((u) => u.includes("page=2&page_size=20"))).toBe(true);

    fireEvent.click(screen.getByRole("button", { name: "Previous page" }));
    expect(await screen.findByRole("heading", { name: "Night Drive" })).toBeInTheDocument();

    // Out-of-range page shows recovery back to page 1
    firstLibraryView.unmount();
    const outOfRangeClient = createQueryClient(userA);
    renderRoutes(["/library?page=5"], outOfRangeClient);
    expect(await screen.findByText("No playlists on page 5.")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Back to page 1" }));
    expect(await screen.findByRole("heading", { name: "Night Drive" })).toBeInTheDocument();
  });

  it("clears LibraryPage create-playlist form and ignores stale submission on account transition", async () => {
    const queryClient = createQueryClient(userA);
    let resolveCreate!: (res: Response) => void;
    let listCallCount = 0;

    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (url.endsWith("/auth/csrf")) return Promise.resolve(jsonResponse({ csrf_token: "v1.s.tok" }));
        if (url.includes("/me/playlists?")) {
          listCallCount += 1;
          return Promise.resolve(
            jsonResponse({
              items: listCallCount === 1 ? [makePlaylist(1, { name: "User A Mix" })] : [makePlaylist(2, { owner_id: userB.id, owner_display_name: userB.display_name, name: "User B Mix" })],
              page: 1,
              page_size: 20,
              total: 1,
            })
          );
        }
        if (url.endsWith("/playlists") && init?.method === "POST") {
          return new Promise<Response>((resolve) => {
            resolveCreate = resolve;
          });
        }
        return Promise.resolve(jsonResponse({}));
      })
    );

    renderRoutes(["/library"], queryClient);
    expect(await screen.findByRole("heading", { name: "User A Mix" })).toBeInTheDocument();

    const nameInput = screen.getByLabelText(/playlist name/i);
    fireEvent.change(nameInput, { target: { value: "Secret User A List" } });
    fireEvent.click(screen.getByRole("button", { name: /create playlist/i }));
    await waitFor(() => expect(resolveCreate).toBeDefined());

    act(() => {
      clearCsrfToken();
      queryClient.setQueryData(authQueryKeys.me, userB);
      purgeLibraryCache(queryClient);
    });

    resolveCreate(
      jsonResponse(
        {
          ...makePlaylist(99, { name: "Secret User A List" }),
          tracks: [],
        },
        201
      )
    );

    expect(await screen.findByRole("heading", { name: "User B Mix" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "User A Mix" })).not.toBeInTheDocument();
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
    expect(screen.getByLabelText(/playlist name/i)).toHaveValue("");
  });

  it("renders LikedTracksPage states, pagination, playSource='liked', unlike invalidation, and cache isolation", async () => {
    const queryClient = createQueryClient(userA);
    queryClient.setQueryData(["catalog", "home"], { featured_albums: [], recent_tracks: [track1], genres: [] });

    let failFirst = true;
    let likedItems: LikedTrackItem[] = [];
    let likedIds = [track1.id, track2.id];
    const likedPage1: LikedTrackItem[] = Array.from({ length: 20 }, (_, i) => ({
      track: makeTrack(`t-${i + 1}`, i === 0 ? track1.title : i === 1 ? track2.title : `Liked ${i + 1}`),
      liked_at: "2026-12-22T01:00:00Z",
    }));
    likedIds = likedPage1.map((item) => item.track.id);
    const likedPage2: LikedTrackItem[] = [{ track: track3, liked_at: "2026-12-21T01:00:00Z" }];
    const invalidateSpy = vi.spyOn(queryClient, "invalidateQueries");
    const requestedUrls: string[] = [];

    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        requestedUrls.push(url);
        if (url.endsWith("/auth/csrf")) return Promise.resolve(jsonResponse({ csrf_token: "v1.s.lk" }));
        if (url.endsWith("/me/liked-tracks/ids")) {
          return Promise.resolve(jsonResponse({ track_ids: [...likedIds] }));
        }
        if (url.includes("/me/liked-tracks?") ) {
          if (failFirst) {
            failFirst = false;
            return Promise.resolve(
              jsonResponse(
                { error: { code: "internal_error", message: "Likes down", request_id: "lk1" } },
                500
              )
            );
          }
          const page = Number(new URL(url).searchParams.get("page") ?? "1");
          if (likedItems.length === 0) {
            return Promise.resolve(jsonResponse({ items: [], page, page_size: 20, total: 0 }));
          }
          const pageItems = page === 1 ? likedItems.slice(0, 20) : likedPage2;
          return Promise.resolve(
            jsonResponse({ items: pageItems, page, page_size: 20, total: likedItems.length })
          );
        }
        if (url.includes("/me/liked-tracks/t-1") && init?.method === "DELETE") {
          likedIds = likedIds.filter((id) => id !== "t-1");
          likedItems = likedItems.filter((item) => item.track.id !== "t-1");
          return Promise.resolve(new Response(null, { status: 204 }));
        }
        return Promise.resolve(jsonResponse({}));
      })
    );

    renderRoutes(["/liked"], queryClient);

    // Loading -> error -> retry into empty state
    expect(screen.getByLabelText("Loading liked tracks")).toBeInTheDocument();
    expect(await screen.findByRole("alert")).toHaveTextContent("Likes down");

    likedItems = [];
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("No liked tracks yet")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /browse catalog/i })).toHaveAttribute("href", "/");

    // Populate with 21 items and refetch via shared query key
    likedItems = [...likedPage1, ...likedPage2];
    await act(async () => {
      await queryClient.invalidateQueries({ queryKey: libraryQueryKeys.likedTracksRoot });
    });

    expect(await screen.findByText(track1.title)).toBeInTheDocument();
    expect(requestedUrls.some((u) => u.includes("/me/liked-tracks?page=1&page_size=20"))).toBe(true);

    // Play button sets explicit playSource='liked' and queue
    fireEvent.click(screen.getByRole("button", { name: `Play ${track1.title}` }));
    expect(selectCurrentTrack(usePlayerStore.getState())?.id).toBe("t-1");
    expect(usePlayerStore.getState().playbackSource).toBe("liked");
    expect(usePlayerStore.getState().queue).toHaveLength(20);

    // Header Play button also uses playSource='liked'
    fireEvent.click(screen.getByRole("button", { name: "Play liked tracks" }));
    expect(usePlayerStore.getState().playbackSource).toBe("liked");

    // Pagination page 1 -> page 2 -> page 1
    fireEvent.click(screen.getByRole("button", { name: "Next page" }));
    expect(await screen.findByText(track3.title)).toBeInTheDocument();
    expect(requestedUrls.some((u) => u.includes("/me/liked-tracks?page=2&page_size=20"))).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "Previous page" }));
    expect(await screen.findByRole("button", { name: `Unlike ${track1.title}` })).toBeInTheDocument();

    // Unlike triggers invalidation of likedIds + likedTracksRoot and updates list (21 -> 20 items)
    invalidateSpy.mockClear();
    const unlikeBtn = await screen.findByRole("button", { name: `Unlike ${track1.title}` });
    fireEvent.click(unlikeBtn);
    await waitFor(() => {
      const likedList = screen.getByRole("region", { name: /liked tracks list/i });
      expect(within(likedList).queryByText(track1.title)).not.toBeInTheDocument();
    });
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: libraryQueryKeys.likedIds });
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: libraryQueryKeys.likedTracksRoot });
    expect(screen.queryByRole("button", { name: "Next page" })).not.toBeInTheDocument();

    // Logout clears private library cache while preserving public catalog cache
    act(() => {
      clearAuthState(queryClient);
    });
    expect(await screen.findByRole("heading", { name: /sign in/i })).toBeInTheDocument();
    expect(queryClient.getQueryData(libraryQueryKeys.likedTracks(1, 20))).toBeUndefined();
    expect(queryClient.getQueryData(libraryQueryKeys.likedIds)).toBeUndefined();
    expect(queryClient.getQueryData(["catalog", "home"])).toEqual({
      featured_albums: [],
      recent_tracks: [track1],
      genres: [],
    });
  });

  it("renders RecentlyPlayedPage ordering, timestamps, pagination, playSource='recently_played', invalidation, and account isolation", async () => {
    const queryClient = createQueryClient(userA);
    queryClient.setQueryData(["catalog", "home"], { featured_albums: [], recent_tracks: [track2], genres: [] });

    let failFirst = true;
    let currentUserId = userA.id;
    let historyItems: RecentlyPlayedItem[] = [];
    const basePage1: RecentlyPlayedItem[] = Array.from({ length: 20 }, (_, i) => ({
      track: makeTrack(`rp-${i + 1}`, i === 0 ? track2.title : i === 1 ? track1.title : `History ${i + 1}`),
      played_at: `2026-12-22T0${i < 10 ? 9 - i : 0}:00:00Z`,
      played_ms: 45_000,
      source: "home",
    }));
    const basePage2: RecentlyPlayedItem[] = [
      {
        track: track3,
        played_at: "2026-12-20T12:00:00Z",
        played_ms: 35_000,
        source: "search",
      },
    ];

    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL) => {
        const url = String(input);
        if (url.endsWith("/me/liked-tracks/ids")) {
          return Promise.resolve(jsonResponse({ track_ids: [] }));
        }
        if (url.includes("/me/recently-played?")) {
          if (failFirst) {
            failFirst = false;
            return Promise.resolve(
              jsonResponse(
                { error: { code: "internal_error", message: "History down", request_id: "h1" } },
                500
              )
            );
          }
          if (currentUserId === userB.id) {
            return Promise.resolve(
              jsonResponse({
                items: [
                  {
                    track: makeTrack("rp-b1", "User B Exclusive"),
                    played_at: "2026-12-22T10:00:00Z",
                    played_ms: 32_000,
                    source: "album",
                  },
                ],
                page: 1,
                page_size: 20,
                total: 1,
              })
            );
          }
          const page = Number(new URL(url).searchParams.get("page") ?? "1");
          if (historyItems.length === 0) {
            return Promise.resolve(jsonResponse({ items: [], page, page_size: 20, total: 0 }));
          }
          return Promise.resolve(
            jsonResponse({
              items: page === 1 ? historyItems.slice(0, 20) : basePage2,
              page,
              page_size: 20,
              total: historyItems.length,
            })
          );
        }
        return Promise.resolve(jsonResponse({}));
      })
    );

    renderRoutes(["/recently-played"], queryClient);

    // Loading -> error -> retry into empty state
    expect(screen.getByLabelText("Loading recently played tracks")).toBeInTheDocument();
    expect(await screen.findByRole("alert")).toHaveTextContent("History down");

    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByText("No recently played tracks yet")).toBeInTheDocument();

    // Recorded play invalidation updates history in server order with timestamps
    historyItems = [...basePage1, ...basePage2];
    await act(async () => {
      await queryClient.invalidateQueries({ queryKey: libraryQueryKeys.recentlyPlayedRoot });
    });

    expect(await screen.findByText(track2.title)).toBeInTheDocument();
    const listRegion = screen.getByRole("region", { name: /recently played tracks list/i });
    const rowPlayButtons = within(listRegion).getAllByRole("button", { name: /^Play /i });
    expect(rowPlayButtons[0]).toHaveAccessibleName(`Play ${track2.title}`);
    expect(rowPlayButtons[1]).toHaveAccessibleName(`Play ${track1.title}`);
    expect(listRegion.querySelector(`time[datetime="${basePage1[0]!.played_at}"]`)).toBeInTheDocument();

    // Play sets explicit playSource='recently_played'
    fireEvent.click(rowPlayButtons[0]!);
    expect(selectCurrentTrack(usePlayerStore.getState())?.id).toBe("rp-1");
    expect(usePlayerStore.getState().playbackSource).toBe("recently_played");

    // Pagination page 1 -> page 2
    fireEvent.click(screen.getByRole("button", { name: "Next page" }));
    expect(await screen.findByText(track3.title)).toBeInTheDocument();

    // Account switch isolates history and preserves public catalog cache
    act(() => {
      currentUserId = userB.id;
      clearCsrfToken();
      queryClient.setQueryData(authQueryKeys.me, userB);
      purgeLibraryCache(queryClient);
    });
    expect(await screen.findByText("User B Exclusive")).toBeInTheDocument();
    const updatedHistoryList = screen.getByRole("region", {
      name: /recently played tracks list/i,
    });
    expect(within(updatedHistoryList).queryByText(track2.title)).not.toBeInTheDocument();
    expect(queryClient.getQueryData(["catalog", "home"])).toEqual({
      featured_albums: [],
      recent_tracks: [track2],
      genres: [],
    });
  });
});
