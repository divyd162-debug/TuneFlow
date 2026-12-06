import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useNavigate } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AppShell } from "@/app/AppShell";
import { PlayerBar } from "@/features/player/PlayerBar";
import type { TrackSummary } from "@/shared/api/catalog";
import { usePlayerStore } from "@/stores/playerStore";

const track1: TrackSummary = {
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

const track2: TrackSummary = {
  id: "22222222-2222-2222-2222-222222222222",
  title: "Signal Drift",
  duration_ms: 198_000,
  track_number: 2,
  disc_number: 1,
  is_explicit: false,
  artwork_url: null,
  album: { id: "album-1", title: "Neon Horizons", cover_url: null },
  artists: [{ id: "artist-1", name: "Mira Solis", credit_role: "primary", artist_order: 0 }],
  genres: [],
};

function setupAudioMock() {
  const playMock = vi.spyOn(HTMLMediaElement.prototype, "play").mockResolvedValue(undefined);
  const pauseMock = vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(() => {});
  const loadMock = vi.spyOn(HTMLMediaElement.prototype, "load").mockImplementation(() => {});
  return { playMock, pauseMock, loadMock };
}

describe("PlayerBar & useAudioController", () => {
  beforeEach(() => {
    usePlayerStore.getState().reset();
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it("renders empty state, requests playback URL, plays audio, and handles mute/volume", async () => {
    const { playMock } = setupAudioMock();
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({
        track_id: track1.id,
        url: "http://localhost:8000/api/v1/media/stream?key=demo/glass-skyline.mp3&sig=abc",
        expires_at: new Date(Date.now() + 600_000).toISOString(),
        content_type: "audio/mpeg",
        duration_ms: 214_000,
      }),
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<PlayerBar />);
    expect(screen.getByText(/no track selected/i)).toBeInTheDocument();

    act(() => {
      usePlayerStore.getState().playTrack(track1, [track1, track2]);
    });

    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(
        expect.stringContaining(`/tracks/${track1.id}/playback-url`),
        expect.objectContaining({
          method: "POST",
          body: "{}",
        })
      );
    });
    await waitFor(() => expect(playMock).toHaveBeenCalledTimes(1));

    expect(screen.getByText("Glass Skyline")).toBeInTheDocument();
    expect(screen.getByText("Mira Solis")).toBeInTheDocument();

    // Mute and unmute
    const muteBtn = screen.getByRole("button", { name: /^mute$/i });
    fireEvent.click(muteBtn);
    expect(screen.getByRole("button", { name: /^unmute$/i })).toBeInTheDocument();

    // Volume slider
    const volumeSlider = screen.getByRole("slider", { name: /volume/i });
    fireEvent.change(volumeSlider, { target: { value: "0.4" } });
    expect(usePlayerStore.getState().volume).toBe(0.4);
  });

  it("handles autoplay NotAllowedError by pausing gracefully without error state", async () => {
    setupAudioMock();
    vi.spyOn(HTMLMediaElement.prototype, "play").mockRejectedValue(
      new DOMException("Autoplay blocked", "NotAllowedError")
    );
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({
        ok: true,
        json: async () => ({
          track_id: track1.id,
          url: "http://localhost:8000/api/v1/media/stream?key=demo/a.mp3&sig=1",
          expires_at: new Date(Date.now() + 600_000).toISOString(),
          content_type: "audio/mpeg",
          duration_ms: 214_000,
        }),
      })
    );

    render(<PlayerBar />);
    act(() => {
      usePlayerStore.getState().playTrack(track1);
    });

    await waitFor(() => {
      expect(usePlayerStore.getState().isPlaying).toBe(false);
      expect(usePlayerStore.getState().playbackStatus).toBe("paused");
    });
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("ignores stale playback-url responses during rapid track switching", async () => {
    setupAudioMock();
    let resolveFirst!: (val: unknown) => void;
    const firstPromise = new Promise((res) => {
      resolveFirst = res;
    });

    const fetchMock = vi
      .fn()
      .mockReturnValueOnce(firstPromise)
      .mockResolvedValueOnce({
        ok: true,
        json: async () => ({
          track_id: track2.id,
          url: "http://localhost:8000/api/v1/media/stream?key=demo/track2.mp3&sig=new",
          expires_at: new Date(Date.now() + 600_000).toISOString(),
          content_type: "audio/mpeg",
          duration_ms: 198_000,
        }),
      });
    vi.stubGlobal("fetch", fetchMock);

    render(<PlayerBar />);

    act(() => {
      usePlayerStore.getState().playTrack(track1, [track1, track2]);
    });
    act(() => {
      usePlayerStore.getState().playTrack(track2, [track1, track2]);
    });

    await waitFor(() => {
      expect(usePlayerStore.getState().playbackUrl).toContain("track2.mp3");
    });

    // Now resolve the stale track1 request; it must NOT overwrite track2's URL
    resolveFirst({
      ok: true,
      json: async () => ({
        track_id: track1.id,
        url: "http://localhost:8000/api/v1/media/stream?key=demo/track1.mp3&sig=stale",
        expires_at: new Date(Date.now() + 600_000).toISOString(),
        content_type: "audio/mpeg",
        duration_ms: 214_000,
      }),
    });

    await act(async () => {
      await Promise.resolve();
    });
    expect(usePlayerStore.getState().playbackUrl).toContain("track2.mp3");
  });

  it("applies seek stored before loadedmetadata once metadata loads", async () => {
    setupAudioMock();
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({
        ok: true,
        json: async () => ({
          track_id: track1.id,
          url: "http://localhost:8000/api/v1/media/stream?key=demo/track1.mp3&sig=1",
          expires_at: new Date(Date.now() + 600_000).toISOString(),
          content_type: "audio/mpeg",
          duration_ms: 214_000,
        }),
      })
    );

    const { container } = render(<PlayerBar />);
    const audio = container.querySelector("audio") as HTMLAudioElement;
    Object.defineProperty(audio, "duration", { configurable: true, value: 214 });
    Object.defineProperty(audio, "readyState", { configurable: true, value: 0 });

    act(() => {
      usePlayerStore.getState().playTrack(track1);
    });
    await waitFor(() => expect(usePlayerStore.getState().playbackUrl).toBeTruthy());

    // Seek before metadata loads
    const seekSlider = screen.getByRole("slider", { name: /seek audio position/i });
    fireEvent.change(seekSlider, { target: { value: "55" } });

    // Trigger loadedmetadata
    fireEvent(audio, new Event("loadedmetadata"));
    expect(audio.currentTime).toBe(55);
  });

  it("recovers once on HEAD 403 restoring seek position, and stops on second failure or non-403", async () => {
    setupAudioMock();
    const expiredUrl = "http://localhost:8000/api/v1/media/stream?key=demo/a.mp3&sig=old";
    const freshUrl = "http://localhost:8000/api/v1/media/stream?key=demo/a.mp3&sig=fresh";

    const fetchMock = vi
      .fn()
      // Initial playback-url
      .mockResolvedValueOnce({
        ok: true,
        json: async () => ({
          track_id: track1.id,
          url: expiredUrl,
          expires_at: new Date(Date.now() + 600_000).toISOString(),
          content_type: "audio/mpeg",
          duration_ms: 214_000,
        }),
      })
      // HEAD check returns 403
      .mockResolvedValueOnce({ status: 403 })
      // Refresh playback-url
      .mockResolvedValueOnce({
        ok: true,
        json: async () => ({
          track_id: track1.id,
          url: freshUrl,
          expires_at: new Date(Date.now() + 600_000).toISOString(),
          content_type: "audio/mpeg",
          duration_ms: 214_000,
        }),
      });
    vi.stubGlobal("fetch", fetchMock);

    const { container } = render(<PlayerBar />);
    const audio = container.querySelector("audio") as HTMLAudioElement;
    Object.defineProperty(audio, "duration", { configurable: true, value: 200 });

    act(() => {
      usePlayerStore.getState().playTrack(track1);
    });
    await waitFor(() => expect(usePlayerStore.getState().playbackUrl).toBe(expiredUrl));

    audio.currentTime = 47;
    fireEvent(audio, new Event("error"));

    await waitFor(() => expect(usePlayerStore.getState().playbackUrl).toBe(freshUrl));
    fireEvent(audio, new Event("loadedmetadata"));
    expect(audio.currentTime).toBe(47);

    // Second error in same track load must NOT trigger another refresh (retry limit = 1)
    fireEvent(audio, new Event("error"));
    await waitFor(() => expect(screen.getByRole("alert")).toBeInTheDocument());
    expect(fetchMock).toHaveBeenCalledTimes(3);

    // Retry button resets recovery and requests fresh URL
    fetchMock.mockResolvedValueOnce({
      ok: true,
      json: async () => ({
        track_id: track1.id,
        url: freshUrl,
        expires_at: new Date(Date.now() + 600_000).toISOString(),
        content_type: "audio/mpeg",
        duration_ms: 214_000,
      }),
    });
    fireEvent.click(screen.getByRole("button", { name: /retry/i }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(4));
  });

  it("proactively refreshes URL near expiry on resume without refreshing valid URLs", async () => {
    setupAudioMock();
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({
        track_id: track1.id,
        url: "http://localhost:8000/api/v1/media/stream?key=demo/a.mp3&sig=fresh",
        expires_at: new Date(Date.now() + 600_000).toISOString(),
        content_type: "audio/mpeg",
        duration_ms: 214_000,
      }),
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<PlayerBar />);
    act(() => {
      usePlayerStore.getState().playTrack(track1);
    });
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));

    // Pause and resume while URL is still comfortably valid -> no extra fetch
    act(() => {
      usePlayerStore.getState().pause();
    });
    act(() => {
      usePlayerStore.getState().togglePlay();
    });
    expect(fetchMock).toHaveBeenCalledTimes(1);

    // Pause, expire urlExpiresAt within 15s buffer, and resume -> proactive refresh!
    act(() => {
      usePlayerStore.getState().pause();
      usePlayerStore.getState().setPlaybackUrl(
        "http://localhost:8000/api/v1/media/stream?key=demo/a.mp3&sig=soon",
        Date.now() + 5_000
      );
    });
    act(() => {
      usePlayerStore.getState().togglePlay();
    });
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
  });

  it("removes all 9 audio event listeners on unmount", () => {
    const removeSpy = vi.spyOn(HTMLMediaElement.prototype, "removeEventListener");
    const { unmount } = render(<PlayerBar />);
    unmount();

    const removedEvents = removeSpy.mock.calls.map((call) => call[0]);
    for (const eventName of [
      "loadedmetadata",
      "timeupdate",
      "waiting",
      "playing",
      "pause",
      "ended",
      "seeking",
      "seeked",
      "error",
    ]) {
      expect(removedEvents).toContain(eventName);
    }
  });

  it("keeps the single audio element mounted across SPA route navigation in AppShell", () => {
    function NavTester() {
      const navigate = useNavigate();
      return (
        <div>
          <button type="button" onClick={() => navigate("/album/1")}>
            Go Album
          </button>
          <button type="button" onClick={() => navigate("/artist/1")}>
            Go Artist
          </button>
        </div>
      );
    }

    const { container } = render(
      <MemoryRouter initialEntries={["/"]}>
        <Routes>
          <Route element={<AppShell />}>
            <Route path="/" element={<NavTester />} />
            <Route path="/album/:albumId" element={<NavTester />} />
            <Route path="/artist/:artistId" element={<NavTester />} />
          </Route>
        </Routes>
      </MemoryRouter>
    );

    const initialAudios = container.querySelectorAll("audio");
    expect(initialAudios).toHaveLength(1);
    const audioEl = initialAudios[0];

    fireEvent.click(screen.getByRole("button", { name: /go album/i }));
    expect(container.querySelectorAll("audio")).toHaveLength(1);
    expect(container.querySelector("audio")).toBe(audioEl);

    fireEvent.click(screen.getByRole("button", { name: /go artist/i }));
    expect(container.querySelectorAll("audio")).toHaveLength(1);
    expect(container.querySelector("audio")).toBe(audioEl);
  });

  it("schedules proactive refresh ~15s before expiry during active playback, restores position, and preserves state", async () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-12-06T00:00:00.000Z"));
    const { playMock } = setupAudioMock();

    const firstUrl = "http://localhost:8000/api/v1/media/stream?key=demo/a.mp3&sig=first";
    const refreshedUrl = "http://localhost:8000/api/v1/media/stream?key=demo/a.mp3&sig=refreshed";

    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce({
        ok: true,
        json: async () => ({
          track_id: track1.id,
          url: firstUrl,
          expires_at: new Date(Date.now() + 60_000).toISOString(),
          content_type: "audio/mpeg",
          duration_ms: 214_000,
        }),
      })
      .mockResolvedValueOnce({
        ok: true,
        json: async () => ({
          track_id: track1.id,
          url: refreshedUrl,
          expires_at: new Date(Date.now() + 120_000).toISOString(),
          content_type: "audio/mpeg",
          duration_ms: 214_000,
        }),
      });
    vi.stubGlobal("fetch", fetchMock);

    const { container } = render(<PlayerBar />);
    const audio = container.querySelector("audio") as HTMLAudioElement;
    Object.defineProperty(audio, "duration", { configurable: true, value: 214 });

    act(() => {
      usePlayerStore.getState().setVolume(0.55);
      usePlayerStore.getState().cycleRepeat(); // off -> all
      usePlayerStore.getState().playTrack(track1, [track1, track2]);
      usePlayerStore.getState().toggleShuffle();
    });

    await act(async () => {
      await Promise.resolve();
    });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(playMock).toHaveBeenCalledTimes(1);

    // Advance 44s (still > 15s before 60s expiry) -> must NOT refresh early
    audio.currentTime = 44;
    await act(async () => {
      await vi.advanceTimersByTimeAsync(44_000);
    });
    expect(fetchMock).toHaveBeenCalledTimes(1);

    // Advance 1s to reach 45s (15s before 60s expiry) -> scheduled refresh fires once
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1_000);
    });
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(usePlayerStore.getState().playbackUrl).toBe(refreshedUrl);
    expect(usePlayerStore.getState().isPlaying).toBe(true);
    expect(playMock).toHaveBeenCalledTimes(2);

    // Position is restored on loadedmetadata, and player state is preserved
    fireEvent(audio, new Event("loadedmetadata"));
    expect(audio.currentTime).toBe(44);
    const state = usePlayerStore.getState();
    expect(state.queue).toHaveLength(2);
    expect(state.shuffleEnabled).toBe(true);
    expect(state.repeatMode).toBe("all");
    expect(state.volume).toBe(0.55);
    expect(state.isMuted).toBe(false);
  });

  it("keeps paused state paused when scheduled refresh fires", async () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-12-06T00:00:00.000Z"));
    const { playMock } = setupAudioMock();

    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce({
        ok: true,
        json: async () => ({
          track_id: track1.id,
          url: "http://localhost:8000/api/v1/media/stream?key=demo/a.mp3&sig=v1",
          expires_at: new Date(Date.now() + 60_000).toISOString(),
          content_type: "audio/mpeg",
          duration_ms: 214_000,
        }),
      })
      .mockResolvedValueOnce({
        ok: true,
        json: async () => ({
          track_id: track1.id,
          url: "http://localhost:8000/api/v1/media/stream?key=demo/a.mp3&sig=v2",
          expires_at: new Date(Date.now() + 120_000).toISOString(),
          content_type: "audio/mpeg",
          duration_ms: 214_000,
        }),
      });
    vi.stubGlobal("fetch", fetchMock);

    const { container } = render(<PlayerBar />);
    const audio = container.querySelector("audio") as HTMLAudioElement;
    Object.defineProperty(audio, "duration", { configurable: true, value: 214 });

    act(() => {
      usePlayerStore.getState().playTrack(track1);
    });
    await act(async () => {
      await Promise.resolve();
    });
    expect(playMock).toHaveBeenCalledTimes(1);

    act(() => {
      usePlayerStore.getState().pause();
    });
    audio.currentTime = 19;

    await act(async () => {
      await vi.advanceTimersByTimeAsync(45_000);
    });
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(playMock).toHaveBeenCalledTimes(1); // Must NOT resume while paused
    expect(usePlayerStore.getState().isPlaying).toBe(false);
    expect(usePlayerStore.getState().playbackStatus).toBe("paused");

    fireEvent(audio, new Event("loadedmetadata"));
    expect(audio.currentTime).toBe(19);
  });

  it("ignores stale scheduled refresh responses on rapid track switch and cleans up timers", async () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-12-06T00:00:00.000Z"));
    setupAudioMock();
    const clearTimeoutSpy = vi.spyOn(globalThis, "clearTimeout");

    let resolveStaleRefresh!: (val: unknown) => void;
    const staleRefreshPromise = new Promise((res) => {
      resolveStaleRefresh = res;
    });

    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce({
        ok: true,
        json: async () => ({
          track_id: track1.id,
          url: "http://localhost:8000/api/v1/media/stream?key=demo/t1.mp3&sig=1",
          expires_at: new Date(Date.now() + 60_000).toISOString(),
          content_type: "audio/mpeg",
          duration_ms: 214_000,
        }),
      })
      .mockResolvedValueOnce({
        ok: true,
        json: async () => ({
          track_id: track2.id,
          url: "http://localhost:8000/api/v1/media/stream?key=demo/t2.mp3&sig=2",
          expires_at: new Date(Date.now() + 60_000).toISOString(),
          content_type: "audio/mpeg",
          duration_ms: 198_000,
        }),
      });
    vi.stubGlobal("fetch", fetchMock);

    const { unmount } = render(<PlayerBar />);
    act(() => {
      usePlayerStore.getState().playTrack(track1, [track1, track2]);
    });
    await act(async () => {
      await Promise.resolve();
    });

    // Switch tracks before timer fires -> cancels pending timer via clearTimeout
    act(() => {
      usePlayerStore.getState().playTrack(track2, [track1, track2]);
    });
    await act(async () => {
      await Promise.resolve();
    });
    expect(clearTimeoutSpy).toHaveBeenCalled();

    // Switch back to track1, advance 45s to fire scheduled refresh (leaves staleRefreshPromise pending)
    fetchMock
      .mockResolvedValueOnce({
        ok: true,
        json: async () => ({
          track_id: track1.id,
          url: "http://localhost:8000/api/v1/media/stream?key=demo/t1b.mp3&sig=1b",
          expires_at: new Date(Date.now() + 60_000).toISOString(),
          content_type: "audio/mpeg",
          duration_ms: 214_000,
        }),
      })
      .mockReturnValueOnce(staleRefreshPromise)
      .mockResolvedValueOnce({
        ok: true,
        json: async () => ({
          track_id: track2.id,
          url: "http://localhost:8000/api/v1/media/stream?key=demo/t2b.mp3&sig=2b",
          expires_at: new Date(Date.now() + 60_000).toISOString(),
          content_type: "audio/mpeg",
          duration_ms: 198_000,
        }),
      });

    act(() => {
      usePlayerStore.getState().playTrack(track1, [track1, track2]);
    });
    await act(async () => {
      await Promise.resolve();
    });

    await act(async () => {
      await vi.advanceTimersByTimeAsync(45_000);
    });

    // Switch rapidly to track2 while track1 refresh is in flight -> ignores stale track1 refresh
    act(() => {
      usePlayerStore.getState().playTrack(track2, [track1, track2]);
    });
    await act(async () => {
      await Promise.resolve();
    });
    expect(usePlayerStore.getState().playbackUrl).toContain("t2b.mp3");

    // Resolve stale track1 refresh -> must not overwrite track2
    resolveStaleRefresh({
      ok: true,
      json: async () => ({
        track_id: track1.id,
        url: "http://localhost:8000/api/v1/media/stream?key=demo/t1.mp3&sig=stale",
        expires_at: new Date(Date.now() + 120_000).toISOString(),
        content_type: "audio/mpeg",
        duration_ms: 214_000,
      }),
    });
    await act(async () => {
      await Promise.resolve();
    });
    expect(usePlayerStore.getState().playbackUrl).toContain("t2b.mp3");

    const callsBeforeUnmount = clearTimeoutSpy.mock.calls.length;
    unmount();
    expect(clearTimeoutSpy.mock.calls.length).toBeGreaterThan(callsBeforeUnmount);
  });

  it("displays recoverable error and stops refresh loop if scheduled refresh fails", async () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-12-06T00:00:00.000Z"));
    setupAudioMock();

    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce({
        ok: true,
        json: async () => ({
          track_id: track1.id,
          url: "http://localhost:8000/api/v1/media/stream?key=demo/a.mp3&sig=v1",
          expires_at: new Date(Date.now() + 60_000).toISOString(),
          content_type: "audio/mpeg",
          duration_ms: 214_000,
        }),
      })
      .mockRejectedValueOnce(new Error("Refresh failed"));
    vi.stubGlobal("fetch", fetchMock);

    render(<PlayerBar />);
    act(() => {
      usePlayerStore.getState().playTrack(track1);
    });
    await act(async () => {
      await Promise.resolve();
    });

    await act(async () => {
      await vi.advanceTimersByTimeAsync(45_000);
    });
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(usePlayerStore.getState().playbackStatus).toBe("error");
    expect(screen.getByRole("alert")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /retry/i })).toBeInTheDocument();

    // Advancing more time must NOT trigger repeated refresh loops
    await act(async () => {
      await vi.advanceTimersByTimeAsync(120_000);
    });
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });
});
