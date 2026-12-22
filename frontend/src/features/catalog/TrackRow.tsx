import type { ReactNode } from "react";
import { Pause, Play } from "lucide-react";
import { Link } from "react-router-dom";
import { AddToPlaylistMenu } from "@/features/library/AddToPlaylistMenu";
import { LikeTrackButton } from "@/features/library/LikeTrackButton";
import { useAuthQuery } from "@/shared/api/auth";
import { formatDuration, type TrackSummary } from "@/shared/api/catalog";
import type { PlayEventSource } from "@/shared/api/playback";
import { cn } from "@/shared/lib/utils";
import { selectCurrentTrack, usePlayerStore } from "@/stores/playerStore";

export function TrackRow({
  track,
  showAlbum = true,
  queue,
  playSource,
  actions,
  showLibraryActions = true,
}: {
  track: TrackSummary;
  showAlbum?: boolean;
  queue?: TrackSummary[];
  playSource?: PlayEventSource;
  actions?: ReactNode;
  showLibraryActions?: boolean;
}) {
  const { data: authUser } = useAuthQuery();
  const isCurrent = usePlayerStore((s) => selectCurrentTrack(s)?.id === track.id);
  const isTrackPlaying = usePlayerStore(
    (s) => s.isPlaying && selectCurrentTrack(s)?.id === track.id
  );
  const playTrack = usePlayerStore((s) => s.playTrack);
  const togglePlay = usePlayerStore((s) => s.togglePlay);

  const handlePlayClick = () => {
    if (isCurrent) {
      togglePlay();
    } else {
      playTrack(track, queue, playSource);
    }
  };

  return (
    <div
      className={cn(
        "group grid grid-cols-[2.25rem_1fr_auto] items-center gap-4 rounded-lg px-3 py-2.5 text-sm transition-colors hover:bg-zinc-900/80",
        isCurrent && "bg-zinc-900/70"
      )}
    >
      <div className="flex items-center justify-end">
        <button
          type="button"
          onClick={handlePlayClick}
          aria-label={isTrackPlaying ? `Pause ${track.title}` : `Play ${track.title}`}
          className={cn(
            "flex h-7 w-7 items-center justify-center rounded-full transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400",
            isCurrent
              ? "bg-emerald-500 text-zinc-950 hover:bg-emerald-400"
              : "text-zinc-400 hover:bg-zinc-800 hover:text-zinc-100"
          )}
        >
          {isTrackPlaying ? (
            <Pause className="h-3.5 w-3.5" aria-hidden="true" />
          ) : (
            <Play className="h-3.5 w-3.5 translate-x-0.5" aria-hidden="true" />
          )}
        </button>
      </div>

      <div className="min-w-0">
        <div className="flex items-center gap-2">
          <span
            className={cn(
              "truncate font-medium",
              isCurrent ? "text-emerald-400" : "text-zinc-100"
            )}
          >
            {track.title}
          </span>
          {track.is_explicit ? (
            <span className="rounded bg-zinc-800 px-1.5 py-0.5 text-[10px] font-semibold uppercase text-zinc-400">
              E
            </span>
          ) : null}
        </div>
        <div className="truncate text-xs text-zinc-400">
          {track.artists.map((artist, index) => (
            <span key={artist.id}>
              {index > 0 ? ", " : ""}
              <Link to={`/artist/${artist.id}`} className="hover:text-zinc-200 hover:underline">
                {artist.name}
              </Link>
            </span>
          ))}
          {showAlbum ? (
            <>
              <span className="mx-1.5 text-zinc-600">•</span>
              <Link to={`/album/${track.album.id}`} className="hover:text-zinc-200 hover:underline">
                {track.album.title}
              </Link>
            </>
          ) : null}
        </div>
      </div>

      <div className="flex items-center gap-1.5">
        {actions}
        {showLibraryActions && authUser ? (
          <>
            <LikeTrackButton trackId={track.id} trackTitle={track.title} />
            <AddToPlaylistMenu trackId={track.id} trackTitle={track.title} />
          </>
        ) : null}
        <span className="w-10 text-right font-mono text-xs text-zinc-400">
          {formatDuration(track.duration_ms)}
        </span>
      </div>
    </div>
  );
}
