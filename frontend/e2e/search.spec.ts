import { expect, test, type Page } from "@playwright/test";

type AudioSnapshot = {
  count: number;
  paused: boolean;
  currentTime: number;
  readyState: number;
  src: string;
};

async function getAudioSnapshot(page: Page): Promise<AudioSnapshot> {
  return page.evaluate(() => {
    const audios = document.querySelectorAll("audio");
    const audio = audios[0] as HTMLAudioElement | undefined;
    if (!audio) {
      return { count: 0, paused: true, currentTime: 0, readyState: 0, src: "" };
    }
    return {
      count: audios.length,
      paused: audio.paused,
      currentTime: audio.currentTime,
      readyState: audio.readyState,
      src: audio.currentSrc || audio.src,
    };
  });
}

async function waitForRealAudioPlayback(page: Page) {
  await expect
    .poll(
      async () => {
        const snap = await getAudioSnapshot(page);
        return (
          snap.count === 1 &&
          !snap.paused &&
          snap.readyState >= 2 &&
          snap.src.includes("/api/v1/media/stream") &&
          snap.currentTime > 0.1
        );
      },
      { timeout: 15_000, message: "Expected real MP3 playback to advance currentTime" }
    )
    .toBe(true);
}

test.describe("TuneFlow Real-Browser Search E2E", () => {
  test("1. search page initializes cleanly without issuing empty API requests", async ({
    page,
  }) => {
    const pageErrors: string[] = [];
    const searchRequests: string[] = [];
    page.on("pageerror", (err) => pageErrors.push(err.message));
    page.on("request", (req) => {
      if (req.url().includes("/api/v1/search")) {
        searchRequests.push(req.url());
      }
    });

    await page.goto("/search");
    await expect(page.getByRole("heading", { name: "Search", exact: true })).toBeVisible();
    await expect(
      page.getByRole("searchbox", { name: /search tracks, albums, or artists/i })
    ).toBeVisible();
    await expect(page.getByRole("tablist", { name: /search categories/i })).toBeVisible();
    for (const label of ["All", "Tracks", "Albums", "Artists"]) {
      await expect(page.getByRole("tab", { name: label })).toBeVisible();
    }
    await expect(page.getByText(/search the catalog/i)).toBeVisible();
    await expect(page.getByRole("region", { name: /music player/i })).toBeVisible();
    await expect(page.getByRole("navigation", { name: /primary navigation/i })).toBeVisible();

    expect(searchRequests).toEqual([]);
    expect(pageErrors).toEqual([]);
  });

  test("2. real seeded searches work for artist, album, track, genre, and exclude drafts", async ({
    page,
  }) => {
    await page.goto("/search");
    const searchInput = page.getByRole("searchbox");

    // Artist search + navigation to /artist/:id
    await searchInput.fill("Mira Solis");
    await expect(page.getByRole("link", { name: "View artist Mira Solis" })).toBeVisible();
    await expect(page.getByRole("link", { name: "Neon Horizons" }).first()).toBeVisible();
    await expect(page.getByRole("button", { name: /^Play Glass Skyline$/i })).toBeVisible();
    await page.getByRole("link", { name: "View artist Mira Solis" }).click();
    await expect(page).toHaveURL(/\/artist\//);
    await expect(page.getByRole("heading", { name: "Mira Solis" })).toBeVisible();

    // Album search + navigation to /album/:id
    await page.goto("/search");
    await page.getByRole("searchbox").fill("Neon Horizons");
    await expect(page.getByRole("heading", { name: "Albums" })).toBeVisible();
    await page.getByRole("link", { name: "Neon Horizons" }).first().click();
    await expect(page).toHaveURL(/\/album\//);
    await expect(page.getByRole("heading", { name: "Neon Horizons" })).toBeVisible();

    // Track search
    await page.goto("/search");
    await page.getByRole("searchbox").fill("Glass Skyline");
    await expect(page.getByRole("button", { name: /^Play Glass Skyline$/i })).toBeVisible();

    // Genre search
    await page.getByRole("searchbox").fill("Electronic");
    await expect(page.getByRole("button", { name: /^Play Afterglow$/i })).toBeVisible();

    // Draft / archived exclusion
    await page.getByRole("searchbox").fill("Unreleased");
    await expect(page.getByText(/no results found for/i)).toBeVisible();
  });

  test("3. category tabs, View all, debounce, URL hydration, and Back/Forward history work", async ({
    page,
  }) => {
    const searchRequests: string[] = [];
    page.on("request", (req) => {
      if (req.url().includes("/api/v1/search")) {
        searchRequests.push(req.url());
      }
    });

    await page.goto("/search");
    const input = page.getByRole("searchbox");

    // Typing fast triggers a single debounced request (not 1 per keystroke)
    await input.pressSequentially("mira", { delay: 30 });
    await expect(page).toHaveURL(/\/search\?q=mira/);
    await expect(page.getByRole("button", { name: /view all \(7\)/i })).toBeVisible();
    expect(searchRequests.length).toBe(1);

    // View all switches to Tracks category with all 7 tracks
    await page.getByRole("button", { name: /view all \(7\)/i }).click();
    await expect(page).toHaveURL(/type=tracks/);
    await expect(page).toHaveURL(/page=1/);
    await expect(page.getByRole("tab", { name: "Tracks" })).toHaveAttribute(
      "aria-selected",
      "true"
    );
    await expect(page.getByText("Signal Drift (feat. Kaelen Vance)")).toBeVisible();

    // Switch to Albums and Artists tabs
    await page.getByRole("tab", { name: "Albums" }).click();
    await expect(page).toHaveURL(/type=albums/);
    await expect(page).toHaveURL(/page=1/);
    await expect(page.getByRole("link", { name: "Neon Horizons" }).first()).toBeVisible();

    await page.getByRole("tab", { name: "Artists" }).click();
    await expect(page).toHaveURL(/type=artists/);
    await expect(page.getByRole("link", { name: "View artist Mira Solis" })).toBeVisible();

    // Browser Back & Forward restore URL & UI state
    await page.goBack();
    await expect(page).toHaveURL(/type=albums/);
    await expect(page.getByRole("tab", { name: "Albums" })).toHaveAttribute(
      "aria-selected",
      "true"
    );

    await page.goForward();
    await expect(page).toHaveURL(/type=artists/);
    await expect(page.getByRole("tab", { name: "Artists" })).toHaveAttribute(
      "aria-selected",
      "true"
    );

    // Enter submits immediately; Clear removes q
    await input.fill("kaelen");
    await input.press("Enter");
    await expect(page).toHaveURL(/q=kaelen/);
    await expect(page).toHaveURL(/page=1/);
    await expect(page.getByRole("link", { name: "View artist Kaelen Vance" })).toBeVisible();

    await page.getByRole("button", { name: /clear search/i }).click();
    await expect(page).not.toHaveURL(/q=/);
    await expect(page.getByText(/search the catalog/i)).toBeVisible();

    // Direct URL hydration
    await page.goto("/search?q=mira&type=albums&page=1");
    await expect(page.getByRole("searchbox")).toHaveValue("mira");
    await expect(page.getByRole("tab", { name: "Albums" })).toHaveAttribute(
      "aria-selected",
      "true"
    );
    await expect(page.getByRole("link", { name: "Neon Horizons" }).first()).toBeVisible();
  });

  test("4. no-results, empty category, error recovery via Retry, and pagination URL controls work", async ({
    page,
  }) => {
    await page.goto("/search");
    const input = page.getByRole("searchbox");

    // No-results state against real backend
    await input.fill("zzzznonexistent");
    await expect(page.getByText(/no results found for/i)).toContainText("zzzznonexistent");

    // Category-empty state against real backend
    await input.fill("Glass Skyline");
    await expect(page.getByRole("button", { name: /^Play Glass Skyline$/i })).toBeVisible();
    await page.getByRole("tab", { name: "Artists" }).click();
    await expect(page.getByText(/no artists found for/i)).toBeVisible();

    // Controlled 500 error (covering initial fetch + TanStack Query retry: 1) -> Retry recovers against real backend
    let shouldFail = true;
    await page.route("**/api/v1/search*", async (route) => {
      if (shouldFail) {
        await route.fulfill({
          status: 500,
          contentType: "application/json",
          body: JSON.stringify({
            error: {
              code: "internal_server_error",
              message: "Search temporarily unavailable",
              request_id: "e2e-err",
            },
          }),
        });
        return;
      }
      await route.continue();
    });

    await page.goto("/search?q=Harbor+Lights");
    await expect(page.getByRole("alert")).toContainText(/search temporarily unavailable/i);
    shouldFail = false;
    await page.getByRole("button", { name: /retry/i }).click();
    await expect(page.getByRole("button", { name: /^Play Harbor Lights$/i })).toBeVisible();
    await page.unroute("**/api/v1/search*");

    // Multi-page pagination controls update URL (?page=2 -> ?page=1)
    await page.route("**/api/v1/search*", async (route) => {
      const reqUrl = new URL(route.request().url());
      const reqPage = Number(reqUrl.searchParams.get("page") ?? "1");
      const realResp = await route.fetch();
      const body = (await realResp.json()) as {
        tracks: { items: unknown[]; page: number; page_size: number; total: number };
      };
      body.tracks.total = 25;
      body.tracks.page = reqPage;
      await route.fulfill({ response: realResp, json: body });
    });

    await page.goto("/search?q=mira&type=tracks&page=1");
    await expect(page.getByText("Page 1 of 2")).toBeVisible();
    await page.getByRole("button", { name: /next page/i }).click();
    await expect(page).toHaveURL(/page=2/);
    await expect(page.getByText("Page 2 of 2")).toBeVisible();
    await page.getByRole("button", { name: /previous page/i }).click();
    await expect(page).toHaveURL(/page=1/);
    await page.unroute("**/api/v1/search*");

    // Clear a failed search cleanly
    await page.route("**/api/v1/search*", async (route) => {
      await route.fulfill({
        status: 500,
        contentType: "application/json",
        body: JSON.stringify({
          error: { code: "internal_server_error", message: "Backend down", request_id: "e2e-err2" },
        }),
      });
    });
    await page.goto("/search?q=broken");
    await expect(page.getByRole("alert")).toBeVisible();
    await page.getByRole("button", { name: /clear search/i }).click();
    await expect(page.getByText(/search the catalog/i)).toBeVisible();
    await page.unroute("**/api/v1/search*");
  });

  test("5. SEARCH -> PLAY -> ALBUM -> SEARCH -> ARTIST preserves the single audio DOM element", async ({
    page,
  }) => {
    const pageErrors: string[] = [];
    page.on("pageerror", (err) => pageErrors.push(err.message));

    await page.goto("/search");
    await page.getByRole("searchbox").fill("Glass Skyline");
    const playBtn = page.getByRole("button", { name: /^Play Glass Skyline$/i });
    await expect(playBtn).toBeVisible();
    await playBtn.click();

    await waitForRealAudioPlayback(page);
    await page.evaluate(() => {
      (window as unknown as { __tfAudio?: Element | null }).__tfAudio =
        document.querySelector("audio");
    });
    const t0 = (await getAudioSnapshot(page)).currentTime;

    // Search -> Album
    await page.getByRole("link", { name: "Neon Horizons" }).first().click();
    await expect(page).toHaveURL(/\/album\//);
    await expect(page.getByRole("heading", { name: "Neon Horizons" })).toBeVisible();

    await expect
      .poll(async () => {
        const s = await getAudioSnapshot(page);
        return !s.paused && s.currentTime > t0;
      })
      .toBe(true);

    // Album -> Search (via browser back to preserve ?q= or nav)
    await page.goBack();
    await expect(page).toHaveURL(/\/search/);
    await expect(page.getByRole("searchbox")).toHaveValue("Glass Skyline");

    // Search for Mira Solis -> Artist
    await page.getByRole("searchbox").fill("Mira Solis");
    const artistLink = page.getByRole("link", { name: "View artist Mira Solis" });
    await expect(artistLink).toBeVisible();
    await artistLink.click();
    await expect(page).toHaveURL(/\/artist\//);
    await expect(page.getByRole("heading", { name: "Mira Solis" })).toBeVisible();

    const sameElement = await page.evaluate(() => {
      const audios = document.querySelectorAll("audio");
      const saved = (window as unknown as { __tfAudio?: Element | null }).__tfAudio;
      return audios.length === 1 && audios[0] === saved;
    });
    expect(sameElement).toBe(true);

    const finalSnap = await getAudioSnapshot(page);
    expect(finalSnap.paused).toBe(false);
    expect(finalSnap.currentTime).toBeGreaterThan(t0);
    expect(pageErrors).toEqual([]);
  });

  test("6. responsive layout (375px, 768px, 1280px), mobile nav, and keyboard tabs work", async ({
    page,
  }) => {
    await page.goto("/search?q=mira");
    await expect(page.getByRole("heading", { name: "Tracks" })).toBeVisible();

    // Mobile: 375px
    await page.setViewportSize({ width: 375, height: 700 });
    await expect(page.locator('header a[href="/search"]')).toBeVisible();
    await expect(page.getByRole("region", { name: /music player/i })).toBeVisible();
    const mobileOverflow = await page.evaluate(
      () => document.documentElement.scrollWidth > window.innerWidth
    );
    expect(mobileOverflow).toBe(false);

    // Tablet: 768px
    await page.setViewportSize({ width: 768, height: 900 });
    await expect(page.getByRole("navigation", { name: /primary navigation/i })).toBeVisible();
    const tabletOverflow = await page.evaluate(
      () => document.documentElement.scrollWidth > window.innerWidth
    );
    expect(tabletOverflow).toBe(false);

    // Desktop: 1280px
    await page.setViewportSize({ width: 1280, height: 800 });
    const desktopOverflow = await page.evaluate(
      () => document.documentElement.scrollWidth > window.innerWidth
    );
    expect(desktopOverflow).toBe(false);

    // Keyboard navigation across category tabs
    const allTab = page.getByRole("tab", { name: "All" });
    await allTab.focus();
    await page.keyboard.press("ArrowRight");
    await expect(page.getByRole("tab", { name: "Tracks" })).toBeFocused();
    await expect(page.getByRole("tab", { name: "Tracks" })).toHaveAttribute(
      "aria-selected",
      "true"
    );
    await page.keyboard.press("End");
    await expect(page.getByRole("tab", { name: "Artists" })).toBeFocused();
    await page.keyboard.press("Home");
    await expect(allTab).toBeFocused();
  });
});
