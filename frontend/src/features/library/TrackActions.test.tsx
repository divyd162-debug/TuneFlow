import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { TrackRow } from "@/features/catalog/TrackRow";
import { AddToPlaylistMenu } from "@/features/library/AddToPlaylistMenu";
import { LikeTrackButton } from "@/features/library/LikeTrackButton";
import { type AuthUser, authQueryKeys } from "@/shared/api/auth";
import type { TrackSummary } from "@/shared/api/catalog";
import { clearCsrfToken } from "@/shared/api/client";
import { type PlaylistSummary, libraryQueryKeys, purgeLibraryCache } from "@/shared/api/library";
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
    description: null,
    visibility: "private",
    is_owner: true,
    track_count: index % 5,
    created_at: "2026-12-20T00:00:00Z",
    updated_at: "2026-12-20T00:00:00Z",
    ...overrides,
  };
}

const track1 = makeTrack("11111111-1111-1111-1111-111111111111", "Glass Skyline");
const track2 = makeTrack("22222222-2222-2222-2222-222222222222", "Signal Drift");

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

function renderWithProviders(ui: React.ReactElement, queryClient: QueryClient) {
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter>{ui}</MemoryRouter>
    </QueryClientProvider>
  );
}

describe("Slice C — LikeTrackButton, AddToPlaylistMenu, and TrackRow integration", () => {
  beforeEach(() => {
    clearCsrfToken();
    usePlayerStore.getState().reset();
  });

  afterEach(() => {
    usePlayerStore.getState().reset();
    clearCsrfToken();
    vi.restoreAllMocks();
  });

  it("hides auth-only controls and issues zero /me/* requests during anonymous catalog browsing", async () => {
    const queryClient = createQueryClient(null);
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      void input;
      return jsonResponse({});
    });
    vi.stubGlobal("fetch", fetchMock);

    renderWithProviders(
      <div>
        <TrackRow track={track1} queue={[track1, track2]} playSource="home" />
        <LikeTrackButton trackId={track1.id} trackTitle={track1.title} />
        <AddToPlaylistMenu trackId={track1.id} trackTitle={track1.title} />
      </div>,
      queryClient
    );

    expect(screen.queryByRole("button", { name: /like/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /add .* to playlist/i })).not.toBeInTheDocument();
    expect(
      fetchMock.mock.calls.filter(([u]) => String(u).includes("/me/"))
    ).toHaveLength(0);
  });

  it("shares a single likedIds query across multiple TrackRows, toggles like/unlike, guards rapid clicks, and handles failure without mutating state", async () => {
    const queryClient = createQueryClient(userA);
    let likedIds = [track2.id];
    let likedIdsCalls = 0;
    let putCalls = 0;
    let deleteCalls = 0;
    let resolvePut!: (res: Response) => void;
    let failNextDelete = false;

    const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/auth/csrf")) {
        return Promise.resolve(jsonResponse({ csrf_token: "v1.s.like" }));
      }
      if (url.endsWith("/me/liked-tracks/ids")) {
        likedIdsCalls += 1;
        return Promise.resolve(jsonResponse({ track_ids: [...likedIds] }));
      }
      if (url.includes(`/me/liked-tracks/${track1.id}`) && init?.method === "PUT") {
        putCalls += 1;
        return new Promise<Response>((resolve) => {
          resolvePut = resolve;
        });
      }
      if (url.includes(`/me/liked-tracks/${track2.id}`) && init?.method === "DELETE") {
        deleteCalls += 1;
        if (failNextDelete) {
          return Promise.resolve(
            jsonResponse(
              { error: { code: "internal_error", message: "Like service down", request_id: "r1" } },
              500
            )
          );
        }
        likedIds = likedIds.filter((id) => id !== track2.id);
        return Promise.resolve(new Response(null, { status: 204 }));
      }
      return Promise.resolve(jsonResponse({}));
    });
    vi.stubGlobal("fetch", fetchMock);

    renderWithProviders(
      <div>
        <TrackRow track={track1} queue={[track1, track2]} playSource="album" />
        <TrackRow track={track2} queue={[track1, track2]} playSource="album" />
      </div>,
      queryClient
    );

    const likeTrack1Btn = await screen.findByRole("button", { name: `Like ${track1.title}` });
    const unlikeTrack2Btn = await screen.findByRole("button", { name: `Unlike ${track2.title}` });
    expect(likeTrack1Btn).toHaveAttribute("aria-pressed", "false");
    expect(unlikeTrack2Btn).toHaveAttribute("aria-pressed", "true");
    // Only ONE shared /me/liked-tracks/ids request for multiple TrackRows.
    expect(likedIdsCalls).toBe(1);

    // Rapid repeated clicks in the same tick trigger only ONE PUT request and disable while pending.
    act(() => {
      fireEvent.click(likeTrack1Btn);
      fireEvent.click(likeTrack1Btn);
    });
    await waitFor(() => expect(putCalls).toBe(1));
    expect(likeTrack1Btn).toBeDisabled();
    // Clicking like must NOT trigger playback.
    expect(selectCurrentTrack(usePlayerStore.getState())).toBeNull();

    // Complete PUT and refetch shared likedIds.
    likedIds = [track2.id, track1.id];
    resolvePut(new Response(null, { status: 204 }));
    await waitFor(() =>
      expect(screen.getByRole("button", { name: `Unlike ${track1.title}` })).toHaveAttribute(
        "aria-pressed",
        "true"
      )
    );

    // Failing unlike keeps aria-pressed="true" and surfaces accessible error feedback.
    failNextDelete = true;
    fireEvent.click(unlikeTrack2Btn);
    expect(await screen.findByRole("alert")).toHaveTextContent("Like service down");
    expect(screen.getByRole("button", { name: `Unlike ${track2.title}` })).toHaveAttribute(
      "aria-pressed",
      "true"
    );
    expect(deleteCalls).toBe(1);

    // Retry succeeds and removes track2 from liked state.
    failNextDelete = false;
    fireEvent.click(screen.getByRole("button", { name: `Unlike ${track2.title}` }));
    await waitFor(() =>
      expect(screen.getByRole("button", { name: `Like ${track2.title}` })).toHaveAttribute(
        "aria-pressed",
        "false"
      )
    );
    expect(deleteCalls).toBe(2);
  });

  it("clears like button error and ignores stale completion across session transition", async () => {
    const queryClient = createQueryClient(userA);
    let resolvePut!: (res: Response) => void;
    let likedIdsFetchCount = 0;

    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (url.endsWith("/auth/csrf")) {
          return Promise.resolve(jsonResponse({ csrf_token: "v1.s.tok" }));
        }
        if (url.endsWith("/me/liked-tracks/ids")) {
          likedIdsFetchCount += 1;
          return Promise.resolve(
            jsonResponse({
              track_ids: likedIdsFetchCount === 1 ? [track1.id] : [track2.id],
            })
          );
        }
        if (url.includes(`/me/liked-tracks/${track1.id}`) && init?.method === "DELETE") {
          return new Promise<Response>((resolve) => {
            resolvePut = resolve;
          });
        }
        return Promise.resolve(jsonResponse({}));
      })
    );

    renderWithProviders(
      <LikeTrackButton trackId={track1.id} trackTitle={track1.title} />,
      queryClient
    );

    const unlikeBtn = await screen.findByRole("button", { name: `Unlike ${track1.title}` });
    await waitFor(() => expect(unlikeBtn).not.toBeDisabled());
    fireEvent.click(unlikeBtn);
    await waitFor(() => expect(resolvePut).toBeDefined());

    // Transition to User B before User A's DELETE completes (mirroring auth.ts session transition).
    act(() => {
      clearCsrfToken();
      queryClient.setQueryData(authQueryKeys.me, userB);
      purgeLibraryCache(queryClient);
    });
    resolvePut(
      jsonResponse({ error: { code: "internal_error", message: "Stale User A error", request_id: "r1" } }, 500)
    );

    await waitFor(() => {
      expect(queryClient.getQueryData(libraryQueryKeys.likedIds)).toEqual({
        track_ids: [track2.id],
      });
    });
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: `Like ${track1.title}` })).toHaveAttribute(
      "aria-pressed",
      "false"
    );
  });

  it("lazily loads AddToPlaylistMenu with page_size=50, supports load-more up to 100 items, handles empty/error/409/success, and supports keyboard navigation", async () => {
    const queryClient = createQueryClient(userA);
    const invalidateSpy = vi.spyOn(queryClient, "invalidateQueries");
    const playlistRequests: string[] = [];
    let mode: "loading" | "error" | "empty" | "paginated" = "paginated";
    let addMode: "success" | "conflict" = "success";
    let totalCount = 120;
    let resolveDelayedPage1: ((res: Response) => void) | null = null;
    let failPage2Once = true;

    const allPlaylists = Array.from({ length: 120 }, (_, i) => makePlaylist(i + 1));

    const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/auth/csrf")) {
        return Promise.resolve(jsonResponse({ csrf_token: "v1.s.pl" }));
      }
      if (url.endsWith("/me/liked-tracks/ids")) {
        return Promise.resolve(jsonResponse({ track_ids: [] }));
      }
      if (url.includes("/me/playlists?")) {
        playlistRequests.push(url);
        if (mode === "loading") {
          return new Promise<Response>((resolve) => {
            resolveDelayedPage1 = resolve;
          });
        }
        if (mode === "error") {
          return Promise.resolve(
            jsonResponse(
              { error: { code: "internal_error", message: "Playlists offline", request_id: "p1" } },
              500
            )
          );
        }
        if (mode === "empty") {
          return Promise.resolve(jsonResponse({ items: [], page: 1, page_size: 50, total: 0 }));
        }
        const parsed = new URL(url);
        const page = Number(parsed.searchParams.get("page") ?? "1");
        if (page === 2 && failPage2Once) {
          failPage2Once = false;
          return Promise.resolve(
            jsonResponse(
              { error: { code: "internal_error", message: "Page 2 failed", request_id: "p2" } },
              500
            )
          );
        }
        const start = (page - 1) * 50;
        return Promise.resolve(
          jsonResponse({
            items: allPlaylists.slice(start, start + 50),
            page,
            page_size: 50,
            total: totalCount,
          })
        );
      }
      if (url.includes("/playlists/") && url.endsWith("/tracks") && init?.method === "POST") {
        if (addMode === "conflict") {
          return Promise.resolve(
            jsonResponse(
              {
                error: {
                  code: "playlist_track_exists",
                  message: "Track is already in this playlist",
                  request_id: "c1",
                },
              },
              409
            )
          );
        }
        return Promise.resolve(
          jsonResponse({ track: track1, position: 0, added_at: "2026-12-22T00:00:00Z" }, 201)
        );
      }
      return Promise.resolve(jsonResponse({}));
    });
    vi.stubGlobal("fetch", fetchMock);

    const firstView = renderWithProviders(
      <TrackRow track={track1} queue={[track1]} playSource="playlist" />,
      queryClient
    );

    const trigger = await screen.findByRole("button", { name: `Add ${track1.title} to playlist` });
    // Lazy fetch: zero /me/playlists requests before opening menu.
    expect(playlistRequests).toHaveLength(0);

    // 1. Loading state -> resolved page 1 (50 items) with page_size=50.
    mode = "loading";
    fireEvent.click(trigger);
    expect(screen.getByText(/loading playlists/i)).toBeInTheDocument();
    expect(playlistRequests[0]).toContain("page=1&page_size=50");
    // Opening menu must not play the track.
    expect(selectCurrentTrack(usePlayerStore.getState())).toBeNull();

    mode = "paginated";
    resolveDelayedPage1!(
      jsonResponse({ items: allPlaylists.slice(0, 50), page: 1, page_size: 50, total: totalCount })
    );

    const menu = await screen.findByRole("menu", { name: `Playlists for ${track1.title}` });
    expect(within(menu).getAllByRole("menuitem")).toHaveLength(50);

    // Keyboard navigation: focus starts on first item, ArrowDown/End/Home work, Escape closes and restores focus.
    const menuItems = within(menu).getAllByRole("menuitem");
    await waitFor(() => expect(menuItems[0]).toHaveFocus());
    fireEvent.keyDown(menu, { key: "ArrowDown" });
    expect(menuItems[1]).toHaveFocus();
    fireEvent.keyDown(menu, { key: "End" });
    expect(menuItems[49]).toHaveFocus();
    fireEvent.keyDown(menu, { key: "Home" });
    expect(menuItems[0]).toHaveFocus();
    fireEvent.keyDown(menu, { key: "ArrowUp" });
    expect(menuItems[49]).toHaveFocus();
    fireEvent.keyDown(menu, { key: "Escape" });
    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
    expect(trigger).toHaveFocus();

    // 2. Re-open, load more (page 2 fails once -> retry succeeds -> caps at 100 of 120).
    fireEvent.click(trigger);
    const loadMoreBtn = await screen.findByRole("button", { name: /load more playlists/i });
    fireEvent.click(loadMoreBtn);
    expect(await screen.findByRole("alert")).toHaveTextContent("Page 2 failed");
    fireEvent.click(screen.getByRole("button", { name: /retry/i }));

    await waitFor(() => {
      const refreshedMenu = screen.getByRole("menu");
      expect(within(refreshedMenu).getAllByRole("menuitem")).toHaveLength(100);
    });
    expect(screen.queryByRole("button", { name: /load more playlists/i })).not.toBeInTheDocument();
    expect(screen.getByText(/showing first 100 of 120 playlists/i)).toBeInTheDocument();
    expect(playlistRequests.some((u) => u.includes("page=2&page_size=50"))).toBe(true);

    // 3. 409 conflict feedback (does not falsely report success).
    addMode = "conflict";
    fireEvent.click(screen.getByRole("menuitem", { name: /playlist 1\b/i }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Track is already in this playlist");
    expect(screen.queryByRole("status")).not.toBeInTheDocument();

    // 4. Successful add shows status message and invalidates detail + myPlaylistsRoot.
    addMode = "success";
    invalidateSpy.mockClear();
    fireEvent.click(screen.getByRole("menuitem", { name: /playlist 2\b/i }));
    expect(await screen.findByRole("status")).toHaveTextContent("Added to Playlist 2");
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: libraryQueryKeys.playlistDetail("pl-2") });
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: libraryQueryKeys.myPlaylistsRoot });
    // Selecting a playlist must not trigger playback.
    expect(selectCurrentTrack(usePlayerStore.getState())).toBeNull();

    // 5. Empty and error states (fresh client).
    firstView.unmount();
    const emptyClient = createQueryClient(userA);
    mode = "empty";
    const emptyView = renderWithProviders(
      <AddToPlaylistMenu trackId={track1.id} trackTitle={track1.title} />,
      emptyClient
    );
    fireEvent.click(screen.getByRole("button", { name: `Add ${track1.title} to playlist` }));
    expect(await screen.findByText(/no playlists yet/i)).toBeInTheDocument();
    emptyView.unmount();

    const errorClient = createQueryClient(userA);
    mode = "error";
    renderWithProviders(
      <AddToPlaylistMenu trackId={track1.id} trackTitle={track1.title} />,
      errorClient
    );
    fireEvent.click(screen.getByRole("button", { name: `Add ${track1.title} to playlist` }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Playlists offline");
    mode = "paginated";
    totalCount = 1;
    fireEvent.click(screen.getByRole("button", { name: /retry/i }));
    expect(await screen.findByRole("menuitem", { name: /playlist 1\b/i })).toBeInTheDocument();
  });

  it("closes AddToPlaylistMenu and discards stale feedback on account switch while add is pending", async () => {
    const queryClient = createQueryClient(userA);
    let resolveAdd!: (res: Response) => void;

    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (url.endsWith("/auth/csrf")) return Promise.resolve(jsonResponse({ csrf_token: "v1.s.tok" }));
        if (url.includes("/me/playlists?")) {
          return Promise.resolve(jsonResponse({ items: [makePlaylist(1)], page: 1, page_size: 50, total: 1 }));
        }
        if (url.includes("/playlists/pl-1/tracks") && init?.method === "POST") {
          return new Promise<Response>((resolve) => {
            resolveAdd = resolve;
          });
        }
        return Promise.resolve(jsonResponse({}));
      })
    );

    renderWithProviders(
      <AddToPlaylistMenu trackId={track1.id} trackTitle={track1.title} />,
      queryClient
    );

    fireEvent.click(screen.getByRole("button", { name: `Add ${track1.title} to playlist` }));
    fireEvent.click(await screen.findByRole("menuitem", { name: /playlist 1\b/i }));
    await waitFor(() => expect(resolveAdd).toBeDefined());

    act(() => {
      clearCsrfToken();
      queryClient.setQueryData(authQueryKeys.me, userB);
    });
    resolveAdd(jsonResponse({ track: track1, position: 0, added_at: "2026-12-22T00:00:00Z" }, 201));
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });

    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("preserves explicit playSource and renders custom actions slot in TrackRow", async () => {
    const queryClient = createQueryClient(userA);
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        if (String(input).endsWith("/me/liked-tracks/ids")) {
          return jsonResponse({ track_ids: [] });
        }
        return jsonResponse({});
      })
    );

    renderWithProviders(
      <TrackRow
        track={track1}
        queue={[track1, track2]}
        playSource="search"
        actions={<button type="button">Custom Action</button>}
      />,
      queryClient
    );

    // Wait for initial likedIds query to settle so no stray act warning fires.
    const likeBtn = await screen.findByRole("button", { name: `Like ${track1.title}` });
    await waitFor(() => expect(likeBtn).not.toBeDisabled());
    expect(screen.getByRole("button", { name: "Custom Action" })).toBeInTheDocument();
    act(() => {
      fireEvent.click(screen.getByRole("button", { name: `Play ${track1.title}` }));
    });
    expect(selectCurrentTrack(usePlayerStore.getState())?.id).toBe(track1.id);
    expect(usePlayerStore.getState().playbackSource).toBe("search");
  });
});
