import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, fireEvent, render } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { PlayerBar } from "@/features/player/PlayerBar";
import { type AuthUser, authQueryKeys } from "@/shared/api/auth";
import type { TrackSummary } from "@/shared/api/catalog";
import { clearCsrfToken } from "@/shared/api/client";
import { libraryQueryKeys } from "@/shared/api/library";
import type { PlayEventCreatePayload, PlayEventSource } from "@/shared/api/playback";
import { usePlayerStore } from "@/stores/playerStore";

const userA: AuthUser = {
  id: "user-a-uuid",
  email: "a@example.com",
  display_name: "User A",
  role: "listener",
  created_at: "2026-12-20T00:00:00Z",
};

const userB: AuthUser = {
  id: "user-b-uuid",
  email: "b@example.com",
  display_name: "User B",
  role: "listener",
  created_at: "2026-12-20T00:00:00Z",
};

function makeTrack(id: string, title: string, durationMs = 40_000): TrackSummary {
  return {
    id,
    title,
    duration_ms: durationMs,
    track_number: 1,
    disc_number: 1,
    is_explicit: false,
    artwork_url: null,
    album: { id: "album-1", title: "Neon Horizons", cover_url: null },
    artists: [{ id: "artist-1", name: "Mira Solis", credit_role: "primary", artist_order: 0 }],
    genres: [],
  };
}

const track1 = makeTrack("11111111-1111-1111-1111-111111111111", "Track One", 40_000); // threshold 20_000
const track2 = makeTrack("22222222-2222-2222-2222-222222222222", "Track Two", 1_500); // threshold 1_000
const shortTrack = makeTrack("33333333-3333-3333-3333-333333333333", "Short Sting", 800); // threshold 800

function jsonResponse(body: unknown, status = 200, headers?: Record<string, string>): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json", ...headers },
  });
}

function playbackUrlResponse(trackId: string, url: string, ttlMs = 600_000) {
  return jsonResponse({
    track_id: trackId,
    url,
    expires_at: new Date(Date.now() + ttlMs).toISOString(),
    content_type: "audio/mpeg",
    duration_ms: 40_000,
  });
}

function recordedEventResponse(
  payload: PlayEventCreatePayload,
  reason: "recorded" | "deduplicated" | "below_threshold" = "recorded"
) {
  const recorded = reason !== "below_threshold";
  return jsonResponse(
    {
      recorded,
      reason,
      event: recorded
        ? {
            id: "evt-1",
            track_id: payload.track_id,
            idempotency_key: payload.idempotency_key,
            started_at: payload.started_at,
            played_ms: payload.played_ms,
            source: payload.source,
            created_at: new Date().toISOString(),
          }
        : null,
    },
    reason === "recorded" ? 201 : 200
  );
}

function setupAudioMock() {
  const playMock = vi.spyOn(HTMLMediaElement.prototype, "play").mockResolvedValue(undefined);
  const pauseMock = vi.spyOn(HTMLMediaElement.prototype, "pause").mockImplementation(() => {});
  const loadMock = vi.spyOn(HTMLMediaElement.prototype, "load").mockImplementation(() => {});
  return { playMock, pauseMock, loadMock };
}

function createClock() {
  let perfNow = 1_000;
  vi.spyOn(performance, "now").mockImplementation(() => perfNow);
  return {
    now: () => perfNow,
    advance: async (ms: number) => {
      perfNow += ms;
      await vi.advanceTimersByTimeAsync(ms);
    },
  };
}

function renderPlayer(queryClient: QueryClient) {
  const result = render(
    <QueryClientProvider client={queryClient}>
      <PlayerBar />
    </QueryClientProvider>
  );
  const audio = result.container.querySelector("audio") as HTMLAudioElement;
  Object.defineProperty(audio, "duration", { configurable: true, value: 40 });
  return { ...result, audio };
}

async function flushMicrotasks(turns = 6) {
  for (let i = 0; i < turns; i += 1) {
    await Promise.resolve();
  }
}

async function startTrack(
  track: TrackSummary,
  queue: TrackSummary[] | undefined,
  source: PlayEventSource | null | undefined,
  audio: HTMLAudioElement
) {
  await act(async () => {
    usePlayerStore.getState().playTrack(track, queue, source);
    await flushMicrotasks();
  });
  Object.defineProperty(audio, "paused", { configurable: true, value: false });
  act(() => {
    fireEvent.playing(audio);
  });
}

describe("useAudioController playback telemetry", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-12-22T12:00:00.000Z"));
    clearCsrfToken();
    usePlayerStore.getState().reset();
    setupAudioMock();
  });

  afterEach(() => {
    usePlayerStore.getState().reset();
    clearCsrfToken();
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it("accumulates only active playing time, excludes paused/waiting/seeking/error intervals, and uses Slice A threshold", async () => {
    const clock = createClock();
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    queryClient.setQueryData(authQueryKeys.me, userA);

    const eventPayloads: PlayEventCreatePayload[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (url.endsWith("/auth/csrf")) return jsonResponse({ csrf_token: "v1.s.tok" });
        if (url.includes("/playback-url")) {
          return playbackUrlResponse(track1.id, "http://localhost:8000/stream/t1.mp3");
        }
        if (url.endsWith("/playback/events")) {
          const payload = JSON.parse(String(init?.body)) as PlayEventCreatePayload;
          eventPayloads.push(payload);
          return recordedEventResponse(payload, "recorded");
        }
        return jsonResponse({});
      })
    );

    const { audio } = renderPlayer(queryClient);
    await startTrack(track1, [track1, track2], "playlist", audio);

    // Duplicate playing events must not double-count active time.
    act(() => {
      fireEvent.playing(audio);
    });
    await act(async () => {
      await clock.advance(8_000);
    });

    // Pause for 15s (excluded).
    act(() => {
      fireEvent.pause(audio);
    });
    await act(async () => {
      await clock.advance(15_000);
    });

    // Resume playing for 5s -> total active 13s.
    act(() => {
      fireEvent.playing(audio);
    });
    await act(async () => {
      await clock.advance(5_000);
    });

    // Waiting/buffering for 20s (excluded).
    act(() => {
      fireEvent.waiting(audio);
    });
    await act(async () => {
      await clock.advance(20_000);
    });

    // Resume playing for 4s -> total active 17s.
    act(() => {
      fireEvent.playing(audio);
    });
    await act(async () => {
      await clock.advance(4_000);
    });

    // Seeking for 12s (excluded); seeked alone must not restart stopwatch.
    act(() => {
      fireEvent.seeking(audio);
    });
    await act(async () => {
      await clock.advance(6_000);
      fireEvent.seeked(audio);
      await clock.advance(6_000);
    });

    // Still at 17s (< 20s threshold for 40s track) -> no event yet.
    act(() => {
      fireEvent.timeUpdate(audio);
    });
    await act(async () => {
      await flushMicrotasks();
    });
    expect(eventPayloads).toHaveLength(0);

    // Resume for 2_999ms -> 19_999ms (still below threshold by 1ms).
    act(() => {
      fireEvent.playing(audio);
    });
    await act(async () => {
      await clock.advance(2_999);
      fireEvent.timeUpdate(audio);
      await flushMicrotasks();
    });
    expect(eventPayloads).toHaveLength(0);

    // Advance 1ms -> exact 20_000ms threshold; triggers single event.
    await act(async () => {
      await clock.advance(1);
      // Wait past 250ms timeupdate throttle before firing next timeupdate.
      await clock.advance(250);
      fireEvent.timeUpdate(audio);
      await flushMicrotasks();
    });

    expect(eventPayloads).toHaveLength(1);
    expect(eventPayloads[0]).toMatchObject({
      track_id: track1.id,
      played_ms: 20_250,
      source: "playlist",
    });

    // Further timeupdate, pause, and error do not emit duplicates.
    await act(async () => {
      await clock.advance(5_000);
      fireEvent.timeUpdate(audio);
      fireEvent.pause(audio);
      fireEvent.error(audio);
      await flushMicrotasks();
    });
    expect(eventPayloads).toHaveLength(1);

    // Error stops the stopwatch on a fresh short track (< 1000ms threshold = duration_ms).
    await startTrack(shortTrack, [shortTrack], "album", audio);
    await act(async () => {
      await clock.advance(500);
      fireEvent.error(audio);
      await clock.advance(5_000);
      fireEvent.timeUpdate(audio);
      await flushMicrotasks();
    });
    // Still below 800ms because error stopped stopwatch at 500ms.
    expect(eventPayloads).toHaveLength(1);

    // Programmatic isPlaying = false flushes segment even without DOM pause event.
    await startTrack(track2, [track2], "home", audio); // threshold 1_000ms
    await act(async () => {
      await clock.advance(1_000);
      usePlayerStore.setState({ isPlaying: false, playbackStatus: "paused" });
      await flushMicrotasks();
    });
    expect(eventPayloads).toHaveLength(2);
    expect(eventPayloads[1]).toMatchObject({
      track_id: track2.id,
      played_ms: 1_000,
      source: "home",
    });
  });

  it("preserves sessionKey and source across proactive URL refresh and rotates sessionKey on repeatMode=one", async () => {
    const clock = createClock();
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    queryClient.setQueryData(authQueryKeys.me, userA);

    const eventPayloads: PlayEventCreatePayload[] = [];
    let urlCalls = 0;
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (url.endsWith("/auth/csrf")) return jsonResponse({ csrf_token: "v1.s.tok" });
        if (url.includes("/playback-url")) {
          urlCalls += 1;
          return playbackUrlResponse(
            track1.id,
            `http://localhost:8000/stream/t1-${urlCalls}.mp3`,
            60_000 // proactive refresh fires at 45s
          );
        }
        if (url.endsWith("/playback/events")) {
          const payload = JSON.parse(String(init?.body)) as PlayEventCreatePayload;
          eventPayloads.push(payload);
          return recordedEventResponse(payload, "recorded");
        }
        return jsonResponse({});
      })
    );

    const { audio } = renderPlayer(queryClient);
    act(() => {
      usePlayerStore.setState({ repeatMode: "one" });
    });
    await startTrack(track1, [track1], "playlist", audio);

    // Play 12s, then trigger proactive URL refresh at 45s wall time (pause -> refresh -> resume).
    await act(async () => {
      await clock.advance(12_000);
      fireEvent.pause(audio);
      await clock.advance(33_000); // triggers proactive URL refresh timer
      await flushMicrotasks();
    });
    expect(urlCalls).toBe(2);
    expect(eventPayloads).toHaveLength(0);

    // Resume after refresh for 9s -> 21s total active; ends loop 1.
    act(() => {
      fireEvent.playing(audio);
    });
    await act(async () => {
      await clock.advance(9_000);
      fireEvent.ended(audio);
      await flushMicrotasks();
    });

    // Proactive URL refresh preserved sessionKey and accumulated listening time across pause/resume.
    const loop1 = eventPayloads[0]!;
    expect(loop1.source).toBe("playlist");
    expect(loop1.played_ms).toBe(21_000);

    // Loop 2 starts from 0ms with a fresh sessionKey.
    act(() => {
      fireEvent.playing(audio);
    });
    await act(async () => {
      await clock.advance(10_000);
      fireEvent.timeUpdate(audio);
      await flushMicrotasks();
    });
    expect(eventPayloads).toHaveLength(1); // Did NOT inherit loop 1's 21s.

    await act(async () => {
      await clock.advance(10_500);
      fireEvent.ended(audio);
      await flushMicrotasks();
    });
    expect(eventPayloads).toHaveLength(2);
    const loop2 = eventPayloads[1]!;
    expect(loop2.idempotency_key).not.toBe(loop1.idempotency_key);
    expect(loop2.played_ms).toBe(20_500);
    expect(loop2.source).toBe("playlist");
  });

  it("rotates telemetry session on same-track replay (repeat off), source change, and 1-track repeatMode=all wrap without rotating on URL refresh", async () => {
    const clock = createClock();
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    queryClient.setQueryData(authQueryKeys.me, userA);

    const eventPayloads: PlayEventCreatePayload[] = [];
    let urlCalls = 0;
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (url.endsWith("/auth/csrf")) return jsonResponse({ csrf_token: "v1.s.tok" });
        if (url.includes("/playback-url")) {
          urlCalls += 1;
          return playbackUrlResponse(
            track1.id,
            `http://localhost:8000/stream/t1-${urlCalls}.mp3`,
            60_000
          );
        }
        if (url.endsWith("/playback/events")) {
          const payload = JSON.parse(String(init?.body)) as PlayEventCreatePayload;
          eventPayloads.push(payload);
          return recordedEventResponse(payload, "recorded");
        }
        return jsonResponse({});
      })
    );

    const { audio } = renderPlayer(queryClient);

    // 1. Track ends with repeatMode=off, then same track is played again from the same view.
    await startTrack(track1, [track1], "album", audio);
    await act(async () => {
      await clock.advance(20_500);
      fireEvent.ended(audio);
      await flushMicrotasks();
    });
    expect(eventPayloads).toHaveLength(1);
    const firstPlay = eventPayloads[0]!;
    expect(firstPlay.source).toBe("album");
    expect(firstPlay.played_ms).toBe(20_500);

    // Replaying the same track receives a fresh sessionKey and fresh accumulated time.
    await startTrack(track1, [track1], "album", audio);
    await act(async () => {
      await clock.advance(10_000);
      fireEvent.timeUpdate(audio);
      await flushMicrotasks();
    });
    expect(eventPayloads).toHaveLength(1);

    await act(async () => {
      await clock.advance(10_200);
      fireEvent.timeUpdate(audio);
      await flushMicrotasks();
    });
    expect(eventPayloads).toHaveLength(2);
    const secondPlay = eventPayloads[1]!;
    expect(secondPlay.idempotency_key).not.toBe(firstPlay.idempotency_key);
    expect(secondPlay.played_ms).toBe(20_200);
    expect(secondPlay.source).toBe("album");

    // 2. Playing the exact same track again explicitly with a different source rotates session and source.
    await startTrack(track1, [track1], "liked", audio);
    await act(async () => {
      await clock.advance(20_400);
      fireEvent.timeUpdate(audio);
      await flushMicrotasks();
    });
    expect(eventPayloads).toHaveLength(3);
    const thirdPlay = eventPayloads[2]!;
    expect(thirdPlay.idempotency_key).not.toBe(secondPlay.idempotency_key);
    expect(thirdPlay.source).toBe("liked");
    expect(thirdPlay.played_ms).toBe(20_400);

    // 3. One-track queue wrapping under repeatMode=all rotates session for each cycle;
    // proactive URL refresh inside a cycle must NOT rotate that cycle's sessionKey.
    act(() => {
      usePlayerStore.setState({ repeatMode: "all" });
    });
    await startTrack(track1, [track1], "search", audio);
    await act(async () => {
      await clock.advance(10_000);
      fireEvent.pause(audio);
      // Advance 35s (45s total wall time) to trigger proactive URL refresh during cycle 1.
      await clock.advance(35_000);
      await flushMicrotasks();
    });
    const urlCallsAfterRefresh = urlCalls;
    expect(urlCallsAfterRefresh).toBeGreaterThanOrEqual(2);
    expect(eventPayloads).toHaveLength(3); // URL refresh preserved 10s without premature report/rotation.

    act(() => {
      fireEvent.playing(audio);
    });
    await act(async () => {
      await clock.advance(11_000); // 21s total active for cycle 1.
      fireEvent.ended(audio);
      await flushMicrotasks();
    });
    expect(eventPayloads).toHaveLength(4);
    const wrapCycle1 = eventPayloads[3]!;
    expect(wrapCycle1.idempotency_key).not.toBe(thirdPlay.idempotency_key);
    expect(wrapCycle1.source).toBe("search");
    expect(wrapCycle1.played_ms).toBe(21_000);

    // Cycle 2 starts cleanly from 0ms with a new sessionKey and preserves "search".
    act(() => {
      fireEvent.playing(audio);
    });
    await act(async () => {
      await clock.advance(15_000);
      fireEvent.timeUpdate(audio);
      await flushMicrotasks();
    });
    expect(eventPayloads).toHaveLength(4);

    await act(async () => {
      await clock.advance(5_500);
      fireEvent.ended(audio);
      await flushMicrotasks();
    });
    expect(eventPayloads).toHaveLength(5);
    const wrapCycle2 = eventPayloads[4]!;
    expect(wrapCycle2.idempotency_key).not.toBe(wrapCycle1.idempotency_key);
    expect(wrapCycle2.source).toBe("search");
    expect(wrapCycle2.played_ms).toBe(20_500);
  });

  it("coexists for same-user track switches, aborts prev user on logout/switch, blocks stale invalidation, and never carries time across accounts", async () => {
    const clock = createClock();
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const invalidateSpy = vi.spyOn(queryClient, "invalidateQueries");
    queryClient.setQueryData(authQueryKeys.me, userA);

    const pendingEvents: Array<{
      payload: PlayEventCreatePayload;
      signal: AbortSignal;
      resolve: (res: Response) => void;
    }> = [];

    vi.stubGlobal(
      "fetch",
      vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (url.endsWith("/auth/csrf")) return Promise.resolve(jsonResponse({ csrf_token: "v1.s.tok" }));
        if (url.includes("/playback-url")) {
          const trackId = url.split("/tracks/")[1]?.split("/")[0] ?? track1.id;
          return Promise.resolve(playbackUrlResponse(trackId, `http://localhost:8000/stream/${trackId}.mp3`));
        }
        if (url.endsWith("/playback/events")) {
          const payload = JSON.parse(String(init?.body)) as PlayEventCreatePayload;
          return new Promise<Response>((resolve) => {
            pendingEvents.push({
              payload,
              signal: init?.signal as AbortSignal,
              resolve,
            });
          });
        }
        return Promise.resolve(jsonResponse({}));
      })
    );

    const { audio } = renderPlayer(queryClient);

    // Track 1 under User A reaches threshold and stays in flight.
    await startTrack(track1, [track1, track2], "playlist", audio);
    await act(async () => {
      await clock.advance(20_500);
    });

    // Switch to Track 2 under same User A -> finalizes Track 1 without aborting Track 1.
    await startTrack(track2, [track1, track2], "playlist", audio);
    await act(async () => {
      await flushMicrotasks();
    });
    expect(pendingEvents).toHaveLength(1);
    expect(pendingEvents[0]!.payload.track_id).toBe(track1.id);
    expect(pendingEvents[0]!.signal.aborted).toBe(false);

    // Track 2 under same User A also reaches threshold and coexists with Track 1.
    await act(async () => {
      await clock.advance(1_200);
      fireEvent.timeUpdate(audio);
      await flushMicrotasks();
    });
    expect(pendingEvents).toHaveLength(2);
    expect(pendingEvents[0]!.signal.aborted).toBe(false);
    expect(pendingEvents[1]!.signal.aborted).toBe(false);

    // User A switches directly to User B while BOTH Track 1 and Track 2 are pending.
    invalidateSpy.mockClear();
    act(() => {
      queryClient.setQueryData(authQueryKeys.me, userB);
    });
    expect(pendingEvents[0]!.signal.aborted).toBe(true);
    expect(pendingEvents[1]!.signal.aborted).toBe(true);

    // Even if both aborted promises resolve late, neither may invalidate User B's cache.
    await act(async () => {
      pendingEvents[0]!.resolve(recordedEventResponse(pendingEvents[0]!.payload, "recorded"));
      pendingEvents[1]!.resolve(recordedEventResponse(pendingEvents[1]!.payload, "recorded"));
      await flushMicrotasks();
    });
    expect(invalidateSpy).not.toHaveBeenCalled();

    // Verify listening time does NOT carry from User A to User B.
    await startTrack(track1, [track1], "search", audio);
    await act(async () => {
      await clock.advance(15_000); // User B plays 15s (below 20s)
      queryClient.setQueryData(authQueryKeys.me, userA); // switch back to User A
      await clock.advance(10_000); // User A plays 10s (below 20s)
      fireEvent.timeUpdate(audio);
      await flushMicrotasks();
    });
    expect(pendingEvents).toHaveLength(2); // Neither reached 20s independently.

    // Logout aborts User A's pending request and discards accumulated time.
    await act(async () => {
      await clock.advance(10_500); // User A reaches 20.5s
      fireEvent.timeUpdate(audio);
      await flushMicrotasks();
    });
    expect(pendingEvents).toHaveLength(3);
    expect(pendingEvents[2]!.signal.aborted).toBe(false);

    act(() => {
      queryClient.setQueryData(authQueryKeys.me, null);
    });
    expect(pendingEvents[2]!.signal.aborted).toBe(true);
  });

  it("retries network errors and retryable 5xx with frozen payload, respects Retry-After 0..10s, stops when Retry-After > 10s, aborts retry wait immediately, and never retries non-retryable statuses", async () => {
    const clock = createClock();
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const invalidateSpy = vi.spyOn(queryClient, "invalidateQueries");
    queryClient.setQueryData(authQueryKeys.me, userA);

    let mode:
      | { kind: "network-then-dedup" }
      | { kind: "503-retry-after"; retryAfter?: string }
      | { kind: "status"; status: number }
      | { kind: "abort-during-wait" } = { kind: "network-then-dedup" };

    let attempt = 0;
    let seenBodies: string[] = [];
    let seenSignals: AbortSignal[] = [];

    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (url.endsWith("/auth/csrf")) return jsonResponse({ csrf_token: "v1.s.tok" });
        if (url.includes("/playback-url")) {
          const trackId = url.split("/tracks/")[1]?.split("/")[0] ?? track2.id;
          return playbackUrlResponse(trackId, `http://localhost:8000/stream/${trackId}.mp3`);
        }
        if (url.endsWith("/playback/events")) {
          attempt += 1;
          seenBodies.push(String(init?.body));
          seenSignals.push(init?.signal as AbortSignal);

          if (mode.kind === "network-then-dedup") {
            if (attempt <= 2) throw new TypeError("Network down");
            const payload = JSON.parse(String(init?.body)) as PlayEventCreatePayload;
            return recordedEventResponse(payload, "deduplicated");
          }
          if (mode.kind === "503-retry-after") {
            if (attempt === 1) {
              const headers =
                mode.retryAfter !== undefined ? { "Retry-After": mode.retryAfter } : undefined;
              return jsonResponse(
                { error: { code: "playback_service_busy", message: "Busy", request_id: "r1" } },
                503,
                headers
              );
            }
            const payload = JSON.parse(String(init?.body)) as PlayEventCreatePayload;
            return recordedEventResponse(payload, "recorded");
          }
          if (mode.kind === "abort-during-wait") {
            return jsonResponse(
              { error: { code: "internal_error", message: "Boom", request_id: "r2" } },
              500
            );
          }
          return jsonResponse(
            { error: { code: `http_${mode.status}`, message: "Fail", request_id: "r3" } },
            mode.status
          );
        }
        return jsonResponse({});
      })
    );

    const { audio } = renderPlayer(queryClient);

    // 1. Network failure retries twice (3 attempts total) with identical frozen payload;
    // deduplicated (recorded: true) still invalidates recentlyPlayed.
    mode = { kind: "network-then-dedup" };
    attempt = 0;
    seenBodies = [];
    seenSignals = [];
    await startTrack(track2, [track2], "home", audio);
    await act(async () => {
      await clock.advance(1_200);
      fireEvent.timeUpdate(audio);
      await flushMicrotasks();
    });
    expect(attempt).toBe(1);

    await act(async () => {
      await clock.advance(1_000);
      await flushMicrotasks();
    });
    expect(attempt).toBe(2);

    await act(async () => {
      await clock.advance(2_000);
      await flushMicrotasks();
    });
    expect(attempt).toBe(3);
    expect(seenBodies[0]).toBe(seenBodies[1]);
    expect(seenBodies[1]).toBe(seenBodies[2]);
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: libraryQueryKeys.recentlyPlayedRoot });

    // 2a. 503 with Retry-After: 5 waits exactly 5_000ms and retries with the frozen payload.
    invalidateSpy.mockClear();
    mode = { kind: "503-retry-after", retryAfter: "5" };
    attempt = 0;
    seenBodies = [];
    await startTrack(shortTrack, [shortTrack], "album", audio);
    await act(async () => {
      await clock.advance(900);
      fireEvent.timeUpdate(audio);
      await flushMicrotasks();
    });
    expect(attempt).toBe(1);

    await act(async () => {
      await clock.advance(4_999);
      await flushMicrotasks();
    });
    expect(attempt).toBe(1);

    await act(async () => {
      await clock.advance(1);
      await flushMicrotasks();
    });
    expect(attempt).toBe(2);
    expect(seenBodies[0]).toBe(seenBodies[1]);
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: libraryQueryKeys.recentlyPlayedRoot });

    // 2b. 503 with Retry-After: 10 (boundary) waits exactly 10_000ms and retries.
    invalidateSpy.mockClear();
    mode = { kind: "503-retry-after", retryAfter: "10" };
    attempt = 0;
    seenBodies = [];
    const boundaryTrack = makeTrack("track-ra-10", "Boundary 10", 1_000);
    await startTrack(boundaryTrack, [boundaryTrack], "album", audio);
    await act(async () => {
      await clock.advance(1_200);
      fireEvent.timeUpdate(audio);
      await flushMicrotasks();
    });
    expect(attempt).toBe(1);
    await act(async () => {
      await clock.advance(9_999);
      await flushMicrotasks();
    });
    expect(attempt).toBe(1);
    await act(async () => {
      await clock.advance(1);
      await flushMicrotasks();
    });
    expect(attempt).toBe(2);
    expect(seenBodies[0]).toBe(seenBodies[1]);
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: libraryQueryKeys.recentlyPlayedRoot });

    // 2c. 503 with Retry-After: 11 or 30 (> 10s) stops retrying immediately without clamping.
    for (const retryAfter of ["11", "30"]) {
      invalidateSpy.mockClear();
      mode = { kind: "503-retry-after", retryAfter };
      attempt = 0;
      const stopTrack = makeTrack(`track-ra-${retryAfter}`, `Stop ${retryAfter}`, 1_000);
      await startTrack(stopTrack, [stopTrack], "album", audio);
      await act(async () => {
        await clock.advance(1_200);
        fireEvent.timeUpdate(audio);
        await flushMicrotasks();
      });
      await act(async () => {
        await clock.advance(35_000);
        await flushMicrotasks();
      });
      expect(attempt, `Retry-After=${retryAfter} must stop retrying`).toBe(1);
      expect(invalidateSpy).not.toHaveBeenCalled();
    }

    // 2d. 503 without Retry-After or with invalid Retry-After uses default backoff (1s).
    for (const retryAfter of [undefined, "not-a-number"]) {
      invalidateSpy.mockClear();
      mode = { kind: "503-retry-after", retryAfter };
      attempt = 0;
      const fallbackTrack = makeTrack(
        `track-ra-fallback-${retryAfter ?? "missing"}`,
        "Fallback",
        1_000
      );
      await startTrack(fallbackTrack, [fallbackTrack], "album", audio);
      await act(async () => {
        await clock.advance(1_200);
        fireEvent.timeUpdate(audio);
        await flushMicrotasks();
      });
      expect(attempt).toBe(1);
      await act(async () => {
        await clock.advance(999);
        await flushMicrotasks();
      });
      expect(attempt).toBe(1);
      await act(async () => {
        await clock.advance(1);
        await flushMicrotasks();
      });
      expect(attempt).toBe(2);
      expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: libraryQueryKeys.recentlyPlayedRoot });
    }

    // 3. Abort during retry backoff interrupts immediately and prevents any further attempt.
    invalidateSpy.mockClear();
    mode = { kind: "abort-during-wait" };
    attempt = 0;
    seenSignals = [];
    await startTrack(track2, [track2], "home", audio);
    await act(async () => {
      await clock.advance(1_200);
      fireEvent.timeUpdate(audio);
      await flushMicrotasks();
    });
    expect(attempt).toBe(1);

    act(() => {
      queryClient.setQueryData(authQueryKeys.me, null);
    });
    expect(seenSignals[0]?.aborted).toBe(true);
    await act(async () => {
      await clock.advance(20_000);
      await flushMicrotasks();
    });
    expect(attempt).toBe(1);
    expect(invalidateSpy).not.toHaveBeenCalled();

    // 4. Non-retryable statuses never retry and never invalidate.
    for (const status of [400, 401, 403, 404, 409, 422, 429]) {
      queryClient.setQueryData(authQueryKeys.me, userA);
      invalidateSpy.mockClear();
      mode = { kind: "status", status };
      attempt = 0;

      // Use a distinct track per status so every iteration starts a fresh play session.
      const nextTrack = makeTrack(`track-status-${status}`, `Track ${status}`, 1_000);
      await startTrack(nextTrack, [nextTrack], "search", audio);
      await act(async () => {
        await clock.advance(1_500);
        fireEvent.timeUpdate(audio);
        await flushMicrotasks();
      });
      await act(async () => {
        await clock.advance(15_000);
        await flushMicrotasks();
      });
      expect(attempt, `status ${status} must not retry`).toBe(1);
      expect(invalidateSpy).not.toHaveBeenCalled();
    }

    // 5. All other retryable 5xx statuses (502, 504) retry up to 3 total attempts.
    for (const status of [502, 504]) {
      mode = { kind: "status", status };
      attempt = 0;
      const nextTrack = makeTrack(`track-retry-${status}`, `Track ${status}`, 1_000);
      await startTrack(nextTrack, [nextTrack], "liked", audio);
      await act(async () => {
        await clock.advance(1_500);
        fireEvent.timeUpdate(audio);
        await flushMicrotasks();
      });
      await act(async () => {
        await clock.advance(1_000);
        await flushMicrotasks();
      });
      await act(async () => {
        await clock.advance(2_000);
        await flushMicrotasks();
      });
      expect(attempt, `status ${status} should attempt 3 times total`).toBe(3);
      await act(async () => {
        await clock.advance(15_000);
        await flushMicrotasks();
      });
      expect(attempt, `status ${status} must stop after 2 retries`).toBe(3);
    }
  });

  it("does not invalidate recentlyPlayed on below_threshold outcome and aborts pending retry wait on unmount", async () => {
    const clock = createClock();
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const invalidateSpy = vi.spyOn(queryClient, "invalidateQueries");
    queryClient.setQueryData(authQueryKeys.me, userA);

    let eventCalls = 0;
    const seenSignals: AbortSignal[] = [];
    let returnBelowThreshold = true;
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        if (url.endsWith("/auth/csrf")) return jsonResponse({ csrf_token: "v1.s.tok" });
        if (url.includes("/playback-url")) {
          const trackId = url.split("/tracks/")[1]?.split("/")[0] ?? track2.id;
          return playbackUrlResponse(trackId, `http://localhost:8000/stream/${trackId}.mp3`);
        }
        if (url.endsWith("/playback/events")) {
          eventCalls += 1;
          seenSignals.push(init?.signal as AbortSignal);
          if (returnBelowThreshold) {
            const payload = JSON.parse(String(init?.body)) as PlayEventCreatePayload;
            return recordedEventResponse(payload, "below_threshold");
          }
          return jsonResponse(
            { error: { code: "internal_error", message: "Retry me", request_id: "r-unmount" } },
            500
          );
        }
        return jsonResponse({});
      })
    );

    const { audio, unmount } = renderPlayer(queryClient);
    await startTrack(track2, [track2], "home", audio);
    await act(async () => {
      await clock.advance(1_200);
      fireEvent.timeUpdate(audio);
      await flushMicrotasks();
    });
    expect(invalidateSpy).not.toHaveBeenCalled();

    returnBelowThreshold = false;
    eventCalls = 0;
    seenSignals.length = 0;
    await startTrack(shortTrack, [shortTrack], "album", audio);
    await act(async () => {
      await clock.advance(900);
      fireEvent.timeUpdate(audio);
      await flushMicrotasks();
    });
    expect(eventCalls).toBe(1);
    expect(seenSignals[0]?.aborted).toBe(false);

    unmount();
    expect(seenSignals[0]?.aborted).toBe(true);
    await act(async () => {
      await clock.advance(20_000);
      await flushMicrotasks();
    });
    expect(eventCalls).toBe(1);
  });
});
