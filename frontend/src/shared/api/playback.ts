import { apiPost } from "@/shared/api/client";

export type PlaybackUrlResponse = {
  track_id: string;
  url: string;
  expires_at: string;
  content_type: string;
  duration_ms: number;
};

export type PlayEventSource =
  | "home"
  | "album"
  | "artist"
  | "search"
  | "playlist"
  | "liked"
  | "recently_played"
  | "queue"
  | "player";

export type PlayEventRecordReason = "recorded" | "deduplicated" | "below_threshold";

export type PlayEventCreatePayload = {
  track_id: string;
  idempotency_key: string;
  played_ms: number;
  started_at: string;
  source: PlayEventSource | null;
};

export type PlayEventRead = {
  id: string;
  track_id: string;
  idempotency_key: string;
  started_at: string;
  played_ms: number;
  source: string | null;
  created_at: string;
};

export type PlayEventRecordResponse = {
  recorded: boolean;
  reason: PlayEventRecordReason;
  event: PlayEventRead | null;
};

export function computePlayThresholdMs(durationMs: number): number {
  if (!Number.isFinite(durationMs) || durationMs <= 0) {
    throw new RangeError("Track duration_ms must be a finite positive number");
  }
  if (durationMs < 1_000) {
    return durationMs;
  }
  return Math.min(30_000, Math.max(1_000, Math.floor(durationMs / 2)));
}

export async function requestPlaybackUrl(
  trackId: string,
  signal?: AbortSignal
): Promise<PlaybackUrlResponse> {
  return apiPost<PlaybackUrlResponse>(`/tracks/${trackId}/playback-url`, {}, {
    signal,
    skipCsrf: true,
  });
}

export async function recordPlayEvent(
  payload: PlayEventCreatePayload,
  signal?: AbortSignal
): Promise<PlayEventRecordResponse> {
  return apiPost<PlayEventRecordResponse>("/playback/events", payload, { signal });
}
