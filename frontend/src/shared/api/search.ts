import { useQuery } from "@tanstack/react-query";
import type { AlbumSummary, TrackSummary } from "@/shared/api/catalog";
import { apiGet } from "@/shared/api/client";

export type SearchType = "all" | "tracks" | "albums" | "artists";

export type ArtistSummary = {
  id: string;
  name: string;
  image_url: string | null;
};

export type PaginatedResponse<T> = {
  items: T[];
  page: number;
  page_size: number;
  total: number;
};

export type SearchResponse = {
  query: string;
  type: SearchType;
  tracks: PaginatedResponse<TrackSummary>;
  albums: PaginatedResponse<AlbumSummary>;
  artists: PaginatedResponse<ArtistSummary>;
};

export type UseSearchQueryParams = {
  q: string;
  type?: SearchType;
  page?: number;
  pageSize?: number;
};

export function useSearchQuery({
  q,
  type = "all",
  page = 1,
  pageSize = 20,
}: UseSearchQueryParams) {
  const normalizedQ = q.trim();

  return useQuery({
    queryKey: ["catalog", "search", { q: normalizedQ, type, page, pageSize }],
    queryFn: () => {
      const params = new URLSearchParams({
        q: normalizedQ,
        type,
        page: String(page),
        page_size: String(pageSize),
      });
      return apiGet<SearchResponse>(`/search?${params.toString()}`);
    },
    enabled: normalizedQ.length > 0,
    placeholderData: (previousData, previousQuery) => {
      const prevParams = previousQuery?.queryKey[2] as
        | { q?: string; type?: SearchType }
        | undefined;
      if (prevParams?.q === normalizedQ && prevParams?.type === type) {
        return previousData;
      }
      return undefined;
    },
  });
}
