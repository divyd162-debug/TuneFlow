import { useEffect, useRef, useState } from "react";
import { Heart, Loader2 } from "lucide-react";
import { useAuthQuery } from "@/shared/api/auth";
import {
  useLikedTrackIdsQuery,
  useLikeTrackMutation,
  useUnlikeTrackMutation,
} from "@/shared/api/library";
import { cn } from "@/shared/lib/utils";

function isAbortError(err: unknown): boolean {
  return err instanceof DOMException && err.name === "AbortError";
}

export function LikeTrackButton({
  trackId,
  trackTitle,
  className,
}: {
  trackId: string;
  trackTitle: string;
  className?: string;
}) {
  const { data: authUser } = useAuthQuery();
  const isAuthenticated = Boolean(authUser);
  const authUserId = authUser?.id ?? null;

  const likedIdsQuery = useLikedTrackIdsQuery(isAuthenticated);
  const likeMutation = useLikeTrackMutation();
  const unlikeMutation = useUnlikeTrackMutation();

  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const isSubmittingRef = useRef(false);
  const authUserIdRef = useRef<string | null>(authUserId);
  authUserIdRef.current = authUserId;

  useEffect(() => {
    setErrorMessage(null);
    isSubmittingRef.current = false;
  }, [authUserId]);

  if (!isAuthenticated) {
    return null;
  }

  const isLiked = likedIdsQuery.data?.track_ids.includes(trackId) ?? false;
  const isPending = likeMutation.isPending || unlikeMutation.isPending;
  const isBusy = isPending || likedIdsQuery.isLoading;

  const handleClick = (event: React.MouseEvent<HTMLButtonElement>) => {
    event.stopPropagation();
    if (isBusy || isSubmittingRef.current || !authUserIdRef.current) {
      return;
    }

    const requestOwnerId = authUserIdRef.current;
    isSubmittingRef.current = true;
    setErrorMessage(null);

    const mutation = isLiked ? unlikeMutation : likeMutation;
    mutation.mutate(trackId, {
      onError: (err) => {
        if (isAbortError(err) || authUserIdRef.current !== requestOwnerId) {
          return;
        }
        setErrorMessage(
          err instanceof Error && err.message
            ? err.message
            : isLiked
              ? "Failed to unlike track."
              : "Failed to like track."
        );
      },
      onSettled: () => {
        if (authUserIdRef.current === requestOwnerId) {
          isSubmittingRef.current = false;
        }
      },
    });
  };

  return (
    <div className="relative inline-flex items-center">
      <button
        type="button"
        onClick={handleClick}
        disabled={isBusy}
        aria-pressed={isLiked}
        aria-label={isLiked ? `Unlike ${trackTitle}` : `Like ${trackTitle}`}
        className={cn(
          "flex h-7 w-7 items-center justify-center rounded-full transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400 disabled:pointer-events-none disabled:opacity-50",
          isLiked
            ? "text-emerald-400 hover:bg-zinc-800 hover:text-emerald-300"
            : "text-zinc-400 hover:bg-zinc-800 hover:text-zinc-100",
          className
        )}
      >
        {isPending ? (
          <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
        ) : (
          <Heart
            className={cn("h-4 w-4", isLiked && "fill-current")}
            aria-hidden="true"
          />
        )}
      </button>
      {errorMessage ? (
        <span
          role="alert"
          className="absolute right-0 top-full z-30 mt-1 w-48 rounded-md border border-rose-500/40 bg-zinc-950 px-2 py-1 text-[11px] text-rose-300 shadow-lg"
        >
          {errorMessage}
        </span>
      ) : null}
    </div>
  );
}
