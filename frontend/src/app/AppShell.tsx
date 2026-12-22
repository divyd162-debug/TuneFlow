import { useContext } from "react";
import { QueryClientContext } from "@tanstack/react-query";
import { Clock, Disc3, Heart, Home, Library, LogIn, LogOut, Search, User, UserPlus } from "lucide-react";
import { NavLink, Outlet } from "react-router-dom";
import { ErrorBoundary } from "@/app/ErrorBoundary";
import { PlayerBar } from "@/features/player/PlayerBar";
import { useAuthQuery, useLogoutMutation } from "@/shared/api/auth";
import { cn } from "@/shared/lib/utils";
import { Button } from "@/shared/ui/Button";

const navItems = [
  { to: "/", label: "Home", icon: Home, end: true },
  { to: "/search", label: "Search", icon: Search, end: false },
  { to: "/library", label: "Library", icon: Library, end: true },
];

const librarySubNavItems = [
  { to: "/liked", label: "Liked Tracks", icon: Heart },
  { to: "/recently-played", label: "Recently Played", icon: Clock },
];

function AuthLinksFallback({ variant }: { variant: "sidebar" | "header" }) {
  if (variant === "header") {
    return (
      <NavLink
        to="/login"
        className={({ isActive }) =>
          cn(
            "flex items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-sm font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400",
            isActive
              ? "bg-zinc-800 text-emerald-400"
              : "text-zinc-400 hover:bg-zinc-800/50 hover:text-zinc-100"
          )
        }
      >
        <LogIn className="h-4 w-4" aria-hidden="true" />
        <span>Sign in</span>
      </NavLink>
    );
  }

  return (
    <div className="flex flex-col gap-1.5">
      <NavLink
        to="/login"
        className={({ isActive }) =>
          cn(
            "flex items-center gap-3 rounded-lg px-3 py-2 text-sm font-medium transition-colors",
            isActive
              ? "bg-zinc-800 text-emerald-400"
              : "text-zinc-300 hover:bg-zinc-800/50 hover:text-zinc-100"
          )
        }
      >
        <LogIn className="h-4 w-4" aria-hidden="true" />
        Sign in
      </NavLink>
      <NavLink
        to="/register"
        className={({ isActive }) =>
          cn(
            "flex items-center gap-3 rounded-lg px-3 py-2 text-sm font-medium transition-colors",
            isActive
              ? "bg-zinc-800 text-emerald-400"
              : "text-zinc-400 hover:bg-zinc-800/50 hover:text-zinc-100"
          )
        }
      >
        <UserPlus className="h-4 w-4" aria-hidden="true" />
        Create account
      </NavLink>
    </div>
  );
}

function ConnectedAuthNav({ variant }: { variant: "sidebar" | "header" }) {
  const { data: user, isLoading } = useAuthQuery();
  const logoutMutation = useLogoutMutation();

  if (isLoading) {
    return variant === "header" ? (
      <span className="text-xs text-zinc-500">...</span>
    ) : (
      <div aria-hidden="true" className="h-9 animate-pulse rounded-lg bg-zinc-800/60" />
    );
  }

  if (!user) {
    return <AuthLinksFallback variant={variant} />;
  }

  if (variant === "header") {
    return (
      <div className="flex items-center gap-2">
        <NavLink
          to="/account"
          className={({ isActive }) =>
            cn(
              "flex items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-sm font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400",
              isActive
                ? "bg-zinc-800 text-emerald-400"
                : "text-zinc-300 hover:bg-zinc-800/50 hover:text-zinc-100"
            )
          }
        >
          <User className="h-4 w-4" aria-hidden="true" />
          <span className="max-w-28 truncate">{user.display_name}</span>
        </NavLink>
        <Button
          variant="ghost"
          className="px-2.5 py-1.5 text-xs"
          disabled={logoutMutation.isPending}
          onClick={() => logoutMutation.mutate()}
        >
          {logoutMutation.isPending ? "Signing out..." : "Sign out"}
        </Button>
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-2">
      <NavLink
        to="/account"
        className={({ isActive }) =>
          cn(
            "flex items-center gap-3 rounded-lg px-3 py-2 text-sm font-medium transition-colors",
            isActive
              ? "bg-zinc-800 text-emerald-400"
              : "text-zinc-200 hover:bg-zinc-800/50 hover:text-zinc-100"
          )
        }
      >
        <User className="h-4 w-4 shrink-0" aria-hidden="true" />
        <span className="truncate">{user.display_name}</span>
      </NavLink>
      <Button
        variant="ghost"
        className="w-full justify-start gap-3 px-3 py-2 text-zinc-400 hover:text-zinc-100"
        disabled={logoutMutation.isPending}
        onClick={() => logoutMutation.mutate()}
      >
        <LogOut className="h-4 w-4" aria-hidden="true" />
        <span>{logoutMutation.isPending ? "Signing out..." : "Sign out"}</span>
      </Button>
    </div>
  );
}

function AuthNavigation({ variant }: { variant: "sidebar" | "header" }) {
  const queryClient = useContext(QueryClientContext);
  if (!queryClient) {
    return <AuthLinksFallback variant={variant} />;
  }
  return <ConnectedAuthNav variant={variant} />;
}

export function AppShell() {
  return (
    <div className="flex min-h-screen flex-col bg-zinc-950 text-zinc-100">
      <div className="flex flex-1 overflow-hidden">
        <aside
          aria-label="Sidebar"
          className="hidden w-60 shrink-0 flex-col border-r border-zinc-800/80 bg-zinc-900/50 p-4 md:flex"
        >
          <div className="mb-6 flex items-center gap-2.5 px-2">
            <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-emerald-500/15 text-emerald-400">
              <Disc3 className="h-5 w-5" aria-hidden="true" />
            </div>
            <span className="text-lg font-bold tracking-tight text-zinc-50">TuneFlow</span>
          </div>

          <nav aria-label="Primary navigation" className="flex flex-col gap-1">
            {navItems.map(({ to, label, icon: Icon, end }) => (
              <NavLink
                key={to}
                to={to}
                end={end}
                className={({ isActive }) =>
                  cn(
                    "flex items-center gap-3 rounded-lg px-3 py-2 text-sm font-medium transition-colors",
                    isActive
                      ? "bg-zinc-800 text-emerald-400"
                      : "text-zinc-400 hover:bg-zinc-800/50 hover:text-zinc-100"
                  )
                }
              >
                <Icon className="h-4 w-4" aria-hidden="true" />
                {label}
              </NavLink>
            ))}

            <div className="mt-1 flex flex-col gap-1 pl-4">
              {librarySubNavItems.map(({ to, label, icon: Icon }) => (
                <NavLink
                  key={to}
                  to={to}
                  className={({ isActive }) =>
                    cn(
                      "flex items-center gap-3 rounded-lg px-3 py-1.5 text-sm font-medium transition-colors",
                      isActive
                        ? "bg-zinc-800 text-emerald-400"
                        : "text-zinc-400 hover:bg-zinc-800/50 hover:text-zinc-100"
                    )
                  }
                >
                  <Icon className="h-4 w-4 shrink-0" aria-hidden="true" />
                  {label}
                </NavLink>
              ))}
            </div>
          </nav>

          <nav aria-label="Account navigation" className="mt-auto border-t border-zinc-800/80 pt-4">
            <AuthNavigation variant="sidebar" />
          </nav>
        </aside>

        <div className="flex flex-1 flex-col overflow-y-auto">
          <header className="flex flex-wrap items-center justify-between gap-2 border-b border-zinc-800/80 px-4 py-3 md:hidden">
            <NavLink
              to="/"
              end
              className="flex items-center gap-2 rounded-lg focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400"
            >
              <Disc3 className="h-5 w-5 text-emerald-400" aria-hidden="true" />
              <span className="font-bold text-zinc-50">TuneFlow</span>
            </NavLink>

            <div className="flex flex-wrap items-center gap-1.5">
              <nav aria-label="Mobile navigation" className="flex items-center gap-1">
                {navItems.map(({ to, label, icon: Icon, end }) => (
                  <NavLink
                    key={to}
                    to={to}
                    end={end}
                    aria-label={label}
                    className={({ isActive }) =>
                      cn(
                        "flex items-center gap-1 rounded-lg px-2 py-1.5 text-xs font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400",
                        isActive
                          ? "bg-zinc-800 text-emerald-400"
                          : "text-zinc-400 hover:bg-zinc-800/50 hover:text-zinc-100"
                      )
                    }
                  >
                    <Icon className="h-3.5 w-3.5" aria-hidden="true" />
                    <span>{label}</span>
                  </NavLink>
                ))}
              </nav>
              <AuthNavigation variant="header" />
            </div>
          </header>

          <main className="flex-1 p-6">
            <ErrorBoundary>
              <Outlet />
            </ErrorBoundary>
          </main>
        </div>
      </div>

      <footer
        aria-label="Player shell"
        className="sticky bottom-0 z-20 border-t border-zinc-800/80 bg-zinc-900/95 px-6 py-3 backdrop-blur"
      >
        <PlayerBar />
      </footer>
    </div>
  );
}
