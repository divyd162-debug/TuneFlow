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

function makePlaylistDetail(overrides: Partial<PlaylistDetail> = {}): PlaylistDetail {
  return {
    id: "pl-detail-1",
    owner_id: userA.id,
    owner_display_name: userA.display_name,
    name: "Synth Focus",
    description: "Deep ambient tracks",
    visibility: "public",
    is_owner: false,
    track_count: 3,
    created_at: "2026-12-20T00:00:00Z",
    updated_at: "2026-12-22T00:00:00Z",
    tracks: [
      { track: track1, position: 5, added_at: "2026-12-20T00:00:00Z" },
      { track: track2, position: 42, added_at: "2026-12-21T00:00:00Z" },
      { track: track3, position: 99, added_at: "2026-12-22T00:00:00Z" },
    ],
    ...overrides,
  };
}

describe("Slice E — PlaylistDetailPage and management", () => {
  beforeEach(() => {
    clearCsrfToken();
    usePlayerStore.getState().reset();
  });

  afterEach(() => {
    usePlayerStore.getState().reset();
    clearCsrfToken();
    vi.restoreAllMocks();
  });

  it("allows anonymous visitors to read public playlists without /me/* calls or management controls", async () => {
    const queryClient = createQueryClient(null);
    const detail = makePlaylistDetail({ is_owner: false, visibility: "public" });

    const fetchMock = vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith(`/playlists/${detail.id}`)) {
        return Promise.resolve(jsonResponse(detail));
      }
      return Promise.resolve(jsonResponse({}));
    });
    vi.stubGlobal("fetch", fetchMock);

    renderRoutes([`/playlist/${detail.id}`], queryClient);

    expect(screen.getByLabelText("Loading playlist")).toBeInTheDocument();
    expect(await screen.findByRole("heading", { name: detail.name })).toBeInTheDocument();
    expect(screen.getByText(detail.description!)).toBeInTheDocument();
    expect(screen.getByText(/By User A • 3 tracks/i)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /back to home/i })).toHaveAttribute("href", "/");
    expect(screen.getByText(track1.title)).toBeInTheDocument();
    expect(screen.getByText(track2.title)).toBeInTheDocument();
    expect(screen.getByText(track3.title)).toBeInTheDocument();

    // No owner controls and zero /me/* requests for anonymous public read
    expect(screen.queryByRole("button", { name: /edit details/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /delete playlist/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^move /i })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^remove /i })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /like/i })).not.toBeInTheDocument();
    expect(fetchMock.mock.calls.filter(([u]) => String(u).includes("/me/"))).toHaveLength(0);

    // Header Play starts playlist queue with source="playlist"
    fireEvent.click(screen.getByRole("button", { name: `Play playlist ${detail.name}` }));
    expect(selectCurrentTrack(usePlayerStore.getState())?.id).toBe(track1.id);
    expect(usePlayerStore.getState().playbackSource).toBe("playlist");
    expect(usePlayerStore.getState().queue).toHaveLength(3);
  });

  it("allows authenticated non-owners to read public playlists with Like actions but hides management controls", async () => {
    const queryClient = createQueryClient(userB);
    const detail = makePlaylistDetail({ is_owner: false, visibility: "public" });

    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL) => {
        const url = String(input);
        if (url.endsWith(`/playlists/${detail.id}`)) {
          return Promise.resolve(jsonResponse(detail));
        }
        if (url.endsWith("/me/liked-tracks/ids")) {
          return Promise.resolve(jsonResponse({ track_ids: [track2.id] }));
        }
        return Promise.resolve(jsonResponse({}));
      })
    );

    renderRoutes([`/playlist/${detail.id}`], queryClient);

    expect(await screen.findByRole("heading", { name: detail.name })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /back to library/i })).toHaveAttribute(
      "href",
      "/library"
    );
    expect(await screen.findByRole("button", { name: `Unlike ${track2.title}` })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /edit details/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /delete playlist/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^move /i })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^remove /i })).not.toBeInTheDocument();
  });

  it("handles non-disclosing 404, 403 error, and retryable 500 error cleanly", async () => {
    const queryClient = createQueryClient(null);
    let mode: "404" | "403" | "500" | "ok" = "404";
    const detail = makePlaylistDetail({ visibility: "public", is_owner: false });

    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL) => {
        if (String(input).endsWith(`/playlists/${detail.id}`)) {
          if (mode === "404") {
            return Promise.resolve(
              jsonResponse(
                { error: { code: "playlist_not_found", message: "Playlist not found", request_id: "e1" } },
                404
              )
            );
          }
          if (mode === "403") {
            return Promise.resolve(
              jsonResponse(
                { error: { code: "playlist_forbidden", message: "Forbidden", request_id: "e2" } },
                403
              )
            );
          }
          if (mode === "500") {
            return Promise.resolve(
              jsonResponse(
                { error: { code: "internal_error", message: "Server offline", request_id: "e3" } },
                500
              )
            );
          }
          return Promise.resolve(jsonResponse(detail));
        }
        return Promise.resolve(jsonResponse({}));
      })
    );

    const view404 = renderRoutes([`/playlist/${detail.id}`], queryClient);
    expect(await screen.findByText("Playlist not found")).toBeInTheDocument();
    expect(screen.getByText(/does not exist or is not available/i)).toBeInTheDocument();
    expect(screen.queryByText(detail.name)).not.toBeInTheDocument();
    view404.unmount();

    mode = "403";
    const client403 = createQueryClient(userB);
    const view403 = renderRoutes([`/playlist/${detail.id}`], client403);
    expect(await screen.findByRole("alert")).toHaveTextContent("Access denied");
    view403.unmount();

    mode = "500";
    const client500 = createQueryClient(null);
    renderRoutes([`/playlist/${detail.id}`], client500);
    expect(await screen.findByRole("alert")).toHaveTextContent("Server offline");
    mode = "ok";
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(await screen.findByRole("heading", { name: detail.name })).toBeInTheDocument();
  });

  it("allows owners to edit only changed PATCH fields, clear description with null, handle 403 refetch, and delete via accessible confirmation", async () => {
    const queryClient = createQueryClient(userA);
    const confirmSpy = vi.spyOn(window, "confirm").mockReturnValue(true);
    const invalidateSpy = vi.spyOn(queryClient, "invalidateQueries");
    const patchPayloads: Array<Record<string, unknown>> = [];
    let currentDetail = makePlaylistDetail({ is_owner: true, visibility: "private" });
    let patchMode: "ok" | "403" = "ok";
    let deleteCalled = false;
    let getAfterDeleteCount = 0;

    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (url.endsWith("/auth/csrf")) return Promise.resolve(jsonResponse({ csrf_token: "v1.s.ed" }));
        if (url.endsWith("/me/liked-tracks/ids")) return Promise.resolve(jsonResponse({ track_ids: [] }));
        if (url.includes("/me/playlists?")) {
          return Promise.resolve(jsonResponse({ items: [], page: 1, page_size: 20, total: 0 }));
        }
        if (url.endsWith(`/playlists/${currentDetail.id}`) && init?.method === "PATCH") {
          const parsed = JSON.parse(String(init.body)) as Record<string, unknown>;
          patchPayloads.push(parsed);
          if (patchMode === "403") {
            currentDetail = { ...currentDetail, is_owner: false };
            return Promise.resolve(
              jsonResponse(
                { error: { code: "playlist_forbidden", message: "Not owner", request_id: "p1" } },
                403
              )
            );
          }
          currentDetail = {
            ...currentDetail,
            ...(parsed.name !== undefined ? { name: String(parsed.name) } : {}),
            ...("description" in parsed ? { description: parsed.description as string | null } : {}),
            ...(parsed.visibility !== undefined
              ? { visibility: parsed.visibility as "private" | "public" }
              : {}),
          };
          return Promise.resolve(jsonResponse(currentDetail));
        }
        if (url.endsWith(`/playlists/${currentDetail.id}`) && init?.method === "DELETE") {
          deleteCalled = true;
          return Promise.resolve(new Response(null, { status: 204 }));
        }
        if (url.endsWith(`/playlists/${currentDetail.id}`)) {
          if (deleteCalled) {
            getAfterDeleteCount += 1;
            return Promise.resolve(
              jsonResponse(
                { error: { code: "playlist_not_found", message: "Playlist not found", request_id: "d1" } },
                404
              )
            );
          }
          return Promise.resolve(jsonResponse(currentDetail));
        }
        return Promise.resolve(jsonResponse({}));
      })
    );

    const ownerCrudView = renderRoutes([`/playlist/${currentDetail.id}`], queryClient);
    expect(await screen.findByRole("heading", { name: "Synth Focus" })).toBeInTheDocument();

    // Open Edit form: unchanged Save is disabled (never sends {})
    fireEvent.click(screen.getByRole("button", { name: /edit details/i }));
    const nameInput = screen.getByLabelText(/playlist name/i);
    expect(nameInput).toHaveFocus();
    const saveBtn = screen.getByRole("button", { name: /save changes/i });
    expect(saveBtn).toBeDisabled();

    // Blank name validation
    fireEvent.change(nameInput, { target: { value: "   " } });
    expect(saveBtn).toBeEnabled();
    fireEvent.click(saveBtn);
    expect(await screen.findByRole("alert")).toHaveTextContent("Playlist name is required.");
    expect(patchPayloads).toHaveLength(0);

    // Visibility-only PATCH sends strictly { visibility: "public" }
    fireEvent.change(nameInput, { target: { value: "Synth Focus" } });
    fireEvent.change(screen.getByLabelText(/visibility/i), { target: { value: "public" } });
    fireEvent.click(saveBtn);
    expect(await screen.findByRole("status")).toHaveTextContent("Playlist updated.");
    expect(patchPayloads[0]).toEqual({ visibility: "public" });
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: libraryQueryKeys.myPlaylistsRoot });

    // Clearing description sends strictly { description: null }
    fireEvent.click(screen.getByRole("button", { name: /edit details/i }));
    fireEvent.change(screen.getByLabelText(/description/i), { target: { value: "   " } });
    fireEvent.click(screen.getByRole("button", { name: /save changes/i }));
    expect(await screen.findByRole("status")).toHaveTextContent("Playlist updated.");
    expect(patchPayloads[1]).toEqual({ description: null });
    expect(screen.queryByText("Deep ambient tracks")).not.toBeInTheDocument();

    // Accessible delete confirmation: Escape cancels & restores focus; never calls window.confirm
    const deleteTrigger = screen.getByRole("button", { name: /delete playlist/i });
    fireEvent.click(deleteTrigger);
    const dialog = screen.getByRole("alertdialog");
    expect(within(dialog).getByRole("button", { name: "Cancel" })).toHaveFocus();
    fireEvent.keyDown(dialog, { key: "Escape" });
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(deleteTrigger).toHaveFocus();
    expect(deleteCalled).toBe(false);

    // Confirm delete removes detail cache, invalidates myPlaylistsRoot, and navigates to /library
    invalidateSpy.mockClear();
    fireEvent.click(deleteTrigger);
    fireEvent.click(within(screen.getByRole("alertdialog")).getByRole("button", { name: /confirm delete/i }));
    expect(await screen.findByRole("heading", { name: "Your Library" })).toBeInTheDocument();
    expect(deleteCalled).toBe(true);
    expect(getAfterDeleteCount).toBe(0);
    expect(queryClient.getQueryData(libraryQueryKeys.playlistDetail(currentDetail.id))).toBeUndefined();
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: libraryQueryKeys.myPlaylistsRoot });
    expect(confirmSpy).not.toHaveBeenCalled();

    // 403 PATCH failure preserves explanation at top level after refetch hides owner controls
    ownerCrudView.unmount();
    deleteCalled = false;
    currentDetail = makePlaylistDetail({ id: "pl-perm", is_owner: true, visibility: "public" });
    patchMode = "403";
    const permClient = createQueryClient(userA);
    renderRoutes([`/playlist/${currentDetail.id}`], permClient);
    fireEvent.click(await screen.findByRole("button", { name: /edit details/i }));
    fireEvent.change(screen.getByLabelText(/playlist name/i), { target: { value: "Hijacked" } });
    fireEvent.click(screen.getByRole("button", { name: /save changes/i }));
    await waitFor(() =>
      expect(screen.queryByRole("button", { name: /edit details/i })).not.toBeInTheDocument()
    );
    expect(screen.getByRole("alert")).toHaveTextContent("Not owner");
  });

  it("reorders sparse-position tracks via array indices, refetches on 409 conflict, and removes tracks cleanly", async () => {
    const queryClient = createQueryClient(userA);
    const invalidateSpy = vi.spyOn(queryClient, "invalidateQueries");
    const reorderPayloads: Array<{ track_ids: string[] }> = [];
    let currentDetail = makePlaylistDetail({ is_owner: true, visibility: "private" });
    let failReorderWith409 = false;
    let detailFetchCount = 0;

    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (url.endsWith("/auth/csrf")) return Promise.resolve(jsonResponse({ csrf_token: "v1.s.ord" }));
        if (url.endsWith("/me/liked-tracks/ids")) return Promise.resolve(jsonResponse({ track_ids: [] }));
        if (url.endsWith(`/playlists/${currentDetail.id}/tracks/order`) && init?.method === "PUT") {
          const parsed = JSON.parse(String(init.body)) as { track_ids: string[] };
          reorderPayloads.push(parsed);
          if (failReorderWith409) {
            failReorderWith409 = false;
            return Promise.resolve(
              jsonResponse(
                {
                  error: {
                    code: "playlist_tracks_changed",
                    message: "Playlist membership changed while reordering; please retry",
                    request_id: "o1",
                  },
                },
                409
              )
            );
          }
          const byId = new Map(currentDetail.tracks.map((item) => [item.track.id, item]));
          currentDetail = {
            ...currentDetail,
            tracks: parsed.track_ids.map((id, idx) => ({ ...byId.get(id)!, position: idx })),
          };
          return Promise.resolve(jsonResponse(currentDetail));
        }
        if (
          url.endsWith(`/playlists/${currentDetail.id}/tracks/${track2.id}`) &&
          init?.method === "DELETE"
        ) {
          const remaining = currentDetail.tracks.filter((item) => item.track.id !== track2.id);
          currentDetail = { ...currentDetail, tracks: remaining, track_count: remaining.length };
          return Promise.resolve(new Response(null, { status: 204 }));
        }
        if (url.endsWith(`/playlists/${currentDetail.id}`)) {
          detailFetchCount += 1;
          return Promise.resolve(jsonResponse(currentDetail));
        }
        return Promise.resolve(jsonResponse({}));
      })
    );

    renderRoutes([`/playlist/${currentDetail.id}`], queryClient);
    expect(await screen.findByRole("heading", { name: "Synth Focus" })).toBeInTheDocument();

    // Boundary buttons disabled
    expect(screen.getByRole("button", { name: `Move ${track1.title} up` })).toBeDisabled();
    expect(screen.getByRole("button", { name: `Move ${track3.title} down` })).toBeDisabled();

    // Moving track2 (DB position 42, array index 1) up swaps indices 0 and 1
    fireEvent.click(screen.getByRole("button", { name: `Move ${track2.title} up` }));
    expect(await screen.findByRole("status")).toHaveTextContent("Playlist order updated.");
    expect(reorderPayloads[0]).toEqual({ track_ids: [track2.id, track1.id, track3.id] });
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: libraryQueryKeys.myPlaylistsRoot });

    const trackSection = screen.getByRole("region", { name: "Playlist tracks" });
    const orderedPlayBtns = within(trackSection).getAllByRole("button", { name: /^Play /i });
    expect(orderedPlayBtns[0]).toHaveAccessibleName(`Play ${track2.title}`);
    expect(orderedPlayBtns[1]).toHaveAccessibleName(`Play ${track1.title}`);

    // 409 conflict displays alert and refetches authoritative detail
    const fetchesBefore409 = detailFetchCount;
    failReorderWith409 = true;
    fireEvent.click(screen.getByRole("button", { name: `Move ${track3.title} up` }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/membership changed/i);
    await waitFor(() => expect(detailFetchCount).toBeGreaterThan(fetchesBefore409));

    // Remove track2 invalidates detail + myPlaylistsRoot and does not start playback
    invalidateSpy.mockClear();
    fireEvent.click(screen.getByRole("button", { name: `Remove ${track2.title} from playlist` }));
    expect(await screen.findByRole("status")).toHaveTextContent(`Removed "${track2.title}" from playlist.`);
    expect(within(trackSection).queryByText(track2.title)).not.toBeInTheDocument();
    expect(selectCurrentTrack(usePlayerStore.getState())).toBeNull();
    expect(invalidateSpy).toHaveBeenCalledWith({
      queryKey: libraryQueryKeys.playlistDetail(currentDetail.id),
    });
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: libraryQueryKeys.myPlaylistsRoot });
  });

  it("purges private playlist on logout, refreshes public is_owner on User A -> User B switch, and ignores stale edits", async () => {
    // 1. Private playlist purged immediately on logout
    const privateDetail = makePlaylistDetail({
      id: "pl-private",
      name: "Secret Mix",
      visibility: "private",
      is_owner: true,
    });
    const privateClient = createQueryClient(userA);
    let viewerIsAuthed = true;

    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL) => {
        const url = String(input);
        if (url.endsWith("/me/liked-tracks/ids")) return Promise.resolve(jsonResponse({ track_ids: [] }));
        if (url.endsWith(`/playlists/${privateDetail.id}`)) {
          if (!viewerIsAuthed) {
            return Promise.resolve(
              jsonResponse(
                { error: { code: "playlist_not_found", message: "Playlist not found", request_id: "x1" } },
                404
              )
            );
          }
          return Promise.resolve(jsonResponse(privateDetail));
        }
        return Promise.resolve(jsonResponse({}));
      })
    );

    const privView = renderRoutes([`/playlist/${privateDetail.id}`], privateClient);
    expect(await screen.findByRole("heading", { name: "Secret Mix" })).toBeInTheDocument();

    act(() => {
      viewerIsAuthed = false;
      clearAuthState(privateClient);
    });
    expect(await screen.findByText("Playlist not found")).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Secret Mix" })).not.toBeInTheDocument();
    privView.unmount();

    // 2. Public playlist refreshes is_owner on User A -> User B switch and ignores stale PATCH
    const publicDetail = makePlaylistDetail({
      id: "pl-public",
      name: "Shared Mix",
      visibility: "public",
      is_owner: true,
    });
    const publicClient = createQueryClient(userA);
    let activeUser = userA;
    let resolvePatch!: (res: Response) => void;

    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (url.endsWith("/auth/csrf")) return Promise.resolve(jsonResponse({ csrf_token: "v1.s.sw" }));
        if (url.endsWith("/me/liked-tracks/ids")) return Promise.resolve(jsonResponse({ track_ids: [] }));
        if (url.endsWith(`/playlists/${publicDetail.id}`) && init?.method === "PATCH") {
          return new Promise<Response>((resolve) => {
            resolvePatch = resolve;
          });
        }
        if (url.endsWith(`/playlists/${publicDetail.id}`)) {
          return Promise.resolve(
            jsonResponse({ ...publicDetail, is_owner: activeUser.id === userA.id })
          );
        }
        return Promise.resolve(jsonResponse({}));
      })
    );

    renderRoutes([`/playlist/${publicDetail.id}`], publicClient);
    fireEvent.click(await screen.findByRole("button", { name: /edit details/i }));
    fireEvent.change(screen.getByLabelText(/playlist name/i), { target: { value: "Stale Name" } });
    fireEvent.click(screen.getByRole("button", { name: /save changes/i }));
    await waitFor(() => expect(resolvePatch).toBeDefined());

    act(() => {
      activeUser = userB;
      clearCsrfToken();
      publicClient.setQueryData(authQueryKeys.me, userB);
      purgeLibraryCache(publicClient);
    });

    await waitFor(() =>
      expect(screen.queryByRole("button", { name: /edit details/i })).not.toBeInTheDocument()
    );
    resolvePatch(jsonResponse({ ...publicDetail, name: "Stale Name", is_owner: true }));
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(screen.getByRole("heading", { name: "Shared Mix" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Stale Name" })).not.toBeInTheDocument();
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /delete playlist/i })).not.toBeInTheDocument();
  });

  it("shows delete transition instead of not-found flash, handles DELETE 500 retry and DELETE 403 revocation", async () => {
    // 1. Delete 500 keeps dialog open and re-enables controls -> retry succeeds with status transition
    const deleteDetail = makePlaylistDetail({
      id: "pl-del-retry",
      name: "Retry Delete",
      visibility: "private",
      is_owner: true,
    });
    const client = createQueryClient(userA);
    let deleteAttempt = 0;
    let deleted = false;

    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (url.endsWith("/auth/csrf")) return Promise.resolve(jsonResponse({ csrf_token: "v1.s.dr" }));
        if (url.endsWith("/me/liked-tracks/ids")) return Promise.resolve(jsonResponse({ track_ids: [] }));
        if (url.includes("/me/playlists?")) {
          return Promise.resolve(jsonResponse({ items: [], page: 1, page_size: 20, total: 0 }));
        }
        if (url.endsWith(`/playlists/${deleteDetail.id}`) && init?.method === "DELETE") {
          deleteAttempt += 1;
          if (deleteAttempt === 1) {
            return Promise.resolve(
              jsonResponse(
                { error: { code: "internal_error", message: "Delete failed", request_id: "d500" } },
                500
              )
            );
          }
          deleted = true;
          return Promise.resolve(new Response(null, { status: 204 }));
        }
        if (url.endsWith(`/playlists/${deleteDetail.id}`)) {
          if (deleted) {
            return Promise.resolve(
              jsonResponse(
                { error: { code: "playlist_not_found", message: "Playlist not found", request_id: "d404" } },
                404
              )
            );
          }
          return Promise.resolve(jsonResponse(deleteDetail));
        }
        return Promise.resolve(jsonResponse({}));
      })
    );

    const view1 = renderRoutes([`/playlist/${deleteDetail.id}`], client);
    // Pre-populate library cache so invalidateQueries triggers an active refetch to pause on.
    client.setQueryData(libraryQueryKeys.myPlaylists(1, 20), {
      items: [],
      page: 1,
      page_size: 20,
      total: 0,
    });
    // Wait until playlist renders, then open delete dialog.
    expect(await screen.findByRole("heading", { name: "Retry Delete" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /delete playlist/i }));
    fireEvent.click(within(screen.getByRole("alertdialog")).getByRole("button", { name: /confirm delete/i }));

    // 500 keeps dialog open with error and re-enabled buttons
    expect(await screen.findByRole("alert")).toHaveTextContent("Delete failed");
    const retryConfirm = within(screen.getByRole("alertdialog")).getByRole("button", {
      name: /confirm delete/i,
    });
    expect(retryConfirm).toBeEnabled();
    expect(within(screen.getByRole("alertdialog")).getByRole("button", { name: "Cancel" })).toBeEnabled();

    // Retry succeeds: pause inside invalidateQueries(myPlaylistsRoot) right after removeQueries
    // to deterministically verify the deletion transition renders instead of "Playlist not found".
    let resolveInvalidate!: () => void;
    const origInvalidate = client.invalidateQueries.bind(client);
    const invalidateSpy = vi
      .spyOn(client, "invalidateQueries")
      .mockImplementation((filters, options) => {
        if (
          Array.isArray(filters?.queryKey) &&
          filters.queryKey.join("/") === libraryQueryKeys.myPlaylistsRoot.join("/")
        ) {
          return new Promise<void>((resolve) => {
            resolveInvalidate = () => {
              void origInvalidate(filters, options).then(resolve);
            };
          });
        }
        return origInvalidate(filters, options);
      });

    fireEvent.click(retryConfirm);
    expect(await screen.findByRole("status")).toHaveTextContent(/playlist deleted/i);
    expect(screen.queryByText("Playlist not found")).not.toBeInTheDocument();
    invalidateSpy.mockRestore();
    resolveInvalidate();
    expect(await screen.findByRole("heading", { name: "Your Library" })).toBeInTheDocument();
    view1.unmount();

    // 2. DELETE 403 preserves top-level error after refetch flips is_owner to false
    let detail403 = makePlaylistDetail({
      id: "pl-del-403",
      name: "Shared Revoked",
      visibility: "public",
      is_owner: true,
    });
    const client403 = createQueryClient(userA);
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (url.endsWith("/auth/csrf")) return Promise.resolve(jsonResponse({ csrf_token: "v1.s.d4" }));
        if (url.endsWith("/me/liked-tracks/ids")) return Promise.resolve(jsonResponse({ track_ids: [] }));
        if (url.endsWith(`/playlists/${detail403.id}`) && init?.method === "DELETE") {
          detail403 = { ...detail403, is_owner: false };
          return Promise.resolve(
            jsonResponse(
              { error: { code: "playlist_forbidden", message: "Delete forbidden", request_id: "d403" } },
              403
            )
          );
        }
        if (url.endsWith(`/playlists/${detail403.id}`)) {
          return Promise.resolve(jsonResponse(detail403));
        }
        return Promise.resolve(jsonResponse({}));
      })
    );

    renderRoutes([`/playlist/${detail403.id}`], client403);
    expect(await screen.findByRole("heading", { name: "Shared Revoked" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /delete playlist/i }));
    fireEvent.click(within(screen.getByRole("alertdialog")).getByRole("button", { name: /confirm delete/i }));

    await waitFor(() =>
      expect(screen.queryByRole("button", { name: /delete playlist/i })).not.toBeInTheDocument()
    );
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(screen.getByRole("alert")).toHaveTextContent("Delete forbidden");
  });

  it("handles empty owner playlist, remove failure, reorder mismatch 409, and restores keyboard focus", async () => {
    // 1. Empty owner playlist guidance (no in-page track picker)
    const emptyDetail = makePlaylistDetail({
      id: "pl-empty-owner",
      name: "Empty Mix",
      visibility: "private",
      is_owner: true,
      track_count: 0,
      tracks: [],
    });
    const emptyClient = createQueryClient(userA);
    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL) => {
        if (String(input).endsWith(`/playlists/${emptyDetail.id}`)) {
          return Promise.resolve(jsonResponse(emptyDetail));
        }
        return Promise.resolve(jsonResponse({}));
      })
    );

    const emptyView = renderRoutes([`/playlist/${emptyDetail.id}`], emptyClient);
    expect(await screen.findByText("This playlist is empty")).toBeInTheDocument();
    expect(screen.getByText(/use the add to playlist button/i)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /play playlist/i })).not.toBeInTheDocument();
    emptyView.unmount();

    // 2. Focus management, remove failure, and 409 playlist_tracks_mismatch
    let detail = makePlaylistDetail({
      id: "pl-focus",
      name: "Focus Mix",
      visibility: "private",
      is_owner: true,
    });
    let failRemove = true;
    let failMismatch = true;
    let detailFetches = 0;
    const focusClient = createQueryClient(userA);

    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (url.endsWith("/auth/csrf")) return Promise.resolve(jsonResponse({ csrf_token: "v1.s.fc" }));
        if (url.endsWith("/me/liked-tracks/ids")) return Promise.resolve(jsonResponse({ track_ids: [] }));
        if (url.endsWith(`/playlists/${detail.id}/tracks/order`) && init?.method === "PUT") {
          if (failMismatch) {
            failMismatch = false;
            return Promise.resolve(
              jsonResponse(
                {
                  error: {
                    code: "playlist_tracks_mismatch",
                    message: "Submitted track_ids do not match current playlist tracks",
                    request_id: "m1",
                  },
                },
                409
              )
            );
          }
          const parsed = JSON.parse(String(init.body)) as { track_ids: string[] };
          const byId = new Map(detail.tracks.map((item) => [item.track.id, item]));
          detail = {
            ...detail,
            tracks: parsed.track_ids.map((id, idx) => ({ ...byId.get(id)!, position: idx })),
          };
          return Promise.resolve(jsonResponse(detail));
        }
        if (url.includes(`/playlists/${detail.id}/tracks/`) && init?.method === "DELETE") {
          if (failRemove) {
            failRemove = false;
            return Promise.resolve(
              jsonResponse(
                { error: { code: "internal_error", message: "Remove failed", request_id: "rm1" } },
                500
              )
            );
          }
          const targetTrackId = url.split("/").pop()!;
          const remaining = detail.tracks.filter((item) => item.track.id !== targetTrackId);
          detail = { ...detail, tracks: remaining, track_count: remaining.length };
          return Promise.resolve(new Response(null, { status: 204 }));
        }
        if (url.endsWith(`/playlists/${detail.id}`)) {
          detailFetches += 1;
          return Promise.resolve(jsonResponse(detail));
        }
        return Promise.resolve(jsonResponse({}));
      })
    );

    renderRoutes([`/playlist/${detail.id}`], focusClient);
    expect(await screen.findByRole("heading", { name: "Focus Mix" })).toBeInTheDocument();

    // Reorder 409 playlist_tracks_mismatch displays alert and refetches
    const fetchesBeforeMismatch = detailFetches;
    fireEvent.click(screen.getByRole("button", { name: `Move ${track2.title} up` }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/do not match/i);
    await waitFor(() => expect(detailFetches).toBeGreaterThan(fetchesBeforeMismatch));

    // Boundary move up (index 1 -> index 0) moves focus to Move track2 down (since up becomes disabled)
    fireEvent.click(screen.getByRole("button", { name: `Move ${track2.title} up` }));
    await waitFor(() =>
      expect(screen.getByRole("button", { name: `Move ${track2.title} down` })).toHaveFocus()
    );

    // Boundary move down (track1 at index 1 -> index 2) moves focus to Move track1 up (since down becomes disabled)
    fireEvent.click(screen.getByRole("button", { name: `Move ${track1.title} down` }));
    await waitFor(() =>
      expect(screen.getByRole("button", { name: `Move ${track1.title} up` })).toHaveFocus()
    );

    // Remove failure shows alert and preserves track
    fireEvent.click(screen.getByRole("button", { name: `Remove ${track2.title} from playlist` }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Remove failed");
    expect(screen.getByText(track2.title)).toBeInTheDocument();

    // Order is now [track2, track3, track1]; removing first track focuses next row's Remove button (track3)
    fireEvent.click(screen.getByRole("button", { name: `Remove ${track2.title} from playlist` }));
    await waitFor(() =>
      expect(screen.getByRole("button", { name: `Remove ${track3.title} from playlist` })).toHaveFocus()
    );

    // Removing track3 focuses track1's Remove button
    fireEvent.click(screen.getByRole("button", { name: `Remove ${track3.title} from playlist` }));
    await waitFor(() =>
      expect(screen.getByRole("button", { name: `Remove ${track1.title} from playlist` })).toHaveFocus()
    );

    // Removing the final track focuses the Tracks heading
    fireEvent.click(screen.getByRole("button", { name: `Remove ${track1.title} from playlist` }));
    await waitFor(() =>
      expect(screen.getByRole("heading", { name: "Tracks" })).toHaveFocus()
    );
  });

  it("ignores stale DELETE, remove, and reorder completions across account switches and playlist changes", async () => {
    const playlistA = makePlaylistDetail({
      id: "pl-stale-a",
      name: "Playlist A",
      visibility: "public",
      is_owner: true,
    });
    const playlistB = makePlaylistDetail({
      id: "pl-stale-b",
      name: "Playlist B",
      visibility: "public",
      is_owner: true,
    });
    const client = createQueryClient(userA);
    let activeUser = userA;
    let resolveDelete!: (res: Response) => void;
    let resolveRemove!: (res: Response) => void;
    let resolveReorder!: (res: Response) => void;
    let navFn!: ReturnType<typeof useNavigate>;

    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (url.endsWith("/auth/csrf")) return Promise.resolve(jsonResponse({ csrf_token: "v1.s.st" }));
        if (url.endsWith("/me/liked-tracks/ids")) return Promise.resolve(jsonResponse({ track_ids: [] }));
        if (url.endsWith(`/playlists/${playlistA.id}`) && init?.method === "DELETE") {
          return new Promise<Response>((resolve) => {
            resolveDelete = resolve;
          });
        }
        if (url.includes(`/playlists/${playlistA.id}/tracks/`) && init?.method === "DELETE") {
          return new Promise<Response>((resolve) => {
            resolveRemove = resolve;
          });
        }
        if (url.endsWith(`/playlists/${playlistA.id}/tracks/order`) && init?.method === "PUT") {
          return new Promise<Response>((resolve) => {
            resolveReorder = resolve;
          });
        }
        if (url.endsWith(`/playlists/${playlistA.id}`)) {
          return Promise.resolve(jsonResponse({ ...playlistA, is_owner: activeUser.id === userA.id }));
        }
        if (url.endsWith(`/playlists/${playlistB.id}`)) {
          return Promise.resolve(jsonResponse({ ...playlistB, is_owner: activeUser.id === userA.id }));
        }
        return Promise.resolve(jsonResponse({}));
      })
    );

    const view = renderRoutes([`/playlist/${playlistA.id}`], client, (nav) => {
      navFn = nav;
    });
    expect(await screen.findByRole("heading", { name: "Playlist A" })).toBeInTheDocument();

    // 1. Stale DELETE completion after switching to Playlist B does NOT navigate away
    fireEvent.click(screen.getByRole("button", { name: /delete playlist/i }));
    fireEvent.click(within(screen.getByRole("alertdialog")).getByRole("button", { name: /confirm delete/i }));
    await waitFor(() => expect(resolveDelete).toBeDefined());

    act(() => {
      navFn(`/playlist/${playlistB.id}`);
    });
    expect(await screen.findByRole("heading", { name: "Playlist B" })).toBeInTheDocument();
    resolveDelete(new Response(null, { status: 204 }));
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(screen.getByRole("heading", { name: "Playlist B" })).toBeInTheDocument();
    view.unmount();

    // 2. Stale remove completion across account switch is ignored
    activeUser = userA;
    const removeClient = createQueryClient(userA);
    const removeView = renderRoutes([`/playlist/${playlistA.id}`], removeClient);
    expect(await screen.findByRole("heading", { name: "Playlist A" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: `Remove ${track1.title} from playlist` }));
    await waitFor(() => expect(resolveRemove).toBeDefined());

    act(() => {
      activeUser = userB;
      clearCsrfToken();
      removeClient.setQueryData(authQueryKeys.me, userB);
      purgeLibraryCache(removeClient);
    });
    await waitFor(() =>
      expect(screen.queryByRole("button", { name: /^remove /i })).not.toBeInTheDocument()
    );
    resolveRemove(new Response(null, { status: 204 }));
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(screen.getByText(track1.title)).toBeInTheDocument();
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
    removeView.unmount();

    // 3. Stale reorder completion across account switch is ignored
    activeUser = userA;
    const reorderClient = createQueryClient(userA);
    renderRoutes([`/playlist/${playlistA.id}`], reorderClient);
    expect(await screen.findByRole("heading", { name: "Playlist A" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: `Move ${track2.title} up` }));
    await waitFor(() => expect(resolveReorder).toBeDefined());

    act(() => {
      activeUser = userB;
      clearCsrfToken();
      reorderClient.setQueryData(authQueryKeys.me, userB);
      purgeLibraryCache(reorderClient);
    });
    await waitFor(() =>
      expect(screen.queryByRole("button", { name: /^move /i })).not.toBeInTheDocument()
    );
    resolveReorder(
      jsonResponse({
        ...playlistA,
        tracks: [playlistA.tracks[1]!, playlistA.tracks[0]!, playlistA.tracks[2]!],
        is_owner: true,
      })
    );
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /edit details/i })).not.toBeInTheDocument();
  });
});
