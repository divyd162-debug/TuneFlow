import { Route, Routes } from "react-router-dom";
import { AppShell } from "@/app/AppShell";
import { AccountPage } from "@/features/auth/AccountPage";
import { LoginPage } from "@/features/auth/LoginPage";
import { ProtectedRoute } from "@/features/auth/ProtectedRoute";
import { RegisterPage } from "@/features/auth/RegisterPage";
import { AlbumPage } from "@/features/catalog/AlbumPage";
import { ArtistPage } from "@/features/catalog/ArtistPage";
import { HomePage } from "@/features/home/HomePage";
import { LibraryPage } from "@/features/library/LibraryPage";
import { LikedTracksPage } from "@/features/library/LikedTracksPage";
import { PlaylistDetailPage } from "@/features/library/PlaylistDetailPage";
import { RecentlyPlayedPage } from "@/features/library/RecentlyPlayedPage";
import { SearchPage } from "@/features/search/SearchPage";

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
        <Route path="/" element={<HomePage />} />
        <Route path="/album/:albumId" element={<AlbumPage />} />
        <Route path="/artist/:artistId" element={<ArtistPage />} />
        <Route path="/search" element={<SearchPage />} />
        <Route path="/playlist/:playlistId" element={<PlaylistDetailPage />} />
        <Route path="/login" element={<LoginPage />} />
        <Route path="/register" element={<RegisterPage />} />
        <Route element={<ProtectedRoute />}>
          <Route path="/account" element={<AccountPage />} />
          <Route path="/library" element={<LibraryPage />} />
          <Route path="/liked" element={<LikedTracksPage />} />
          <Route path="/recently-played" element={<RecentlyPlayedPage />} />
        </Route>
        <Route path="*" element={<PlaceholderRoute title="Page Not Found" />} />
      </Route>
    </Routes>
  );
}
