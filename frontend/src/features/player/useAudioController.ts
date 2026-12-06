import { useCallback, useEffect, useRef } from "react";
import { requestPlaybackUrl } from "@/shared/api/playback";
import { selectCurrentTrack, usePlayerStore } from "@/stores/playerStore";

const EXPIRY_BUFFER_MS = 15_000;
const TIMEUPDATE_THROTTLE_MS = 250;

function parseExpiresAt(expiresAtIso: string): number {
  const parsed = Date.parse(expiresAtIso);
  return Number.isFinite(parsed) ? parsed : Date.now() + 600_000;
}

export function useAudioController() {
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
  const mountedRef = useRef(true);

  const currentTrack = usePlayerStore(selectCurrentTrack);
  const isPlaying = usePlayerStore((s) => s.isPlaying);
  const playbackUrl = usePlayerStore((s) => s.playbackUrl);
  const urlExpiresAt = usePlayerStore((s) => s.urlExpiresAt);
  const playbackStatus = usePlayerStore((s) => s.playbackStatus);
  const volume = usePlayerStore((s) => s.volume);
  const isMuted = usePlayerStore((s) => s.isMuted);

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
    [ ]
  );

  // Track selection / URL loading
  useEffect(() => {
    if (!currentTrack) {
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

    if (loadedTrackIdRef.current !== currentTrack.id) {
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
  }, [currentTrack, isPlaying, playbackUrl, clearRefreshTimer, loadTrackUrl]);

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
  }, [currentTrack, isPlaying, playbackUrl, loadTrackUrl, safePlay]);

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
    };

    const handleWaiting = () => {
      if (usePlayerStore.getState().isPlaying) {
        usePlayerStore.getState().setPlaybackStatus("loading");
      }
    };

    const handlePlaying = () => {
      usePlayerStore.getState().setPlaybackStatus("playing", null);
    };

    const handlePause = () => {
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
      const state = usePlayerStore.getState();
      if (state.repeatMode === "one") {
        audio.currentTime = 0;
        state.next(true);
        void safePlay(audio);
      } else {
        state.next(true);
      }
    };

    const handleSeeking = () => {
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
  }, [clearRefreshTimer, loadTrackUrl, safePlay]);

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
