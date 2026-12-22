import { beforeEach, describe, expect, it } from "vitest";
import type { TrackSummary } from "@/shared/api/catalog";
import { selectCurrentTrack, usePlayerStore } from "@/stores/playerStore";

function makeTrack(id: string, trackNumber: number, durationMs = 180_000): TrackSummary {
  return {
    id,
    title: `Track ${trackNumber}`,
    duration_ms: durationMs,
    track_number: trackNumber,
    disc_number: 1,
    is_explicit: false,
    artwork_url: null,
    album: { id: "album-1", title: "Test Album", cover_url: null },
    artists: [{ id: "artist-1", name: "Test Artist", credit_role: "primary", artist_order: 0 }],
    genres: [],
  };
}

const tracks = [makeTrack("t1", 1), makeTrack("t2", 2), makeTrack("t3", 3), makeTrack("t4", 4)];

describe("playerStore", () => {
  beforeEach(() => {
    usePlayerStore.getState().reset();
  });

  it("handles empty queue and invalid index safely", () => {
    const store = usePlayerStore.getState();
    expect(selectCurrentTrack(store)).toBeNull();

    store.next();
    store.previous();
    store.togglePlay();
    expect(usePlayerStore.getState().currentIndex).toBe(-1);
    expect(usePlayerStore.getState().isPlaying).toBe(false);

    usePlayerStore.setState({ queue: tracks, currentIndex: 99 });
    expect(selectCurrentTrack(usePlayerStore.getState())).toBeNull();
  });

  it("loads a single track or a provided queue atomically", () => {
    usePlayerStore.getState().playTrack(tracks[1], tracks);
    let state = usePlayerStore.getState();
    expect(state.queue).toHaveLength(4);
    expect(state.currentIndex).toBe(1);
    expect(selectCurrentTrack(state)?.id).toBe("t2");
    expect(state.isPlaying).toBe(true);
    expect(state.playbackStatus).toBe("loading");

    // Playing a track not in queue replaces queue with single track
    const solo = makeTrack("solo", 1);
    usePlayerStore.getState().playTrack(solo);
    state = usePlayerStore.getState();
    expect(state.queue).toEqual([solo]);
    expect(state.currentIndex).toBe(0);
    expect(selectCurrentTrack(state)?.id).toBe("solo");
  });

  it("respects repeat modes off, all, and one", () => {
    usePlayerStore.getState().playTrack(tracks[3], tracks);

    // repeatMode = off: next at end stops playback
    usePlayerStore.getState().next(true);
    expect(usePlayerStore.getState().currentIndex).toBe(3);
    expect(usePlayerStore.getState().isPlaying).toBe(false);
    expect(usePlayerStore.getState().playbackStatus).toBe("paused");

    // repeatMode = all: wraps forward and backward
    usePlayerStore.getState().cycleRepeat(); // off -> all
    expect(usePlayerStore.getState().repeatMode).toBe("all");
    usePlayerStore.getState().next(true);
    expect(usePlayerStore.getState().currentIndex).toBe(0);
    usePlayerStore.getState().previous();
    expect(usePlayerStore.getState().currentIndex).toBe(3);

    // repeatMode = one: replays current track on ended
    usePlayerStore.getState().cycleRepeat(); // all -> one
    expect(usePlayerStore.getState().repeatMode).toBe("one");
    usePlayerStore.getState().setPlaybackProgress(42);
    usePlayerStore.getState().next(true);
    expect(usePlayerStore.getState().currentIndex).toBe(3);
    expect(usePlayerStore.getState().currentTime).toBe(0);
    expect(usePlayerStore.getState().isPlaying).toBe(true);
  });

  it("builds non-repeating shuffle permutation and restores original order when disabled", () => {
    usePlayerStore.getState().playTrack(tracks[1], tracks);
    usePlayerStore.getState().toggleShuffle();

    const shuffled = usePlayerStore.getState();
    expect(shuffled.shuffleEnabled).toBe(true);
    expect(shuffled.shuffleOrder[0]).toBe(1); // preserves current track at start
    expect([...shuffled.shuffleOrder].sort()).toEqual([0, 1, 2, 3]);
    expect(shuffled.queue).toEqual(tracks); // original queue untouched

    const visited: number[] = [usePlayerStore.getState().currentIndex];
    for (let i = 0; i < 3; i += 1) {
      usePlayerStore.getState().next(true);
      visited.push(usePlayerStore.getState().currentIndex);
    }
    expect(new Set(visited).size).toBe(4);

    // Disable shuffle -> restores original order while preserving current track
    const currentBeforeUnshuffle = selectCurrentTrack(usePlayerStore.getState())?.id;
    usePlayerStore.getState().toggleShuffle();
    expect(usePlayerStore.getState().shuffleEnabled).toBe(false);
    expect(usePlayerStore.getState().shuffleOrder).toEqual([]);
    expect(selectCurrentTrack(usePlayerStore.getState())?.id).toBe(currentBeforeUnshuffle);
  });

  it("clamps volume between 0 and 1 and preserves volume across mute/unmute", () => {
    usePlayerStore.getState().setVolume(1.5);
    expect(usePlayerStore.getState().volume).toBe(1);

    usePlayerStore.getState().setVolume(-0.4);
    expect(usePlayerStore.getState().volume).toBe(0);

    usePlayerStore.getState().setVolume(0.65);
    usePlayerStore.getState().toggleMute();
    expect(usePlayerStore.getState().isMuted).toBe(true);
    expect(usePlayerStore.getState().volume).toBe(0.65);

    usePlayerStore.getState().toggleMute();
    expect(usePlayerStore.getState().isMuted).toBe(false);
    expect(usePlayerStore.getState().volume).toBe(0.65);
  });

  it("assigns, preserves, and resets playbackSource across queue navigation and URL refreshes", () => {
    expect(usePlayerStore.getState().playbackSource).toBeNull();

    // Explicit source preserved across next/previous/repeat/shuffle
    usePlayerStore.getState().playTrack(tracks[0], tracks, "playlist");
    expect(usePlayerStore.getState().playbackSource).toBe("playlist");

    usePlayerStore.getState().next(false);
    expect(selectCurrentTrack(usePlayerStore.getState())?.id).toBe("t2");
    expect(usePlayerStore.getState().playbackSource).toBe("playlist");

    usePlayerStore.getState().previous();
    expect(selectCurrentTrack(usePlayerStore.getState())?.id).toBe("t1");
    expect(usePlayerStore.getState().playbackSource).toBe("playlist");

    // Shuffle and repeatMode=all preserve playbackSource
    usePlayerStore.getState().toggleShuffle();
    usePlayerStore.getState().cycleRepeat(); // off -> all
    usePlayerStore.getState().next(true);
    expect(usePlayerStore.getState().playbackSource).toBe("playlist");
    usePlayerStore.getState().toggleShuffle();
    usePlayerStore.getState().cycleRepeat(); // all -> one
    usePlayerStore.getState().cycleRepeat(); // one -> off

    // Playing another track already in the queue without source keeps originating context
    usePlayerStore.getState().playTrack(tracks[2]);
    expect(usePlayerStore.getState().playbackSource).toBe("playlist");

    // Proactive URL refresh does not overwrite playbackSource
    usePlayerStore.getState().setPlaybackUrl("http://localhost:8000/stream?sig=2", Date.now() + 60_000);
    expect(usePlayerStore.getState().playbackSource).toBe("playlist");

    // Independent queue without explicit source defaults to "queue"
    usePlayerStore.getState().playTrack(tracks[1], tracks);
    expect(usePlayerStore.getState().playbackSource).toBe("queue");

    // Single track not in queue without explicit source falls back to "player"
    const solo = makeTrack("solo-src", 5);
    usePlayerStore.getState().playTrack(solo);
    expect(usePlayerStore.getState().playbackSource).toBe("player");

    // Provided queue that does not contain track falls back to "player"
    usePlayerStore.getState().playTrack(makeTrack("outsider", 6), tracks);
    expect(usePlayerStore.getState().playbackSource).toBe("player");

    // Reset clears playbackSource
    usePlayerStore.getState().reset();
    expect(usePlayerStore.getState().playbackSource).toBeNull();
  });
});
