import { Disc3 } from "lucide-react";
import { Link } from "react-router-dom";
import type { AlbumSummary } from "@/shared/api/catalog";

export function AlbumCard({ album }: { album: AlbumSummary }) {
  return (
    <div className="group flex flex-col gap-3 rounded-xl border border-zinc-800/80 bg-zinc-900/50 p-4 transition-colors hover:border-zinc-700 hover:bg-zinc-900">
      <Link
        to={`/album/${album.id}`}
        className="flex aspect-square items-center justify-center overflow-hidden rounded-lg bg-zinc-800/70 text-zinc-500"
      >
        {album.cover_url ? (
          <img
            src={album.cover_url}
            alt={album.title}
            className="h-full w-full object-cover"
          />
        ) : (
          <Disc3 className="h-12 w-12 transition-transform group-hover:scale-105" aria-hidden="true" />
        )}
      </Link>

      <div className="min-w-0 space-y-1">
        <Link
          to={`/album/${album.id}`}
          className="block truncate font-semibold text-zinc-100 hover:text-emerald-400"
        >
          {album.title}
        </Link>
        <p className="truncate text-xs text-zinc-400">
          {album.artists.map((artist, index) => (
            <span key={artist.id}>
              {index > 0 ? ", " : ""}
              <Link to={`/artist/${artist.id}`} className="hover:text-zinc-200 hover:underline">
                {artist.name}
              </Link>
            </span>
          ))}
        </p>
        <p className="text-[11px] uppercase tracking-wider text-zinc-500">{album.album_type}</p>
      </div>
    </div>
  );
}
