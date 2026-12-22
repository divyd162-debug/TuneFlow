import { useCallback, useContext, useEffect, useRef, useSyncExternalStore } from "react";
import { QueryClientContext } from "@tanstack/react-query";
import { type AuthUser, authQueryKeys } from "@/shared/api/auth";
import type { TrackSummary } from "@/shared/api/catalog";
import { ApiClientError } from "@/shared/api/client";
import { libraryQueryKeys } from "@/shared/api/library";
import {
  type PlayEventCreatePayload,
  type PlayEventSource,
  computePlayThresholdMs,
  recordPlayEvent,
  requestPlaybackUrl,
} from "@/shared/api/playback";
import { selectCurrentTrack, usePlayerStore } from "@/stores/playerStore";

const EXPIRY_BUFFER_MS = 15_000;
const TIMEUPDATE_THROTTLE_MS = 250;
const MAX_TELEMETRY_RETRIES = 2;
const DEFAULT_RETRY_BACKOFF_MS = [1_000, 2_000] as const;
const MAX_RETRY_AFTER_MS = 10_000;
const RETRYABLE_HTTP_STATUSES = new Set([500, 502, 503, 504]);

type PlaySession = {
  userId: string;
  sessionKey: string;
  trackId: string;
  durationMs: number;
  source: PlayEventSource | null;
  startedAtIso: string;
  accumulatedPlayMs: number;
  activeSegmentStartPerfMs: number | null;
  reported: boolean;
};

function createSessionKey(): string {
  if (typeof globalThis.crypto !== "undefined") {
    if (typeof globalThis.crypto.randomUUID === "function") {
      return globalThis.crypto.randomUUID();
    }
    if (typeof globalThis.crypto.getRandomValues === "function") {
      const bytes = new Uint8Array(16);
      globalThis.crypto.getRandomValues(bytes);
      return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
    }
  }
  return `evt_${Date.now().toString(36)}`;
}

function createPlaySession(
  userId: string,
  track: TrackSummary,
  source: PlayEventSource | null,
  audioDurationSeconds?: number
): PlaySession {
  const trackDurationMs =
    Number.isFinite(track.duration_ms) && track.duration_ms > 0
      ? track.duration_ms
      : audioDurationSeconds !== undefined &&
          Number.isFinite(audioDurationSeconds) &&
          audioDurationSeconds > 0
        ? Math.round(audioDurationSeconds * 1000)
        : 0;

  return {
    userId,
    sessionKey: createSessionKey(),
    trackId: track.id,
    durationMs: trackDurationMs,
    source: source ?? "player",
    startedAtIso: "",
    accumulatedPlayMs: 0,
    activeSegmentStartPerfMs: null,
    reported: false,
  };
}

function isAbortError(err: unknown): boolean {
  return err instanceof DOMException && err.name === "AbortError";
}

function isRetryableTelemetryError(err: unknown): boolean {
  if (isAbortError(err)) {
    return false;
  }
  if (err instanceof ApiClientError) {
    return RETRYABLE_HTTP_STATUSES.has(err.status);
  }
  // Transient network errors (e.g., TypeError from fetch) are eligible for bounded retries.
  return true;
}

function getRetryDelayMs(err: unknown, attempt: number): number | null {
  if (
    err instanceof ApiClientError &&
    err.retryAfterSeconds !== undefined &&
    Number.isFinite(err.retryAfterSeconds) &&
    err.retryAfterSeconds >= 0
  ) {
    const delayMs = err.retryAfterSeconds * 1000;
    if (delayMs > MAX_RETRY_AFTER_MS) {
      return null;
    }
    return delayMs;
  }
  return (
    DEFAULT_RETRY_BACKOFF_MS[attempt] ??
    DEFAULT_RETRY_BACKOFF_MS[DEFAULT_RETRY_BACKOFF_MS.length - 1]
  );
}

function sleepWithAbort(delayMs: number, signal: AbortSignal): Promise<boolean> {
  if (signal.aborted) {
    return Promise.resolve(false);
  }
  return new Promise<boolean>((resolve) => {
    const onAbort = () => {
      globalThis.clearTimeout(timer);
      resolve(false);
    };
    const timer = globalThis.setTimeout(() => {
      signal.removeEventListener("abort", onAbort);
      resolve(true);
    }, delayMs);
    signal.addEventListener("abort", onAbort, { once: true });
  });
}

function parseExpiresAt(expiresAtIso: string): number {
  const parsed = Date.parse(expiresAtIso);
  return Number.isFinite(parsed) ? parsed : Date.now() + 600_000;
}

export function useAudioController() {
  const queryClient = useContext(QueryClientContext);
  const queryClientRef = useRef(queryClient);
  queryClientRef.current = queryClient;

  const audioRef = useRef<HTMLAudioElement | null>(null);
  const loadRequestIdRef = useRef(0);
  const abortControllerRef = useRef<AbortController | null>(null);
  const pendingSeekRef = useRef<number | null>(null);
  const lastTimeUpdateRef = useRef(0);
  const recoveryAttemptedRef = useRef(0);
  const isLoadingSrcRef = useRef(false);
  const isRefreshingUrlRef = useRef(false);
  const refreshedForUrlRef = useRef<string | null>(null);
  const refreshTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const loadedTrackIdRef = useRef<string | null>(null);
  const lastHandledPlaybackRequestIdRef = useRef(0);
  const mountedRef = useRef(true);

  const playSessionRef = useRef<PlaySession | null>(null);
  const activeAuthUserIdRef = useRef<string | null>(
    queryClient?.getQueryData<AuthUser | null>(authQueryKeys.me)?.id ?? null
  );
  const telemetryControllersRef = useRef<Map<string, Set<AbortController>>>(new Map());

  const currentTrack = usePlayerStore(selectCurrentTrack);
  const playbackRequestId = usePlayerStore((s) => s.playbackRequestId);
  const isPlaying = usePlayerStore((s) => s.isPlaying);
  const playbackUrl = usePlayerStore((s) => s.playbackUrl);
  const urlExpiresAt = usePlayerStore((s) => s.urlExpiresAt);
  const playbackStatus = usePlayerStore((s) => s.playbackStatus);
  const volume = usePlayerStore((s) => s.volume);
  const isMuted = usePlayerStore((s) => s.isMuted);

  const abortUserTelemetry = useCallback((userId: string) => {
    const controllers = telemetryControllersRef.current.get(userId);
    if (!controllers) {
      return;
    }
    telemetryControllersRef.current.delete(userId);
    for (const controller of controllers) {
      controller.abort();
    }
  }, []);

  const abortAllTelemetry = useCallback(() => {
    const entries = Array.from(telemetryControllersRef.current.values());
    telemetryControllersRef.current.clear();
    for (const controllers of entries) {
      for (const controller of controllers) {
        controller.abort();
      }
    }
  }, []);

  const resolveSessionDurationMs = useCallback((session: PlaySession): number => {
    if (Number.isFinite(session.durationMs) && session.durationMs > 0) {
      return session.durationMs;
    }
    const audio = audioRef.current;
    if (audio && Number.isFinite(audio.duration) && audio.duration > 0) {
      session.durationMs = Math.round(audio.duration * 1000);
      return session.durationMs;
    }
    return 0;
  }, []);

  const flushActiveSegment = useCallback(() => {
    const session = playSessionRef.current;
    if (!session || session.activeSegmentStartPerfMs === null) {
      return;
    }
    const elapsed = performance.now() - session.activeSegmentStartPerfMs;
    session.activeSegmentStartPerfMs = null;
    if (Number.isFinite(elapsed) && elapsed > 0) {
      session.accumulatedPlayMs += elapsed;
    }
  }, []);

  const sampleActiveSegment = useCallback(() => {
    const session = playSessionRef.current;
    if (!session || session.activeSegmentStartPerfMs === null) {
      return;
    }
    const now = performance.now();
    const elapsed = now - session.activeSegmentStartPerfMs;
    session.activeSegmentStartPerfMs = now;
    if (Number.isFinite(elapsed) && elapsed > 0) {
      session.accumulatedPlayMs += elapsed;
    }
  }, []);

  const ensureActiveSessionForTrack = useCallback((track: TrackSummary): PlaySession | null => {
    const userId = activeAuthUserIdRef.current;
    if (!userId) {
      playSessionRef.current = null;
      return null;
    }
    const existing = playSessionRef.current;
    if (existing && existing.userId === userId && existing.trackId === track.id) {
      return existing;
    }
    const nextSession = createPlaySession(
      userId,
      track,
      usePlayerStore.getState().playbackSource,
      audioRef.current?.duration
    );
    playSessionRef.current = nextSession;
    return nextSession;
  }, []);

  const startActiveSegment = useCallback(() => {
    const track = selectCurrentTrack(usePlayerStore.getState());
    if (!track) {
      return;
    }
    const session = ensureActiveSessionForTrack(track);
    if (!session || session.activeSegmentStartPerfMs !== null) {
      return;
    }
    if (!session.startedAtIso) {
      session.startedAtIso = new Date().toISOString();
    }
    session.activeSegmentStartPerfMs = performance.now();
  }, [ensureActiveSessionForTrack]);

  const maybeReportCurrentSession = useCallback(() => {
    const session = playSessionRef.current;
    if (!session || session.reported) {
      return;
    }
    const snapshotUserId = session.userId;
    if (!snapshotUserId || activeAuthUserIdRef.current !== snapshotUserId) {
      return;
    }

    const durationMs = resolveSessionDurationMs(session);
    if (durationMs <= 0) {
      return;
    }
    const thresholdMs = computePlayThresholdMs(durationMs);
    const playedMs = Math.floor(session.accumulatedPlayMs);
    if (playedMs < thresholdMs) {
      return;
    }

    session.reported = true;
    const frozenPayload: PlayEventCreatePayload = Object.freeze({
      track_id: session.trackId,
      idempotency_key: session.sessionKey,
      played_ms: playedMs,
      started_at: session.startedAtIso || new Date().toISOString(),
      source: session.source,
    });

    const controller = new AbortController();
    let userControllers = telemetryControllersRef.current.get(snapshotUserId);
    if (!userControllers) {
      userControllers = new Set();
      telemetryControllersRef.current.set(snapshotUserId, userControllers);
    }
    userControllers.add(controller);

    void (async () => {
      try {
        for (let attempt = 0; attempt <= MAX_TELEMETRY_RETRIES; attempt += 1) {
          if (
            activeAuthUserIdRef.current !== snapshotUserId ||
            controller.signal.aborted
          ) {
            return;
          }

          try {
            const response = await recordPlayEvent(frozenPayload, controller.signal);
            if (
              activeAuthUserIdRef.current === snapshotUserId &&
              !controller.signal.aborted &&
              response.recorded &&
              (response.reason === "recorded" || response.reason === "deduplicated")
            ) {
              const activeQueryClient = queryClientRef.current;
              if (activeQueryClient) {
                void activeQueryClient.invalidateQueries({
                  queryKey: libraryQueryKeys.recentlyPlayedRoot,
                });
              }
            }
            return;
          } catch (err) {
            if (
              controller.signal.aborted ||
              activeAuthUserIdRef.current !== snapshotUserId ||
              isAbortError(err)
            ) {
              return;
            }
            if (attempt >= MAX_TELEMETRY_RETRIES || !isRetryableTelemetryError(err)) {
              return;
            }
            const delayMs = getRetryDelayMs(err, attempt);
            if (delayMs === null) {
              return;
            }
            const shouldContinue = await sleepWithAbort(delayMs, controller.signal);
            if (!shouldContinue) {
              return;
            }
          }
        }
      } finally {
        const setForUser = telemetryControllersRef.current.get(snapshotUserId);
        if (setForUser) {
          setForUser.delete(controller);
          if (setForUser.size === 0) {
            telemetryControllersRef.current.delete(snapshotUserId);
          }
        }
      }
    })();
  }, [resolveSessionDurationMs]);

  const handleAuthUserChange = useCallback(
    (nextUserId: string | null) => {
      const prevUserId = activeAuthUserIdRef.current;
      if (prevUserId === nextUserId) {
        return;
      }

      if (prevUserId !== null) {
        abortUserTelemetry(prevUserId);
      }

      activeAuthUserIdRef.current = nextUserId;
      playSessionRef.current = null;

      if (!nextUserId) {
        return;
      }

      const state = usePlayerStore.getState();
      const activeTrack = selectCurrentTrack(state);
      if (!activeTrack) {
        return;
      }

      const nextSession = createPlaySession(
        nextUserId,
        activeTrack,
        state.playbackSource,
        audioRef.current?.duration
      );
      playSessionRef.current = nextSession;

      const audio = audioRef.current;
      if (
        audio &&
        state.isPlaying &&
        state.playbackStatus === "playing" &&
        !audio.paused &&
        !audio.ended &&
        !audio.error
      ) {
        nextSession.startedAtIso = new Date().toISOString();
        nextSession.activeSegmentStartPerfMs = performance.now();
      }
    },
    [abortUserTelemetry]
  );

  const subscribeToAuthUserId = useCallback(
    (onStoreChange: () => void) => {
      if (!queryClient) {
        return () => {};
      }
      return queryClient.getQueryCache().subscribe((event) => {
        const key = event.query.queryKey;
        if (
          Array.isArray(key) &&
          key.length === authQueryKeys.me.length &&
          key[0] === authQueryKeys.me[0] &&
          key[1] === authQueryKeys.me[1]
        ) {
          const nextUser = queryClient.getQueryData<AuthUser | null>(authQueryKeys.me);
          handleAuthUserChange(nextUser?.id ?? null);
          onStoreChange();
        }
      });
    },
    [queryClient, handleAuthUserChange]
  );

  const getAuthUserIdSnapshot = useCallback((): string | null => {
    if (!queryClient) {
      return null;
    }
    const user = queryClient.getQueryData<AuthUser | null>(authQueryKeys.me);
    return user?.id ?? null;
  }, [queryClient]);

  const authUserId = useSyncExternalStore(
    subscribeToAuthUserId,
    getAuthUserIdSnapshot,
    () => null
  );

  useEffect(() => {
    handleAuthUserChange(authUserId);
  }, [authUserId, handleAuthUserChange]);

  const clearRefreshTimer = useCallback(() => {
    if (refreshTimerRef.current !== null) {
      globalThis.clearTimeout(refreshTimerRef.current);
      refreshTimerRef.current = null;
    }
  }, []);

  const safePlay = useCallback(async (audio: HTMLAudioElement) => {
    try {
      await audio.play();
    } catch (err) {
      if (err instanceof DOMException && err.name === "NotAllowedError") {
        usePlayerStore.getState().pause();
        return;
      }
      if (err instanceof DOMException && err.name === "AbortError") {
        return;
      }
      // If the media element has an active error, handleError() owns HEAD 403 recovery
      // vs setting the final error state; do not clobber isPlaying prematurely.
      if (audio.error) {
        return;
      }
      usePlayerStore
        .getState()
        .setPlaybackStatus("error", "Unable to start audio playback.");
    }
  }, []);

  const loadTrackUrl = useCallback(
    async (trackId: string, preserveSeekSeconds: number | null = null) => {
      const audio = audioRef.current;
      if (!audio) return;

      loadRequestIdRef.current += 1;
      const requestId = loadRequestIdRef.current;

      abortControllerRef.current?.abort();
      const controller = new AbortController();
      abortControllerRef.current = controller;

      if (preserveSeekSeconds !== null) {
        flushActiveSegment();
        pendingSeekRef.current = preserveSeekSeconds;
      }

      usePlayerStore.getState().setPlaybackStatus("loading", null);

      try {
        const res = await requestPlaybackUrl(trackId, controller.signal);
        if (!mountedRef.current || loadRequestIdRef.current !== requestId) {
          return;
        }

        const expiresAtMs = parseExpiresAt(res.expires_at);
        isLoadingSrcRef.current = true;
        audio.src = res.url;
        if (typeof audio.load === "function") {
          audio.load();
        }
        isLoadingSrcRef.current = false;

        // Setting playbackUrl triggers the play/pause effect to call safePlay(audio) if playing.
        usePlayerStore.getState().setPlaybackUrl(res.url, expiresAtMs);
        if (!usePlayerStore.getState().isPlaying) {
          usePlayerStore.getState().setPlaybackStatus("paused", null);
        }
      } catch (err) {
        isLoadingSrcRef.current = false;
        if (err instanceof DOMException && err.name === "AbortError") {
          return;
        }
        if (!mountedRef.current || loadRequestIdRef.current !== requestId) {
          return;
        }
        const message =
          err instanceof Error ? err.message : "Failed to load playback URL.";
        usePlayerStore.getState().setPlaybackStatus("error", message);
      }
    },
    [flushActiveSegment]
  );

  // Track selection / URL loading
  useEffect(() => {
    if (!currentTrack) {
      flushActiveSegment();
      maybeReportCurrentSession();
      playSessionRef.current = null;
      lastHandledPlaybackRequestIdRef.current = playbackRequestId;
      clearRefreshTimer();
      loadedTrackIdRef.current = null;
      pendingSeekRef.current = null;
      recoveryAttemptedRef.current = 0;
      refreshedForUrlRef.current = null;
      isRefreshingUrlRef.current = false;
      abortControllerRef.current?.abort();
      const audio = audioRef.current;
      if (audio && audio.getAttribute("src")) {
        isLoadingSrcRef.current = true;
        audio.pause();
        audio.removeAttribute("src");
        if (typeof audio.load === "function") {
          audio.load();
        }
        isLoadingSrcRef.current = false;
      }
      return;
    }

    const isNewPlaybackRequest =
      lastHandledPlaybackRequestIdRef.current !== playbackRequestId;

    if (loadedTrackIdRef.current !== currentTrack.id || isNewPlaybackRequest) {
      flushActiveSegment();
      maybeReportCurrentSession();
      const activeUserId = activeAuthUserIdRef.current;
      playSessionRef.current = activeUserId
        ? createPlaySession(
            activeUserId,
            currentTrack,
            usePlayerStore.getState().playbackSource
          )
        : null;
      lastHandledPlaybackRequestIdRef.current = playbackRequestId;
      clearRefreshTimer();
      loadedTrackIdRef.current = currentTrack.id;
      pendingSeekRef.current = null;
      recoveryAttemptedRef.current = 0;
      refreshedForUrlRef.current = null;
      isRefreshingUrlRef.current = false;
      void loadTrackUrl(currentTrack.id);
    } else if (playbackUrl === null && isPlaying) {
      clearRefreshTimer();
      recoveryAttemptedRef.current = 0;
      refreshedForUrlRef.current = null;
      void loadTrackUrl(currentTrack.id);
    }
  }, [
    currentTrack,
    isPlaying,
    playbackRequestId,
    playbackUrl,
    clearRefreshTimer,
    loadTrackUrl,
    flushActiveSegment,
    maybeReportCurrentSession,
  ]);

  // Schedule proactive URL refresh ~15s before expiration (works while playing or paused)
  useEffect(() => {
    clearRefreshTimer();

    if (
      !currentTrack ||
      !playbackUrl ||
      urlExpiresAt === null ||
      playbackStatus === "error" ||
      refreshedForUrlRef.current === playbackUrl
    ) {
      return;
    }

    const delayMs = Math.max(0, urlExpiresAt - EXPIRY_BUFFER_MS - Date.now());
    const targetTrackId = currentTrack.id;
    const targetUrl = playbackUrl;

    refreshTimerRef.current = globalThis.setTimeout(() => {
      refreshTimerRef.current = null;
      const state = usePlayerStore.getState();
      const activeTrack = selectCurrentTrack(state);
      if (
        !mountedRef.current ||
        !activeTrack ||
        activeTrack.id !== targetTrackId ||
        state.playbackUrl !== targetUrl ||
        state.playbackStatus === "error" ||
        isRefreshingUrlRef.current
      ) {
        return;
      }

      const audio = audioRef.current;
      if (!audio) return;

      refreshedForUrlRef.current = targetUrl;
      isRefreshingUrlRef.current = true;
      const savedTime = audio.currentTime || 0;

      void loadTrackUrl(targetTrackId, savedTime).finally(() => {
        isRefreshingUrlRef.current = false;
      });
    }, delayMs);

    return clearRefreshTimer;
  }, [currentTrack, playbackUrl, urlExpiresAt, playbackStatus, clearRefreshTimer, loadTrackUrl]);

  // Play / Pause synchronization + fallback expiration check on resume
  useEffect(() => {
    const audio = audioRef.current;
    if (!audio || !currentTrack) return;

    if (!isPlaying) {
      flushActiveSegment();
      maybeReportCurrentSession();
      if (!audio.paused) {
        audio.pause();
      }
      return;
    }

    if (!playbackUrl) {
      return;
    }

    const { urlExpiresAt: currentExpiresAt } = usePlayerStore.getState();
    if (
      currentExpiresAt !== null &&
      Date.now() >= currentExpiresAt - EXPIRY_BUFFER_MS &&
      !isRefreshingUrlRef.current
    ) {
      const savedTime = audio.currentTime || 0;
      recoveryAttemptedRef.current = 0;
      refreshedForUrlRef.current = playbackUrl;
      isRefreshingUrlRef.current = true;
      void loadTrackUrl(currentTrack.id, savedTime).finally(() => {
        isRefreshingUrlRef.current = false;
      });
      return;
    }

    if (audio.paused) {
      void safePlay(audio);
    }
  }, [
    currentTrack,
    isPlaying,
    playbackUrl,
    loadTrackUrl,
    safePlay,
    flushActiveSegment,
    maybeReportCurrentSession,
  ]);

  // Volume & Mute synchronization
  useEffect(() => {
    const audio = audioRef.current;
    if (!audio) return;
    audio.volume = volume;
    audio.muted = isMuted;
  }, [volume, isMuted]);

  // Register and clean up all HTMLAudioElement DOM listeners
  useEffect(() => {
    mountedRef.current = true;
    const audio = audioRef.current;
    if (!audio) return;

    const handleLoadedMetadata = () => {
      const duration = Number.isFinite(audio.duration) ? audio.duration : 0;
      if (pendingSeekRef.current !== null) {
        const target =
          duration > 0
            ? Math.min(duration, Math.max(0, pendingSeekRef.current))
            : Math.max(0, pendingSeekRef.current);
        audio.currentTime = target;
        pendingSeekRef.current = null;
      }
      usePlayerStore.getState().setPlaybackProgress(audio.currentTime, duration);
    };

    const handleTimeUpdate = () => {
      const now = Date.now();
      if (now - lastTimeUpdateRef.current < TIMEUPDATE_THROTTLE_MS) {
        return;
      }
      lastTimeUpdateRef.current = now;
      const duration = Number.isFinite(audio.duration) ? audio.duration : undefined;
      usePlayerStore.getState().setPlaybackProgress(audio.currentTime, duration);
      sampleActiveSegment();
      maybeReportCurrentSession();
    };

    const handleWaiting = () => {
      flushActiveSegment();
      if (usePlayerStore.getState().isPlaying) {
        usePlayerStore.getState().setPlaybackStatus("loading");
      }
    };

    const handlePlaying = () => {
      startActiveSegment();
      usePlayerStore.getState().setPlaybackStatus("playing", null);
    };

    const handlePause = () => {
      if (!isLoadingSrcRef.current) {
        flushActiveSegment();
        maybeReportCurrentSession();
      }
      if (
        !audio.ended &&
        !audio.error &&
        !isLoadingSrcRef.current &&
        usePlayerStore.getState().isPlaying
      ) {
        usePlayerStore.getState().pause();
      }
    };

    const handleEnded = () => {
      flushActiveSegment();
      maybeReportCurrentSession();
      const state = usePlayerStore.getState();
      if (state.repeatMode === "one") {
        const track = selectCurrentTrack(state);
        if (track && activeAuthUserIdRef.current !== null) {
          playSessionRef.current = createPlaySession(
            activeAuthUserIdRef.current,
            track,
            state.playbackSource,
            audio.duration
          );
        } else {
          playSessionRef.current = null;
        }
        audio.currentTime = 0;
        state.next(true);
        void safePlay(audio);
      } else {
        state.next(true);
      }
    };

    const handleSeeking = () => {
      flushActiveSegment();
      const duration = Number.isFinite(audio.duration) ? audio.duration : undefined;
      usePlayerStore.getState().setPlaybackProgress(audio.currentTime, duration);
    };

    const handleSeeked = () => {
      lastTimeUpdateRef.current = Date.now();
      const duration = Number.isFinite(audio.duration) ? audio.duration : undefined;
      usePlayerStore.getState().setPlaybackProgress(audio.currentTime, duration);
    };

    const handleError = () => {
      if (isLoadingSrcRef.current) return;

      flushActiveSegment();
      maybeReportCurrentSession();

      const state = usePlayerStore.getState();
      const failedUrl = state.playbackUrl;
      const track = selectCurrentTrack(state);
      const savedTime = audio.currentTime || 0;
      const requestId = loadRequestIdRef.current;

      if (!failedUrl || !track || recoveryAttemptedRef.current >= 1) {
        state.setPlaybackStatus("error", "Playback failed. Please try again.");
        return;
      }

      void (async () => {
        try {
          const headResponse = await fetch(failedUrl, { method: "HEAD" });
          if (!mountedRef.current || loadRequestIdRef.current !== requestId) {
            return;
          }
          if (headResponse.status === 403) {
            recoveryAttemptedRef.current += 1;
            await loadTrackUrl(track.id, savedTime);
            return;
          }
          usePlayerStore
            .getState()
            .setPlaybackStatus("error", "Unable to play this audio track.");
        } catch {
          if (!mountedRef.current || loadRequestIdRef.current !== requestId) {
            return;
          }
          usePlayerStore
            .getState()
            .setPlaybackStatus("error", "Network error while loading audio.");
        }
      })();
    };

    audio.addEventListener("loadedmetadata", handleLoadedMetadata);
    audio.addEventListener("timeupdate", handleTimeUpdate);
    audio.addEventListener("waiting", handleWaiting);
    audio.addEventListener("playing", handlePlaying);
    audio.addEventListener("pause", handlePause);
    audio.addEventListener("ended", handleEnded);
    audio.addEventListener("seeking", handleSeeking);
    audio.addEventListener("seeked", handleSeeked);
    audio.addEventListener("error", handleError);

    return () => {
      mountedRef.current = false;
      flushActiveSegment();
      abortAllTelemetry();
      playSessionRef.current = null;
      clearRefreshTimer();
      abortControllerRef.current?.abort();
      audio.removeEventListener("loadedmetadata", handleLoadedMetadata);
      audio.removeEventListener("timeupdate", handleTimeUpdate);
      audio.removeEventListener("waiting", handleWaiting);
      audio.removeEventListener("playing", handlePlaying);
      audio.removeEventListener("pause", handlePause);
      audio.removeEventListener("ended", handleEnded);
      audio.removeEventListener("seeking", handleSeeking);
      audio.removeEventListener("seeked", handleSeeked);
      audio.removeEventListener("error", handleError);
    };
  }, [
    abortAllTelemetry,
    clearRefreshTimer,
    flushActiveSegment,
    loadTrackUrl,
    maybeReportCurrentSession,
    sampleActiveSegment,
    safePlay,
    startActiveSegment,
  ]);

  const seekTo = useCallback((seconds: number) => {
    const audio = audioRef.current;
    const state = usePlayerStore.getState();
    const maxDuration = state.duration > 0 ? state.duration : Math.max(0, seconds);
    const clamped = Math.min(maxDuration, Math.max(0, seconds));

    state.seek(clamped);

    if (!audio) return;
    if (audio.readyState >= 1) {
      audio.currentTime = clamped;
    } else {
      pendingSeekRef.current = clamped;
    }
  }, []);

  const retryPlayback = useCallback(() => {
    const track = selectCurrentTrack(usePlayerStore.getState());
    if (!track) return;
    clearRefreshTimer();
    recoveryAttemptedRef.current = 0;
    refreshedForUrlRef.current = null;
    isRefreshingUrlRef.current = false;
    usePlayerStore.setState({ isPlaying: true, errorMessage: null });
    void loadTrackUrl(track.id, usePlayerStore.getState().currentTime);
  }, [clearRefreshTimer, loadTrackUrl]);

  return {
    audioRef,
    seekTo,
    retryPlayback,
  };
}
