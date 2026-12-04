import { Route, Routes } from "react-router-dom";
import { AppShell } from "@/app/AppShell";

function FoundationHomePage() {
  return (
    <section className="mx-auto max-w-3xl space-y-4">
      <h1 className="text-3xl font-bold tracking-tight text-zinc-50">
        Welcome to TuneFlow
      </h1>
      <p className="text-zinc-400">
        Application shell initialized for Milestone M0. Catalog browsing, persistent
        audio playback, search, and playlists will be added in upcoming milestones.
      </p>
    </section>
  );
}

function PlaceholderRoute({ title }: { title: string }) {
  return (
    <section className="mx-auto max-w-3xl space-y-2">
      <h1 className="text-2xl font-semibold text-zinc-100">{title}</h1>
      <p className="text-sm text-zinc-400">Scheduled for an upcoming milestone.</p>
    </section>
  );
}

export function AppRoutes() {
  return (
    <Routes>
      <Route element={<AppShell />}>
        <Route path="/" element={<FoundationHomePage />} />
        <Route path="/search" element={<PlaceholderRoute title="Search" />} />
        <Route path="/library" element={<PlaceholderRoute title="Your Library" />} />
        <Route path="*" element={<PlaceholderRoute title="Page Not Found" />} />
      </Route>
    </Routes>
  );
}
