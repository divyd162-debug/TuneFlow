import { Link } from "react-router-dom";
import { formatDuration, type TrackSummary } from "@/shared/api/catalog";

export function TrackRow({
  track,
  showAlbum = true,
}: {
  track: TrackSummary;
  showAlbum?: boolean;
}) {
  return (
    <div className="grid grid-cols-[2rem_1fr_auto] items-center gap-4 rounded-lg px-3 py-2.5 text-sm transition-colors hover:bg-zinc-900/80">
      <span className="text-right font-mono text-xs text-zinc-500">{track.track_number}</span>

      <div className="min-w-0">
        <div className="flex items-center gap-2">
          <span className="truncate font-medium text-zinc-100">{track.title}</span>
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

      <span className="font-mono text-xs text-zinc-400">{formatDuration(track.duration_ms)}</span>
    </div>
  );
}
