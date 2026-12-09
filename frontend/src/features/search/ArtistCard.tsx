import { UserRound } from "lucide-react";
import { Link } from "react-router-dom";
import type { ArtistSummary } from "@/shared/api/search";

export function ArtistCard({ artist }: { artist: ArtistSummary }) {
  return (
    <Link
      to={`/artist/${artist.id}`}
      aria-label={`View artist ${artist.name}`}
      className="group flex flex-col gap-3 rounded-xl border border-zinc-800/80 bg-zinc-900/50 p-4 transition-colors hover:border-zinc-700 hover:bg-zinc-900 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400"
    >
      <div className="flex aspect-square items-center justify-center overflow-hidden rounded-full border border-zinc-800/80 bg-zinc-800/70 text-zinc-500">
        {artist.image_url ? (
          <img
            src={artist.image_url}
            alt={artist.name}
            className="h-full w-full object-cover transition-transform group-hover:scale-105"
          />
        ) : (
          <UserRound
            className="h-12 w-12 transition-transform group-hover:scale-105"
            aria-hidden="true"
          />
        )}
      </div>

      <div className="min-w-0 space-y-1">
        <p className="truncate font-semibold text-zinc-100 group-hover:text-emerald-400">
          {artist.name}
        </p>
        <p className="text-[11px] uppercase tracking-wider text-zinc-500">Artist</p>
      </div>
    </Link>
  );
}
