import { AlertCircle, Music } from "lucide-react";
import { cn } from "@/shared/lib/utils";
import { Button } from "@/shared/ui/Button";

export function Skeleton({ className }: { className?: string }) {
  return (
    <div
      aria-hidden="true"
      className={cn("animate-pulse rounded-lg bg-zinc-800/80", className)}
    />
  );
}

export function EmptyState({
  title,
  description,
}: {
  title: string;
  description: string;
}) {
  return (
    <div className="flex flex-col items-center justify-center gap-3 rounded-xl border border-zinc-800 bg-zinc-900/40 p-10 text-center">
      <div className="flex h-12 w-12 items-center justify-center rounded-full bg-zinc-800 text-zinc-400">
        <Music className="h-6 w-6" aria-hidden="true" />
      </div>
      <h2 className="text-lg font-semibold text-zinc-100">{title}</h2>
      <p className="max-w-md text-sm text-zinc-400">{description}</p>
    </div>
  );
}

export function ErrorState({
  title = "Unable to load catalog",
  message,
  onRetry,
}: {
  title?: string;
  message: string;
  onRetry?: () => void;
}) {
  return (
    <div
      role="alert"
      className="flex flex-col items-center justify-center gap-3 rounded-xl border border-red-900/50 bg-red-950/20 p-8 text-center"
    >
      <AlertCircle className="h-8 w-8 text-red-400" aria-hidden="true" />
      <h2 className="text-lg font-semibold text-zinc-100">{title}</h2>
      <p className="max-w-md text-sm text-zinc-400">{message}</p>
      {onRetry ? (
        <Button variant="secondary" onClick={onRetry}>
          Retry
        </Button>
      ) : null}
    </div>
  );
}
