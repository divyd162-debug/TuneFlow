import { apiPost } from "@/shared/api/client";

export type PlaybackUrlResponse = {
  track_id: string;
  url: string;
  expires_at: string;
  content_type: string;
  duration_ms: number;
};

export async function requestPlaybackUrl(
  trackId: string,
  signal?: AbortSignal
): Promise<PlaybackUrlResponse> {
  return apiPost<PlaybackUrlResponse>(`/tracks/${trackId}/playback-url`, {}, {
    signal,
    skipCsrf: true,
  });
}
