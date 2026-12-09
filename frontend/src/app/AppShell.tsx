import { Disc3, Home, Library, Search } from "lucide-react";
import { NavLink, Outlet } from "react-router-dom";
import { ErrorBoundary } from "@/app/ErrorBoundary";
import { PlayerBar } from "@/features/player/PlayerBar";
import { cn } from "@/shared/lib/utils";

const navItems = [
  { to: "/", label: "Home", icon: Home },
  { to: "/search", label: "Search", icon: Search },
  { to: "/library", label: "Library", icon: Library },
];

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
            {navItems.map(({ to, label, icon: Icon }) => (
              <NavLink
                key={to}
                to={to}
                end={to === "/"}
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
          </nav>
        </aside>

        <div className="flex flex-1 flex-col overflow-y-auto">
          <header className="flex items-center justify-between border-b border-zinc-800/80 px-6 py-4 md:hidden">
            <NavLink
              to="/"
              end
              className="flex items-center gap-2 rounded-lg focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400"
            >
              <Disc3 className="h-5 w-5 text-emerald-400" aria-hidden="true" />
              <span className="font-bold text-zinc-50">TuneFlow</span>
            </NavLink>

            <NavLink
              to="/search"
              aria-label="Search"
              className={({ isActive }) =>
                cn(
                  "flex items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-sm font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-emerald-400",
                  isActive
                    ? "bg-zinc-800 text-emerald-400"
                    : "text-zinc-400 hover:bg-zinc-800/50 hover:text-zinc-100"
                )
              }
            >
              <Search className="h-4 w-4" aria-hidden="true" />
              <span>Search</span>
            </NavLink>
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
