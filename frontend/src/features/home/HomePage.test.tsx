import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { HomePage } from "@/features/home/HomePage";

function renderHome() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter>
        <HomePage />
      </MemoryRouter>
    </QueryClientProvider>
  );
}

describe("HomePage", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("shows loading skeleton initially", () => {
    vi.stubGlobal("fetch", vi.fn().mockReturnValue(new Promise(() => {})));
    renderHome();
    expect(screen.getByLabelText(/loading catalog/i)).toBeInTheDocument();
  });

  it("shows empty state when no music is published", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({
        ok: true,
        json: async () => ({ featured_albums: [], recent_tracks: [], genres: [] }),
      })
    );
    renderHome();
    expect(await screen.findByText(/no published music yet/i)).toBeInTheDocument();
  });

  it("shows error state and retries on click", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce({
        ok: false,
        status: 500,
        json: async () => ({ error: { code: "server_error", message: "DB down", request_id: "1" } }),
      })
      .mockResolvedValueOnce({
        ok: true,
        json: async () => ({
          featured_albums: [
            {
              id: "alb-1",
              title: "Neon Horizons",
              album_type: "album",
              release_date: "2025-03-14",
              cover_url: null,
              artists: [{ id: "art-1", name: "Mira Solis", credit_role: "primary", artist_order: 0 }],
            },
          ],
          recent_tracks: [],
          genres: [{ id: "g-1", name: "Electronic", slug: "electronic" }],
        }),
      });
    vi.stubGlobal("fetch", fetchMock);

    renderHome();

    expect(await screen.findByRole("alert")).toHaveTextContent(/db down/i);
    fireEvent.click(screen.getByRole("button", { name: /retry/i }));
    expect(await screen.findByText("Neon Horizons")).toBeInTheDocument();
    expect(screen.getByText("Electronic")).toBeInTheDocument();
  });
});
