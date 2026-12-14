import type { ReactNode } from "react";
import { Navigate, Outlet, useLocation } from "react-router-dom";
import { sanitizeNextPath } from "@/features/auth/validation";
import { useAuthQuery } from "@/shared/api/auth";
import { Skeleton } from "@/shared/ui/States";

export function ProtectedRoute({ children }: { children?: ReactNode }) {
  const { data: user, isLoading } = useAuthQuery();
  const location = useLocation();

  if (isLoading) {
    return (
      <section
        aria-label="Checking authentication"
        aria-busy="true"
        className="mx-auto max-w-md space-y-4 py-8"
      >
        <Skeleton className="h-8 w-48" />
        <Skeleton className="h-32 w-full rounded-xl" />
      </section>
    );
  }

  if (!user) {
    const requestedPath = sanitizeNextPath(
      `${location.pathname}${location.search}${location.hash}`
    );
    const encodedNext = encodeURIComponent(requestedPath);
    return <Navigate to={`/login?next=${encodedNext}`} replace />;
  }

  return <>{children ?? <Outlet />}</>;
}
