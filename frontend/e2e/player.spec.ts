import { expect, test, type Page } from "@playwright/test";

type AudioSnapshot = {
  count: number;
  paused: boolean;
  muted: boolean;
  volume: number;
  currentTime: number;
  duration: number;
  readyState: number;
  src: string;
};

async function getAudioSnapshot(page: Page): Promise<AudioSnapshot> {
  return page.evaluate(() => {
    const audios = document.querySelectorAll("audio");
    const audio = audios[0] as HTMLAudioElement | undefined;
    if (!audio) {
      return {
        count: 0,
        paused: true,
        muted: false,
        volume: 0,
        currentTime: 0,
        duration: 0,
        readyState: 0,
        src: "",
      };
    }
    return {
      count: audios.length,
      paused: audio.paused,
      muted: audio.muted,
      volume: audio.volume,
      currentTime: audio.currentTime,
      duration: Number.isFinite(audio.duration) ? audio.duration : 0,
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

test.describe("TuneFlow Real-Browser Audio Playback E2E", () => {
  test("1. user-triggered playback decodes and advances a real MP3", async ({ page }) => {
    const pageErrors: string[] = [];
    page.on("pageerror", (err) => pageErrors.push(err.message));

    await page.goto("/");
    await expect(page.getByText("Glass Skyline")).toBeVisible();

    await page.getByRole("button", { name: /^Play Glass Skyline$/i }).click();
    await waitForRealAudioPlayback(page);

    const snap = await getAudioSnapshot(page);
    expect(snap.duration).toBeGreaterThan(1);
    expect(pageErrors).toEqual([]);
  });

  test("2. pause and resume preserve and advance currentTime", async ({ page }) => {
    await page.goto("/");
    await page.getByRole("button", { name: /^Play Glass Skyline$/i }).click();
    await waitForRealAudioPlayback(page);

    const player = page.getByRole("region", { name: /music player/i });
    await player.getByRole("button", { name: /^Pause$/i }).click();

    await expect
      .poll(async () => (await getAudioSnapshot(page)).paused)
      .toBe(true);
    const pausedTime = (await getAudioSnapshot(page)).currentTime;

    await player.getByRole("button", { name: /^Play$/i }).click();
    await expect
      .poll(async () => {
        const s = await getAudioSnapshot(page);
        return !s.paused && s.currentTime > pausedTime + 0.1;
      })
      .toBe(true);
  });

  test("3. seeking moves to middle and near-end and continues playing", async ({ page }) => {
    await page.goto("/");
    await page.getByRole("button", { name: /^Play Glass Skyline$/i }).click();
    await waitForRealAudioPlayback(page);

    const initial = await getAudioSnapshot(page);
    expect(initial.duration).toBeGreaterThan(3);

    const seekSlider = page.getByRole("slider", { name: /seek audio position/i });
    const midpoint = Math.floor(initial.duration / 2);
    await seekSlider.fill(String(midpoint));

    await expect
      .poll(async () => (await getAudioSnapshot(page)).currentTime)
      .toBeGreaterThanOrEqual(midpoint - 1.5);

    const afterMid = (await getAudioSnapshot(page)).currentTime;
    await expect
      .poll(async () => (await getAudioSnapshot(page)).currentTime)
      .toBeGreaterThan(afterMid + 0.1);

    const nearEnd = Math.max(midpoint + 1, Math.floor(initial.duration - 1.5));
    await seekSlider.fill(String(nearEnd));
    await expect
      .poll(async () => (await getAudioSnapshot(page)).currentTime)
      .toBeGreaterThanOrEqual(nearEnd - 1.5);
  });

  test("4. volume slider and mute/unmute stay synchronized with audio element", async ({ page }) => {
    await page.goto("/");
    await page.getByRole("button", { name: /^Play Glass Skyline$/i }).click();
    await waitForRealAudioPlayback(page);

    const player = page.getByRole("region", { name: /music player/i });
    const volumeSlider = player.getByRole("slider", { name: /volume/i });
    await volumeSlider.fill("0.35");

    await expect
      .poll(async () => (await getAudioSnapshot(page)).volume)
      .toBeCloseTo(0.35, 1);

    await player.getByRole("button", { name: /^Mute$/i }).click();
    await expect
      .poll(async () => (await getAudioSnapshot(page)).muted)
      .toBe(true);

    await player.getByRole("button", { name: /^Unmute$/i }).click();
    await expect
      .poll(async () => {
        const s = await getAudioSnapshot(page);
        return !s.muted && Math.abs(s.volume - 0.35) < 0.05;
      })
      .toBe(true);
  });

  test("5. next and previous track transitions update audio and UI", async ({ page }) => {
    await page.goto("/");
    const player = page.getByRole("region", { name: /music player/i });

    await page.getByRole("button", { name: /^Play Glass Skyline$/i }).click();
    await waitForRealAudioPlayback(page);
    await expect(player).toContainText("Glass Skyline");
    const firstSrc = (await getAudioSnapshot(page)).src;

    await player.getByRole("button", { name: /next track/i }).click();
    await expect(player).not.toContainText("Glass Skyline");
    await expect
      .poll(async () => {
        const s = await getAudioSnapshot(page);
        return !s.paused && s.src !== firstSrc && s.currentTime > 0.1;
      })
      .toBe(true);

    await player.getByRole("button", { name: /previous track/i }).click();
    await expect(player).toContainText("Glass Skyline");
    await waitForRealAudioPlayback(page);
  });

  test("6. SPA route navigation preserves the single audio element and active playback", async ({
    page,
  }) => {
    await page.goto("/");
    await page.getByRole("button", { name: /^Play Glass Skyline$/i }).click();
    await waitForRealAudioPlayback(page);

    await page.evaluate(() => {
      (window as unknown as { __tfAudio?: Element | null }).__tfAudio =
        document.querySelector("audio");
    });
    const t0 = (await getAudioSnapshot(page)).currentTime;

    // Home -> Album
    await page.getByRole("link", { name: /Neon Horizons/i }).first().click();
    await expect(page).toHaveURL(/\/album\//);

    // Album -> Artist
    await page.getByRole("link", { name: /Mira Solis/i }).first().click();
    await expect(page).toHaveURL(/\/artist\//);

    // Artist -> Search (/library is protected by authentication)
    await page.getByRole("link", { name: /^Search$/i }).click();
    await expect(page).toHaveURL(/\/search/);

    const sameElement = await page.evaluate(() => {
      const audios = document.querySelectorAll("audio");
      const saved = (window as unknown as { __tfAudio?: Element | null }).__tfAudio;
      return audios.length === 1 && audios[0] === saved;
    });
    expect(sameElement).toBe(true);

    await expect
      .poll(async () => {
        const s = await getAudioSnapshot(page);
        return !s.paused && s.currentTime > t0;
      })
      .toBe(true);
  });

  test("7. HTTP 500 and network abort show error UI, preserve queue, and do not loop", async ({
    page,
  }) => {
    let playbackUrlCalls = 0;
    await page.route("**/api/v1/tracks/*/playback-url", async (route) => {
      playbackUrlCalls += 1;
      await route.continue();
    });

    await page.route("**/api/v1/media/stream*", async (route) => {
      await route.fulfill({ status: 500, body: "Internal Server Error" });
    });

    await page.goto("/");
    const player = page.getByRole("region", { name: /music player/i });
    await page.getByRole("button", { name: /^Play Glass Skyline$/i }).click();

    await expect(player.getByRole("alert")).toBeVisible();
    await expect(player.getByRole("button", { name: /retry/i })).toBeVisible();
    await expect(player).toContainText("Glass Skyline");
    expect(playbackUrlCalls).toBe(1);

    // Switch interception to network abort and click Retry
    await page.unroute("**/api/v1/media/stream*");
    await page.route("**/api/v1/media/stream*", async (route) => {
      await route.abort("failed");
    });

    await player.getByRole("button", { name: /retry/i }).click();
    await expect(player.getByRole("alert")).toBeVisible();
    await expect(player).toContainText("Glass Skyline");
    expect(playbackUrlCalls).toBe(2);
  });

  test("8. expired signed URL (HEAD 403) refreshes once and resumes real MP3 playback", async ({
    page,
  }) => {
    let playbackUrlCalls = 0;
    let failedUrl: string | null = null;
    let refreshedUrl: string | null = null;
    let sawGet403 = false;
    let sawHead403 = false;
    let sawRefreshedMedia2xx = false;

    await page.route("**/api/v1/media/stream*", async (route) => {
      const reqUrl = route.request().url();
      const method = route.request().method();
      const response = await route.fetch();
      if (failedUrl && reqUrl === failedUrl && response.status() === 403) {
        if (method === "GET") sawGet403 = true;
        if (method === "HEAD") sawHead403 = true;
      }
      if (
        refreshedUrl &&
        reqUrl === refreshedUrl &&
        (response.status() === 200 || response.status() === 206)
      ) {
        sawRefreshedMedia2xx = true;
      }
      await route.fulfill({ response });
    });

    await page.route("**/api/v1/tracks/*/playback-url", async (route) => {
      playbackUrlCalls += 1;
      const response = await route.fetch();
      const body = (await response.json()) as {
        track_id: string;
        url: string;
        expires_at: string;
        content_type: string;
        duration_ms: number;
      };

      if (playbackUrlCalls === 1) {
        const parsed = new URL(body.url);
        parsed.searchParams.set("exp", "1");
        parsed.searchParams.set("sig", "expired_test_signature");
        failedUrl = parsed.toString();
        body.url = failedUrl;
      } else if (playbackUrlCalls === 2) {
        refreshedUrl = body.url;
      }

      await route.fulfill({
        response,
        json: body,
      });
    });

    await page.goto("/");
    const player = page.getByRole("region", { name: /music player/i });
    await page.getByRole("button", { name: /^Play Glass Skyline$/i }).click();

    await waitForRealAudioPlayback(page);
    expect(sawGet403).toBe(true);
    expect(sawHead403).toBe(true);
    expect(playbackUrlCalls).toBe(2);
    expect(failedUrl).toBeTruthy();
    expect(refreshedUrl).toBeTruthy();
    expect(refreshedUrl).not.toBe(failedUrl);
    expect(sawRefreshedMedia2xx).toBe(true);
    await expect(player).toContainText("Glass Skyline");
    await expect(player.getByRole("button", { name: /next track/i })).toBeEnabled();
  });
});
