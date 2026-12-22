import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation, useNavigate } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AppRoutes } from "@/app/routes";
import { SearchPage } from "@/features/search/SearchPage";
import type { TrackSummary } from "@/shared/api/catalog";
import type { SearchResponse } from "@/shared/api/search";
import { selectCurrentTrack, usePlayerStore } from "@/stores/playerStore";

const sampleTrack: TrackSummary = {
  id: "trk-1",
  title: "Glass Skyline",
  duration_ms: 214_000,
  track_number: 1,
  disc_number: 1,
  is_explicit: false,
  artwork_url: null,
  album: { id: "alb-1", title: "Neon Horizons", cover_url: null },
  artists: [{ id: "art-1", name: "Mira Solis", credit_role: "primary", artist_order: 0 }],
  genres: [{ id: "gen-1", name: "Electronic", slug: "electronic" }],
};

function makeSearchResponse(overrides: Partial<SearchResponse> = {}): SearchResponse {
  return {
    query: "mira",
    type: "all",
    tracks: { items: [sampleTrack], page: 1, page_size: 6, total: 1 },
    albums: {
      items: [
        {
          id: "alb-1",
          title: "Neon Horizons",
          album_type: "album",
          release_date: "2025-03-14",
          cover_url: null,
          artists: [{ id: "art-1", name: "Mira Solis", credit_role: "primary", artist_order: 0 }],
        },
      ],
      page: 1,
      page_size: 6,
      total: 1,
    },
    artists: {
      items: [{ id: "art-1", name: "Mira Solis", image_url: null }],
      page: 1,
      page_size: 6,
      total: 1,
    },
    ...overrides,
  };
}

function LocationProbe() {
  const location = useLocation();
  return <div data-testid="location-probe">{`${location.pathname}${location.search}`}</div>;
}

function HistoryControls() {
  const navigate = useNavigate();
  return (
    <div>
      <button type="button" onClick={() => navigate(-1)}>
        Go Back
      </button>
      <button type="button" onClick={() => navigate(1)}>
        Go Forward
      </button>
    </div>
  );
}

function renderSearch(initialEntries: string[] = ["/search"]) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={initialEntries}>
        <LocationProbe />
        <HistoryControls />
        <Routes>
          <Route path="/search" element={<SearchPage />} />
          <Route path="/album/:albumId" element={<div>Album Route</div>} />
          <Route path="/artist/:artistId" element={<div>Artist Route</div>} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>
  );
}

describe("SearchPage", () => {
  beforeEach(() => {
    usePlayerStore.getState().reset();
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it("renders initial empty prompt and search input without issuing an API request", () => {
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);

    renderSearch();

    expect(screen.getByRole("heading", { name: "Search" })).toBeInTheDocument();
    expect(screen.getByRole("searchbox", { name: /search tracks, albums, or artists/i })).toBeInTheDocument();
    expect(screen.getByText(/search the catalog/i)).toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("debounces input by 300ms, updates URL, and triggers a single search request", async () => {
    vi.useFakeTimers();
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => makeSearchResponse(),
    });
    vi.stubGlobal("fetch", fetchMock);

    renderSearch();

    const input = screen.getByRole("searchbox");
    fireEvent.change(input, { target: { value: "m" } });
    fireEvent.change(input, { target: { value: "mi" } });
    fireEvent.change(input, { target: { value: "mira" } });

    await act(async () => {
      await vi.advanceTimersByTimeAsync(299);
    });
    expect(fetchMock).not.toHaveBeenCalled();
    expect(screen.getByTestId("location-probe")).toHaveTextContent("/search");

    await act(async () => {
      await vi.advanceTimersByTimeAsync(1);
    });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(String(fetchMock.mock.calls[0]?.[0])).toContain(
      "/search?q=mira&type=all&page=1&page_size=6"
    );
    expect(screen.getByTestId("location-probe")).toHaveTextContent("/search?q=mira&page=1");
  });

  it("renders loading skeleton state while query is pending", () => {
    vi.stubGlobal("fetch", vi.fn().mockReturnValue(new Promise(() => {})));
    renderSearch(["/search?q=mira"]);
    expect(screen.getByLabelText(/searching catalog/i)).toBeInTheDocument();
  });

  it("renders categorized artists, albums, tracks, and handles missing artist artwork", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({
        ok: true,
        json: async () => makeSearchResponse(),
      })
    );

    renderSearch(["/search?q=mira"]);

    expect(await screen.findByRole("heading", { name: "Artists" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "View artist Mira Solis" })).toHaveAttribute(
      "href",
      "/artist/art-1"
    );
    expect(screen.getByRole("heading", { name: "Albums" })).toBeInTheDocument();
    const albumLinks = screen.getAllByRole("link", { name: "Neon Horizons" });
    expect(albumLinks.length).toBeGreaterThanOrEqual(1);
    expect(albumLinks[0]).toHaveAttribute("href", "/album/alb-1");
    expect(screen.getByRole("heading", { name: "Tracks" })).toBeInTheDocument();
    expect(screen.getByText("Glass Skyline")).toBeInTheDocument();
    expect(screen.getByText("3:34")).toBeInTheDocument();
  });

  it("hydrates input, active tab, and page from direct URL navigation", async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      json: async () =>
        makeSearchResponse({
          type: "tracks",
          tracks: { items: [sampleTrack], page: 2, page_size: 20, total: 25 },
          albums: { items: [], page: 1, page_size: 20, total: 0 },
          artists: { items: [], page: 1, page_size: 20, total: 0 },
        }),
    });
    vi.stubGlobal("fetch", fetchMock);

    renderSearch(["/search?q=mira&type=tracks&page=2"]);

    expect(screen.getByRole("searchbox")).toHaveValue("mira");
    expect(screen.getByRole("tab", { name: "Tracks" })).toHaveAttribute("aria-selected", "true");
    await screen.findByText("Glass Skyline");
    expect(String(fetchMock.mock.calls[0]?.[0])).toContain(
      "/search?q=mira&type=tracks&page=2&page_size=20"
    );
    expect(screen.getByText("Page 2 of 2")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /next page/i })).toBeDisabled();
    expect(screen.getByRole("button", { name: /previous page/i })).toBeEnabled();
  });

  it("resets page to 1 when category changes or q changes, and supports View All", async () => {
    vi.useFakeTimers();
    const fetchMock = vi.fn().mockImplementation(async (url: string) => {
      const parsed = new URL(url);
      const q = parsed.searchParams.get("q") ?? "";
      const type = (parsed.searchParams.get("type") ?? "all") as SearchResponse["type"];
      const page = Number(parsed.searchParams.get("page") ?? "1");
      if (type === "all") {
        return {
          ok: true,
          json: async () =>
            makeSearchResponse({
              query: q,
              tracks: { items: [sampleTrack], page: 1, page_size: 6, total: 7 },
            }),
        };
      }
      return {
        ok: true,
        json: async () =>
          makeSearchResponse({
            query: q,
            type,
            tracks: { items: [sampleTrack], page, page_size: 20, total: 25 },
            albums: { items: [makeSearchResponse().albums.items[0]!], page, page_size: 20, total: 1 },
            artists: { items: [], page: 1, page_size: 20, total: 0 },
          }),
      };
    });
    vi.stubGlobal("fetch", fetchMock);

    renderSearch(["/search?q=mira&type=tracks&page=2"]);
    await act(async () => {
      await Promise.resolve();
    });

    // Changing category resets page=1
    fireEvent.click(screen.getByRole("tab", { name: "Albums" }));
    expect(screen.getByTestId("location-probe")).toHaveTextContent(
      "/search?q=mira&type=albums&page=1"
    );

    // Changing q resets page=1 after 300ms debounce
    fireEvent.click(screen.getByRole("tab", { name: "Tracks" }));
    fireEvent.click(screen.getByRole("button", { name: /next page/i }));
    expect(screen.getByTestId("location-probe")).toHaveTextContent(
      "/search?q=mira&type=tracks&page=2"
    );

    fireEvent.change(screen.getByRole("searchbox"), { target: { value: "kaelen" } });
    await act(async () => {
      await vi.advanceTimersByTimeAsync(300);
    });
    expect(screen.getByTestId("location-probe")).toHaveTextContent(
      "/search?q=kaelen&type=tracks&page=1"
    );

    // View All switches from All mode to Tracks mode
    fireEvent.click(screen.getByRole("tab", { name: "All" }));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10);
    });
    const viewAllBtn = screen.getByRole("button", { name: /view all \(7\)/i });
    fireEvent.click(viewAllBtn);
    expect(screen.getByTestId("location-probe")).toHaveTextContent(
      "/search?q=kaelen&type=tracks&page=1"
    );
  });

  it("supports browser Back and Forward history across category and page changes", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({
        ok: true,
        json: async () =>
          makeSearchResponse({
            tracks: { items: [sampleTrack], page: 1, page_size: 20, total: 25 },
          }),
      })
    );

    renderSearch(["/search?q=mira&type=all&page=1"]);
    await screen.findByText("Glass Skyline");

    fireEvent.click(screen.getByRole("tab", { name: "Tracks" }));
    expect(screen.getByTestId("location-probe")).toHaveTextContent(
      "/search?q=mira&type=tracks&page=1"
    );

    const nextBtn = await screen.findByRole("button", { name: /next page/i });
    fireEvent.click(nextBtn);
    expect(screen.getByTestId("location-probe")).toHaveTextContent(
      "/search?q=mira&type=tracks&page=2"
    );

    fireEvent.click(screen.getByRole("button", { name: "Go Back" }));
    expect(screen.getByTestId("location-probe")).toHaveTextContent(
      "/search?q=mira&type=tracks&page=1"
    );

    fireEvent.click(screen.getByRole("button", { name: "Go Forward" }));
    expect(screen.getByTestId("location-probe")).toHaveTextContent(
      "/search?q=mira&type=tracks&page=2"
    );
  });

  it("renders no-results, category-empty, error/retry, and clear-search states", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce({
        ok: false,
        status: 500,
        json: async () => ({
          error: { code: "internal_server_error", message: "Search unavailable", request_id: "r1" },
        }),
      })
      .mockResolvedValue({
        ok: true,
        json: async () =>
          makeSearchResponse({
            query: "zzzz",
            tracks: { items: [], page: 1, page_size: 6, total: 0 },
            albums: { items: [], page: 1, page_size: 6, total: 0 },
            artists: { items: [], page: 1, page_size: 6, total: 0 },
          }),
      });
    vi.stubGlobal("fetch", fetchMock);

    renderSearch(["/search?q=zzzz"]);

    expect(await screen.findByRole("alert")).toHaveTextContent(/search unavailable/i);
    fireEvent.click(screen.getByRole("button", { name: /retry/i }));

    expect(await screen.findByText(/no results found for/i)).toHaveTextContent("zzzz");

    // Category-empty state
    fireEvent.click(screen.getByRole("tab", { name: "Tracks" }));
    expect(await screen.findByText(/no tracks found for/i)).toBeInTheDocument();

    // Clear search returns to initial empty state and removes q from URL
    const clearButtons = screen.getAllByRole("button", { name: /clear search/i });
    fireEvent.click(clearButtons[clearButtons.length - 1]!);
    expect(screen.getByText(/search the catalog/i)).toBeInTheDocument();
    expect(screen.getByRole("searchbox")).toHaveValue("");
    expect(screen.getByTestId("location-probe").textContent).not.toContain("q=");
  });

  it("preserves persistent audio element and playback state across Search -> Album -> Search -> Artist navigation", async () => {
    const playMock = vi.spyOn(HTMLMediaElement.prototype, "play").mockResolvedValue(undefined);
    vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(() => {});
    vi.spyOn(HTMLMediaElement.prototype, "load").mockImplementation(() => {});

    vi.stubGlobal(
      "fetch",
      vi.fn().mockImplementation(async (url: string) => {
        if (url.includes("/search?")) {
          return { ok: true, json: async () => makeSearchResponse() };
        }
        if (url.includes("/playback-url")) {
          return {
            ok: true,
            json: async () => ({
              track_id: sampleTrack.id,
              url: "http://localhost:8000/api/v1/media/stream?key=demo/glass.mp3&sig=ok",
              expires_at: new Date(Date.now() + 600_000).toISOString(),
              content_type: "audio/mpeg",
              duration_ms: 214_000,
            }),
          };
        }
        if (url.includes("/albums/alb-1")) {
          return {
            ok: true,
            json: async () => ({
              id: "alb-1",
              title: "Neon Horizons",
              album_type: "album",
              release_date: "2025-03-14",
              cover_url: null,
              artists: [
                { id: "art-1", name: "Mira Solis", credit_role: "primary", artist_order: 0 },
              ],
              tracks: [sampleTrack],
            }),
          };
        }
        if (url.includes("/artists/art-1")) {
          return {
            ok: true,
            json: async () => ({
              id: "art-1",
              name: "Mira Solis",
              image_url: null,
              bio: "Analog textures",
              albums: [],
              tracks: [sampleTrack],
            }),
          };
        }
        return { ok: true, json: async () => ({ featured_albums: [], recent_tracks: [], genres: [] }) };
      })
    );

    const queryClient = new QueryClient({
      defaultOptions: { queries: { retry: false } },
    });

    render(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter initialEntries={["/search?q=mira"]}>
          <AppRoutes />
        </MemoryRouter>
      </QueryClientProvider>
    );

    // Mobile header Search nav link is present and accessible
    const searchLinks = screen.getAllByRole("link", { name: /^search$/i });
    expect(searchLinks.length).toBeGreaterThanOrEqual(2);

    const audioBefore = document.querySelector("audio");
    expect(audioBefore).not.toBeNull();

    // Play track from Search results
    const playBtn = await screen.findByRole("button", { name: "Play Glass Skyline" });
    fireEvent.click(playBtn);
    await waitFor(() => expect(playMock).toHaveBeenCalled());
    expect(selectCurrentTrack(usePlayerStore.getState())?.id).toBe("trk-1");

    // Navigate to Album page from search result
    fireEvent.click(screen.getAllByRole("link", { name: "Neon Horizons" })[0]!);
    expect(await screen.findByRole("heading", { name: "Neon Horizons" })).toBeInTheDocument();
    expect(document.querySelectorAll("audio")).toHaveLength(1);
    expect(document.querySelector("audio")).toBe(audioBefore);
    expect(selectCurrentTrack(usePlayerStore.getState())?.id).toBe("trk-1");

    // Navigate back to Search via mobile Search nav link, search again, then navigate to Artist page
    fireEvent.click(searchLinks[1]!);
    expect(await screen.findByRole("heading", { name: "Search" })).toBeInTheDocument();
    fireEvent.change(screen.getByRole("searchbox"), { target: { value: "mira" } });
    fireEvent.submit(screen.getByRole("search"));
    const artistCardLink = await screen.findByRole("link", { name: "View artist Mira Solis" });
    fireEvent.click(artistCardLink);
    expect(await screen.findByRole("heading", { name: "Mira Solis" })).toBeInTheDocument();

    expect(document.querySelectorAll("audio")).toHaveLength(1);
    expect(document.querySelector("audio")).toBe(audioBefore);
    expect(usePlayerStore.getState().isPlaying).toBe(true);
  });

  it("cleans up pending debounce timer on unmount without firing fetch", async () => {
    vi.useFakeTimers();
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);

    const { unmount } = renderSearch();
    fireEvent.change(screen.getByRole("searchbox"), { target: { value: "mira" } });

    unmount();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(500);
    });

    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("does not display stale results during category/query changes or after clearing in-flight requests", async () => {
    let resolveFirst!: (val: unknown) => void;
    let resolveSecond!: (val: unknown) => void;

    let searchCallCount = 0;
    const fetchMock = vi.fn((input: RequestInfo | URL) => {
      if (String(input).endsWith("/auth/me")) {
        return Promise.resolve({
          ok: false,
          status: 401,
          json: async () => ({
            error: { code: "unauthenticated", message: "Anonymous", request_id: "auth-1" },
          }),
        });
      }
      searchCallCount += 1;
      if (searchCallCount === 1) {
        return Promise.resolve({
          ok: true,
          json: async () => makeSearchResponse({ query: "mira" }),
        });
      }
      if (searchCallCount === 2) {
        return new Promise((resolve) => {
          resolveFirst = resolve;
        });
      }
      return new Promise((resolve) => {
        resolveSecond = resolve;
      });
    });
    vi.stubGlobal("fetch", fetchMock);

    renderSearch(["/search?q=mira"]);
    expect(await screen.findByText("Glass Skyline")).toBeInTheDocument();

    // Switch to Tracks -> should show loading skeleton instead of stale All-mode results while in-flight
    fireEvent.click(screen.getByRole("tab", { name: "Tracks" }));
    expect(screen.getByLabelText(/searching catalog/i)).toBeInTheDocument();
    expect(screen.queryByText("Glass Skyline")).not.toBeInTheDocument();

    // Clear during in-flight request -> returns to initial prompt and ignores late resolution
    fireEvent.click(screen.getByRole("button", { name: /clear search/i }));
    expect(screen.getByText(/search the catalog/i)).toBeInTheDocument();

    await act(async () => {
      resolveFirst({
        ok: true,
        json: async () => makeSearchResponse({ query: "mira", type: "tracks" }),
      });
      await Promise.resolve();
    });
    expect(screen.getByText(/search the catalog/i)).toBeInTheDocument();

    // Switch back to All, trigger a new query, and verify fresh results render cleanly
    fireEvent.click(screen.getByRole("tab", { name: "All" }));
    fireEvent.change(screen.getByRole("searchbox"), { target: { value: "kaelen" } });
    fireEvent.submit(screen.getByRole("search"));
    expect(screen.getByLabelText(/searching catalog/i)).toBeInTheDocument();

    await act(async () => {
      resolveSecond({
        ok: true,
        json: async () =>
          makeSearchResponse({
            query: "kaelen",
            artists: {
              items: [{ id: "art-2", name: "Kaelen Vance", image_url: null }],
              page: 1,
              page_size: 6,
              total: 1,
            },
            albums: { items: [], page: 1, page_size: 6, total: 0 },
            tracks: { items: [], page: 1, page_size: 6, total: 0 },
          }),
      });
      await Promise.resolve();
    });

    expect(await screen.findByText("Kaelen Vance")).toBeInTheDocument();
    expect(screen.queryByText("Glass Skyline")).not.toBeInTheDocument();
  });

  it("supports keyboard ArrowRight, ArrowLeft, Home, and End navigation across category tabs", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({
        ok: true,
        json: async () => makeSearchResponse(),
      })
    );

    renderSearch(["/search?q=mira"]);
    await screen.findByText("Glass Skyline");

    const allTab = screen.getByRole("tab", { name: "All" });
    const tracksTab = screen.getByRole("tab", { name: "Tracks" });
    const artistsTab = screen.getByRole("tab", { name: "Artists" });

    allTab.focus();
    fireEvent.keyDown(allTab, { key: "ArrowRight" });
    expect(tracksTab).toHaveFocus();
    expect(tracksTab).toHaveAttribute("aria-selected", "true");

    fireEvent.keyDown(tracksTab, { key: "End" });
    expect(artistsTab).toHaveFocus();
    expect(artistsTab).toHaveAttribute("aria-selected", "true");

    fireEvent.keyDown(artistsTab, { key: "ArrowLeft" });
    expect(screen.getByRole("tab", { name: "Albums" })).toHaveFocus();

    fireEvent.keyDown(screen.getByRole("tab", { name: "Albums" }), { key: "Home" });
    expect(allTab).toHaveFocus();
    expect(allTab).toHaveAttribute("aria-selected", "true");
  });
});
