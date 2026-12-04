import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AlbumPage } from "@/features/catalog/AlbumPage";
import { ArtistPage } from "@/features/catalog/ArtistPage";

function renderWithRoute(initialEntry: string) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[initialEntry]}>
        <Routes>
          <Route path="/album/:albumId" element={<AlbumPage />} />
          <Route path="/artist/:artistId" element={<ArtistPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>
  );
}

describe("AlbumPage and ArtistPage", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("renders multi-artist album detail and ordered tracks", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({
        ok: true,
        json: async () => ({
          id: "alb-2",
          title: "Midnight Frequencies",
          album_type: "ep",
          release_date: "2025-07-22",
          cover_url: null,
          artists: [
            { id: "art-1", name: "Mira Solis", credit_role: "primary", artist_order: 0 },
            { id: "art-2", name: "Kaelen Vance", credit_role: "primary", artist_order: 1 },
          ],
          tracks: [
            {
              id: "trk-5",
              title: "Tape Static",
              duration_ms: 176000,
              track_number: 1,
              disc_number: 1,
              is_explicit: false,
              artwork_url: null,
              album: { id: "alb-2", title: "Midnight Frequencies", cover_url: null },
              artists: [
                { id: "art-1", name: "Mira Solis", credit_role: "primary", artist_order: 0 },
              ],
              genres: [],
            },
          ],
        }),
      })
    );

    renderWithRoute("/album/alb-2");
    expect(await screen.findByRole("heading", { name: "Midnight Frequencies" })).toBeInTheDocument();
    expect(screen.getByText("Tape Static")).toBeInTheDocument();
    expect(screen.getByText("2:56")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Kaelen Vance" })).toHaveAttribute(
      "href",
      "/artist/art-2"
    );
  });

  it("renders artist error state when API returns 404", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({
        ok: false,
        status: 404,
        json: async () => ({
          error: { code: "artist_not_found", message: "Artist not found", request_id: "r1" },
        }),
      })
    );

    renderWithRoute("/artist/missing-id");
    expect(await screen.findByRole("alert")).toHaveTextContent(/artist not found/i);
  });
});
