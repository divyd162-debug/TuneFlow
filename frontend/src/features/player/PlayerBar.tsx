import {
  Disc3,
  Loader2,
  Pause,
  Play,
  Repeat,
  Repeat1,
  RotateCcw,
  Shuffle,
  SkipBack,
  SkipForward,
  Volume2,
  VolumeX,
} from "lucide-react";
import { useAudioController } from "@/features/player/useAudioController";
import { formatDuration } from "@/shared/api/catalog";
import { cn } from "@/shared/lib/utils";
import { selectCurrentTrack, usePlayerStore } from "@/stores/playerStore";

export function PlayerBar() {
  const { audioRef, seekTo, retryPlayback } = useAudioController();

  const currentTrack = usePlayerStore(selectCurrentTrack);
  const isPlaying = usePlayerStore((s) => s.isPlaying);
  const playbackStatus = usePlayerStore((s) => s.playbackStatus);
  const errorMessage = usePlayerStore((s) => s.errorMessage);
  const currentTime = usePlayerStore((s) => s.currentTime);
  const duration = usePlayerStore((s) => s.duration);
  const volume = usePlayerStore((s) => s.volume);
  const isMuted = usePlayerStore((s) => s.isMuted);
  const shuffleEnabled = usePlayerStore((s) => s.shuffleEnabled);
  const repeatMode = usePlayerStore((s) => s.repeatMode);

  const togglePlay = usePlayerStore((s) => s.togglePlay);
  const next = usePlayerStore((s) => s.next);
  const previous = usePlayerStore((s) => s.previous);
  const setVolume = usePlayerStore((s) => s.setVolume);
  const toggleMute = usePlayerStore((s) => s.toggleMute);
  const toggleShuffle = usePlayerStore((s) => s.toggleShuffle);
  const cycleRepeat = usePlayerStore((s) => s.cycleRepeat);

  const isLoading = playbackStatus === "loading";
  const hasTrack = currentTrack !== null;
  const maxDuration = duration > 0 ? duration : 0;

  return (
    <div
      role="region"
      aria-label="Music player"
      className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between sm:gap-4"
    >
      <audio ref={audioRef} preload="metadata" className="hidden" />

      {/* Track Info */}
      <div className="flex min-w-0 items-center gap-3 sm:w-64">
        <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-lg border border-zinc-800 bg-zinc-950 text-zinc-500">
          {currentTrack?.artwork_url ? (
            <img
              src={currentTrack.artwork_url}
              alt={currentTrack.title}
              className="h-full w-full rounded-lg object-cover"
            />
          ) : (
            <Disc3 className="h-5 w-5" aria-hidden="true" />
          )}
        </div>
        <div className="min-w-0">
          <p className="truncate text-sm font-medium text-zinc-100">
            {currentTrack ? currentTrack.title : "No track selected"}
          </p>
          <p className="truncate text-xs text-zinc-400">
            {currentTrack
              ? currentTrack.artists.map((a) => a.name).join(", ")
              : "Select a track to play"}
          </p>
        </div>
      </div>

      {/* Transport + Seek */}
      <div className="flex flex-1 flex-col items-center gap-1.5">
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={toggleShuffle}
            aria-label={shuffleEnabled ? "Disable shuffle" : "Enable shuffle"}
            aria-pressed={shuffleEnabled}
            disabled={!hasTrack}
            className={cn(
              "rounded-md p-1.5 transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400 disabled:pointer-events-none disabled:opacity-40",
              shuffleEnabled
                ? "text-emerald-400 hover:bg-zinc-800"
                : "text-zinc-400 hover:bg-zinc-800 hover:text-zinc-100"
            )}
          >
            <Shuffle className="h-4 w-4" aria-hidden="true" />
          </button>

          <button
            type="button"
            onClick={previous}
            aria-label="Previous track"
            disabled={!hasTrack}
            className="rounded-md p-1.5 text-zinc-300 transition-colors hover:bg-zinc-800 hover:text-zinc-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400 disabled:pointer-events-none disabled:opacity-40"
          >
            <SkipBack className="h-4 w-4" aria-hidden="true" />
          </button>

          <button
            type="button"
            onClick={togglePlay}
            aria-label={isPlaying ? "Pause" : "Play"}
            disabled={!hasTrack}
            className="flex h-9 w-9 items-center justify-center rounded-full bg-emerald-500 text-zinc-950 transition-colors hover:bg-emerald-400 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-300 disabled:pointer-events-none disabled:opacity-40"
          >
            {isLoading ? (
              <Loader2 className="h-4 w-4 animate-spin" aria-label="Loading audio" />
            ) : isPlaying ? (
              <Pause className="h-4 w-4" aria-hidden="true" />
            ) : (
              <Play className="h-4 w-4 translate-x-0.5" aria-hidden="true" />
            )}
          </button>

          <button
            type="button"
            onClick={() => next(false)}
            aria-label="Next track"
            disabled={!hasTrack}
            className="rounded-md p-1.5 text-zinc-300 transition-colors hover:bg-zinc-800 hover:text-zinc-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400 disabled:pointer-events-none disabled:opacity-40"
          >
            <SkipForward className="h-4 w-4" aria-hidden="true" />
          </button>

          <button
            type="button"
            onClick={cycleRepeat}
            aria-label={`Repeat mode: ${repeatMode}`}
            disabled={!hasTrack}
            className={cn(
              "rounded-md p-1.5 transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400 disabled:pointer-events-none disabled:opacity-40",
              repeatMode !== "off"
                ? "text-emerald-400 hover:bg-zinc-800"
                : "text-zinc-400 hover:bg-zinc-800 hover:text-zinc-100"
            )}
          >
            {repeatMode === "one" ? (
              <Repeat1 className="h-4 w-4" aria-hidden="true" />
            ) : (
              <Repeat className="h-4 w-4" aria-hidden="true" />
            )}
          </button>
        </div>

        <div className="flex w-full max-w-md items-center gap-2">
          <span className="w-10 text-right font-mono text-[11px] text-zinc-400">
            {formatDuration(currentTime * 1000)}
          </span>
          <input
            type="range"
            min={0}
            max={maxDuration}
            step={0.1}
            value={Math.min(currentTime, maxDuration)}
            onChange={(e) => seekTo(Number(e.target.value))}
            aria-label="Seek audio position"
            disabled={!hasTrack}
            className="h-1.5 flex-1 cursor-pointer accent-emerald-500 disabled:cursor-not-allowed disabled:opacity-40"
          />
          <span className="w-10 font-mono text-[11px] text-zinc-400">
            {formatDuration(maxDuration * 1000)}
          </span>
        </div>

        {playbackStatus === "error" && errorMessage ? (
          <div role="alert" className="flex items-center gap-2 text-xs text-rose-400">
            <span>{errorMessage}</span>
            <button
              type="button"
              onClick={retryPlayback}
              className="inline-flex items-center gap-1 rounded bg-zinc-800 px-2 py-0.5 text-zinc-200 hover:bg-zinc-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400"
            >
              <RotateCcw className="h-3 w-3" aria-hidden="true" />
              Retry
            </button>
          </div>
        ) : null}
      </div>

      {/* Volume */}
      <div className="flex items-center justify-end gap-2 sm:w-40">
        <button
          type="button"
          onClick={toggleMute}
          aria-label={isMuted || volume === 0 ? "Unmute" : "Mute"}
          className="rounded-md p-1.5 text-zinc-300 transition-colors hover:bg-zinc-800 hover:text-zinc-100 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400"
        >
          {isMuted || volume === 0 ? (
            <VolumeX className="h-4 w-4" aria-hidden="true" />
          ) : (
            <Volume2 className="h-4 w-4" aria-hidden="true" />
          )}
        </button>
        <input
          type="range"
          min={0}
          max={1}
          step={0.01}
          value={isMuted ? 0 : volume}
          onChange={(e) => setVolume(Number(e.target.value))}
          aria-label="Volume"
          className="h-1.5 w-24 cursor-pointer accent-emerald-500"
        />
      </div>
    </div>
  );
}
