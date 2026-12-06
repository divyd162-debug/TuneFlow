import { render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { App } from "@/app/App";

describe("App shell smoke test", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("renders the TuneFlow foundation shell without crashing", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({
        ok: true,
        json: async () => ({ featured_albums: [], recent_tracks: [], genres: [] }),
      })
    );

    render(<App />);
    expect(screen.getByRole("navigation", { name: /primary navigation/i })).toBeInTheDocument();
    expect(screen.getByRole("region", { name: /music player/i })).toBeInTheDocument();
    expect(await screen.findByText(/no published music yet/i)).toBeInTheDocument();
  });
});
