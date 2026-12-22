import { create } from "zustand";
import type { TrackSummary } from "@/shared/api/catalog";
import type { PlayEventSource } from "@/shared/api/playback";

export type PlaybackStatus = "idle" | "loading" | "playing" | "paused" | "error";
export type RepeatMode = "off" | "all" | "one";

export type PlayerState = {
  queue: TrackSummary[];
  currentIndex: number;
  shuffleOrder: number[];
  playbackSource: PlayEventSource | null;
  playbackRequestId: number;
  playbackUrl: string | null;
  urlExpiresAt: number | null;
  isPlaying: boolean;
  playbackStatus: PlaybackStatus;
  errorMessage: string | null;
  currentTime: number;
  duration: number;
  volume: number;
  isMuted: boolean;
  shuffleEnabled: boolean;
  repeatMode: RepeatMode;

  playTrack: (
    track: TrackSummary,
    queue?: TrackSummary[],
    source?: PlayEventSource | null
  ) => void;
  togglePlay: () => void;
  pause: () => void;
  next: (fromEnded?: boolean) => void;
  previous: () => void;
  seek: (seconds: number) => void;
  setVolume: (volume: number) => void;
  toggleMute: () => void;
  toggleShuffle: () => void;
  cycleRepeat: () => void;
  setPlaybackProgress: (currentTime: number, duration?: number) => void;
  setPlaybackUrl: (url: string | null, expiresAt: number | null) => void;
  setPlaybackStatus: (status: PlaybackStatus, errorMessage?: string | null) => void;
  reset: () => void;
};

function clamp(value: number, min: number, max: number): number {
  if (!Number.isFinite(value)) return min;
  return Math.min(max, Math.max(min, value));
}

function mulberry32(seed: number): () => number {
  let state = seed >>> 0;
  return () => {
    state = (state + 0x6d2b79f5) >>> 0;
    let t = Math.imul(state ^ (state >>> 15), 1 | state);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

export function buildShuffleOrder(length: number, currentIndex: number): number[] {
  if (length <= 0) return [];
  const indices = Array.from({ length }, (_, idx) => idx);
  const rand = mulberry32((currentIndex + 1) * 2654435761 + length);

  for (let i = indices.length - 1; i > 0; i -= 1) {
    const j = Math.floor(rand() * (i + 1));
    [indices[i], indices[j]] = [indices[j], indices[i]];
  }

  if (currentIndex >= 0 && currentIndex < length) {
    const pos = indices.indexOf(currentIndex);
    if (pos > 0) {
      [indices[0], indices[pos]] = [indices[pos], indices[0]];
    }
  }
  return indices;
}

export const selectCurrentTrack = (state: PlayerState): TrackSummary | null =>
  state.currentIndex >= 0 && state.currentIndex < state.queue.length
    ? (state.queue[state.currentIndex] ?? null)
    : null;

const initialState = {
  queue: [] as TrackSummary[],
  currentIndex: -1,
  shuffleOrder: [] as number[],
  playbackSource: null as PlayEventSource | null,
  playbackRequestId: 0,
  playbackUrl: null as string | null,
  urlExpiresAt: null as number | null,
  isPlaying: false,
  playbackStatus: "idle" as PlaybackStatus,
  errorMessage: null as string | null,
  currentTime: 0,
  duration: 0,
  volume: 0.8,
  isMuted: false,
  shuffleEnabled: false,
  repeatMode: "off" as RepeatMode,
};

export const usePlayerStore = create<PlayerState>((set, get) => ({
  ...initialState,

  playTrack: (track, providedQueue, source) => {
    const state = get();
    let nextQueue: TrackSummary[];
    let nextIndex: number;
    let nextPlaybackSource: PlayEventSource;

    if (providedQueue && providedQueue.length > 0) {
      nextQueue = providedQueue;
      const found = providedQueue.findIndex((item) => item.id === track.id);
      if (found >= 0) {
        nextIndex = found;
        nextPlaybackSource = source ?? "queue";
      } else {
        nextQueue = [track];
        nextIndex = 0;
        nextPlaybackSource = source ?? "player";
      }
    } else {
      const existingIndex = state.queue.findIndex((item) => item.id === track.id);
      if (existingIndex >= 0) {
        nextQueue = state.queue;
        nextIndex = existingIndex;
        nextPlaybackSource = source ?? state.playbackSource ?? "player";
      } else {
        nextQueue = [track];
        nextIndex = 0;
        nextPlaybackSource = source ?? "player";
      }
    }

    const nextShuffleOrder = state.shuffleEnabled
      ? buildShuffleOrder(nextQueue.length, nextIndex)
      : [];

    set({
      queue: nextQueue,
      currentIndex: nextIndex,
      shuffleOrder: nextShuffleOrder,
      playbackSource: nextPlaybackSource,
      playbackRequestId: state.playbackRequestId + 1,
      playbackUrl: null,
      urlExpiresAt: null,
      currentTime: 0,
      duration: track.duration_ms > 0 ? track.duration_ms / 1000 : 0,
      isPlaying: true,
      playbackStatus: "loading",
      errorMessage: null,
    });
  },

  togglePlay: () => {
    const state = get();
    const current = selectCurrentTrack(state);
    if (!current) return;

    if (state.isPlaying) {
      set({ isPlaying: false, playbackStatus: "paused" });
    } else {
      set({
        isPlaying: true,
        playbackStatus: state.playbackUrl ? "playing" : "loading",
        errorMessage: null,
      });
    }
  },

  pause: () => {
    const state = get();
    const current = selectCurrentTrack(state);
    set({
      isPlaying: false,
      playbackStatus: current ? "paused" : "idle",
    });
  },

  next: (fromEnded = false) => {
    const state = get();
    if (state.queue.length === 0 || state.currentIndex < 0) return;

    if (fromEnded && state.repeatMode === "one") {
      set({
        currentTime: 0,
        isPlaying: true,
        playbackStatus: "playing",
        errorMessage: null,
      });
      return;
    }

    let nextIndex = -1;
    if (state.shuffleEnabled && state.shuffleOrder.length === state.queue.length) {
      const pos = state.shuffleOrder.indexOf(state.currentIndex);
      if (pos >= 0 && pos + 1 < state.shuffleOrder.length) {
        nextIndex = state.shuffleOrder[pos + 1];
      } else if (state.repeatMode === "all" && state.shuffleOrder.length > 0) {
        nextIndex = state.shuffleOrder[0];
      }
    } else if (state.currentIndex + 1 < state.queue.length) {
      nextIndex = state.currentIndex + 1;
    } else if (state.repeatMode === "all") {
      nextIndex = 0;
    }

    if (nextIndex < 0) {
      set({
        isPlaying: false,
        playbackStatus: "paused",
        currentTime: 0,
      });
      return;
    }

    const nextTrack = state.queue[nextIndex];
    set({
      currentIndex: nextIndex,
      playbackRequestId: state.playbackRequestId + 1,
      playbackUrl: null,
      urlExpiresAt: null,
      currentTime: 0,
      duration: nextTrack.duration_ms > 0 ? nextTrack.duration_ms / 1000 : 0,
      isPlaying: true,
      playbackStatus: "loading",
      errorMessage: null,
    });
  },

  previous: () => {
    const state = get();
    if (state.queue.length === 0 || state.currentIndex < 0) return;

    let prevIndex = -1;
    if (state.shuffleEnabled && state.shuffleOrder.length === state.queue.length) {
      const pos = state.shuffleOrder.indexOf(state.currentIndex);
      if (pos > 0) {
        prevIndex = state.shuffleOrder[pos - 1];
      } else if (state.repeatMode === "all" && state.shuffleOrder.length > 0) {
        prevIndex = state.shuffleOrder[state.shuffleOrder.length - 1];
      }
    } else if (state.currentIndex > 0) {
      prevIndex = state.currentIndex - 1;
    } else if (state.repeatMode === "all") {
      prevIndex = state.queue.length - 1;
    }

    if (prevIndex < 0) {
      set({ currentTime: 0 });
      return;
    }

    const prevTrack = state.queue[prevIndex];
    set({
      currentIndex: prevIndex,
      playbackRequestId: state.playbackRequestId + 1,
      playbackUrl: null,
      urlExpiresAt: null,
      currentTime: 0,
      duration: prevTrack.duration_ms > 0 ? prevTrack.duration_ms / 1000 : 0,
      isPlaying: true,
      playbackStatus: "loading",
      errorMessage: null,
    });
  },

  seek: (seconds) => {
    const state = get();
    const maxDuration = state.duration > 0 ? state.duration : Math.max(0, seconds);
    set({ currentTime: clamp(seconds, 0, maxDuration) });
  },

  setVolume: (volume) => {
    const clamped = clamp(volume, 0, 1);
    set((state) => ({
      volume: clamped,
      isMuted: clamped === 0 ? state.isMuted : false,
    }));
  },

  toggleMute: () => {
    set((state) => ({ isMuted: !state.isMuted }));
  },

  toggleShuffle: () => {
    set((state) => {
      const nextEnabled = !state.shuffleEnabled;
      return {
        shuffleEnabled: nextEnabled,
        shuffleOrder: nextEnabled
          ? buildShuffleOrder(state.queue.length, state.currentIndex)
          : [],
      };
    });
  },

  cycleRepeat: () => {
    set((state) => {
      const order: RepeatMode[] = ["off", "all", "one"];
      const next = order[(order.indexOf(state.repeatMode) + 1) % order.length];
      return { repeatMode: next };
    });
  },

  setPlaybackProgress: (currentTime, duration) => {
    set((state) => ({
      currentTime: Math.max(0, currentTime),
      duration:
        duration !== undefined && Number.isFinite(duration) && duration >= 0
          ? duration
          : state.duration,
    }));
  },

  setPlaybackUrl: (url, expiresAt) => {
    set({ playbackUrl: url, urlExpiresAt: expiresAt });
  },

  setPlaybackStatus: (status, errorMessage = null) => {
    set((state) => ({
      playbackStatus: status,
      errorMessage,
      isPlaying: status === "error" ? false : state.isPlaying,
    }));
  },

  reset: () => {
    set(initialState);
  },
}));
