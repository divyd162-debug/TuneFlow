import { useQuery } from "@tanstack/react-query";
import { apiGet } from "@/shared/api/client";

export type ArtistCredit = {
  id: string;
  name: string;
  credit_role: string;
  artist_order: number;
};

export type Genre = {
  id: string;
  name: string;
  slug: string;
};

export type AlbumRef = {
  id: string;
  title: string;
  cover_url: string | null;
};

export type TrackSummary = {
  id: string;
  title: string;
  duration_ms: number;
  track_number: number;
  disc_number: number;
  is_explicit: boolean;
  artwork_url: string | null;
  album: AlbumRef;
  artists: ArtistCredit[];
  genres: Genre[];
};

export type AlbumSummary = {
  id: string;
  title: string;
  album_type: string;
  release_date: string | null;
  cover_url: string | null;
  artists: ArtistCredit[];
};

export type AlbumDetail = AlbumSummary & {
  tracks: TrackSummary[];
};

export type ArtistDetail = {
  id: string;
  name: string;
  image_url: string | null;
  bio: string | null;
  albums: AlbumSummary[];
  tracks: TrackSummary[];
};

export type HomeResponse = {
  featured_albums: AlbumSummary[];
  recent_tracks: TrackSummary[];
  genres: Genre[];
};

export function formatDuration(durationMs: number): string {
  const totalSeconds = Math.max(0, Math.floor(durationMs / 1000));
  const minutes = Math.floor(totalSeconds / 60);
  const seconds = totalSeconds % 60;
  return `${minutes}:${seconds.toString().padStart(2, "0")}`;
}

export function useHomeQuery() {
  return useQuery({
    queryKey: ["catalog", "home"],
    queryFn: () => apiGet<HomeResponse>("/home"),
  });
}

export function useAlbumQuery(albumId: string | undefined) {
  return useQuery({
    queryKey: ["catalog", "album", albumId],
    queryFn: () => apiGet<AlbumDetail>(`/albums/${albumId}`),
    enabled: Boolean(albumId),
  });
}

export function useArtistQuery(artistId: string | undefined) {
  return useQuery({
    queryKey: ["catalog", "artist", artistId],
    queryFn: () => apiGet<ArtistDetail>(`/artists/${artistId}`),
    enabled: Boolean(artistId),
  });
}
