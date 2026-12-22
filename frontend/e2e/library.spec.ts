import { execFileSync } from "node:child_process";
import { existsSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { expect, test, type Page, type Response } from "@playwright/test";

const CURRENT_DIR = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(CURRENT_DIR, "../..");
const DB_FIXTURE_SCRIPT = path.resolve(CURRENT_DIR, "helpers/db_fixture.py");
const PYTHON_BIN =
  process.env.E2E_PYTHON_BIN ??
  (existsSync(path.join(REPO_ROOT, "backend/.venv/bin/python"))
    ? path.join(REPO_ROOT, "backend/.venv/bin/python")
    : "python");

const API_BASE_URL =
  process.env.PLAYWRIGHT_API_BASE_URL ?? "http://api.tuneflow.test:8000/api/v1";
const EXPECTED_SPA_ORIGIN = new URL(
  process.env.PLAYWRIGHT_BASE_URL ?? "http://app.tuneflow.test:5173"
).origin;
const API_HOSTNAME = new URL(API_BASE_URL).hostname;
const IS_SUBDOMAIN_TOPOLOGY = new URL(EXPECTED_SPA_ORIGIN).hostname !== API_HOSTNAME;

const RUN_PREFIX = `e2e-lib-${Date.now()}-${Math.floor(Math.random() * 100_000)}`;
const TEST_PASSWORD = "  Correct Horse Battery 2026! ";

const TRACK_ONE = "Glass Skyline";
const TRACK_TWO = "Signal Drift (feat. Kaelen Vance)";

type AudioSnapshot = {
  count: number;
  paused: boolean;
  currentTime: number;
  duration: number;
  readyState: number;
  src: string;
};

type PlayEventRecordResponse = {
  recorded: boolean;
  reason: "recorded" | "deduplicated" | "below_threshold";
  event: {
    id: string;
    track_id: string;
    played_ms: number;
    source: string | null;
  } | null;
};

type PlaylistDetailResponse = {
  id: string;
  owner_id: string;
  owner_display_name: string;
  name: string;
  description: string | null;
  visibility: "private" | "public";
  is_owner: boolean;
  track_count: number;
  tracks: Array<{ track: { id: string; title: string }; position: number }>;
};

function uniqueEmail(tag: string): string {
  return `${RUN_PREFIX}-${tag}@example.com`;
}

function uniqueLabel(label: string): string {
  return `${label} ${RUN_PREFIX.slice(-6)}`;
}

function runDbFixture<T>(payload: Record<string, unknown>): T {
  const stdout = execFileSync(PYTHON_BIN, [DB_FIXTURE_SCRIPT], {
    input: JSON.stringify(payload),
    encoding: "utf8",
    env: { ...process.env },
  });
  return JSON.parse(stdout.trim()) as T;
}

function seedListener(tag: string, displayName: string): string {
  const email = uniqueEmail(tag);
  runDbFixture({
    action: "seed-user",
    email,
    password: TEST_PASSWORD,
    display_name: displayName,
    role: "listener",
  });
  return email;
}

function computePlayThresholdMs(durationMs: number): number {
  if (durationMs < 1_000) {
    return durationMs;
  }
  return Math.min(30_000, Math.max(1_000, Math.floor(durationMs / 2)));
}

function attachRuntimeGuards(page: Page): {
  pageErrors: string[];
  dialogs: string[];
} {
  const pageErrors: string[] = [];
  const dialogs: string[] = [];
  page.on("pageerror", (err) => pageErrors.push(err.message));
  page.on("dialog", async (dialog) => {
    dialogs.push(`${dialog.type()}: ${dialog.message()}`);
    await dialog.dismiss();
  });
  return { pageErrors, dialogs };
}

function assertPrivateNoStoreHeaders(response: Response): void {
  const cacheControl = response.headers()["cache-control"] ?? "";
  const pragma = response.headers()["pragma"] ?? "";
  expect(cacheControl.toLowerCase()).toContain("private");
  expect(cacheControl.toLowerCase()).toContain("no-store");
  expect(pragma.toLowerCase()).toBe("no-cache");
}

async function assertNonDisclosingPlaylistNotFound(
  response: Response,
  forbiddenSubstrings: readonly string[]
): Promise<void> {
  expect(response.status()).toBe(404);
  assertPrivateNoStoreHeaders(response);
  const rawBody = await response.text();
  const parsed = JSON.parse(rawBody) as {
    error?: { code?: string; message?: string };
    [key: string]: unknown;
  };
  expect(Object.keys(parsed)).toEqual(["error"]);
  expect(parsed.error?.code).toBe("playlist_not_found");
  expect(parsed.error?.message).toBe("Playlist not found");
  for (const forbidden of forbiddenSubstrings) {
    expect(rawBody).not.toContain(forbidden);
  }
}

async function assertBrowserStorageAndCookiesClean(page: Page): Promise<void> {
  const state = await page.evaluate(() => ({
    cookie: document.cookie,
    localLen: window.localStorage.length,
    sessionLen: window.sessionStorage.length,
  }));
  expect(state.cookie).not.toContain("tuneflow_session");
  expect(state.cookie).not.toContain("tuneflow_csrf");
  expect(state.cookie).not.toContain("tuneflow_preauth_nonce");
  expect(state.localLen).toBe(0);
  expect(state.sessionLen).toBe(0);
}

async function registerUserViaUi(
  page: Page,
  opts: { email: string; displayName: string }
): Promise<void> {
  await page.goto("/register");
  await expect(page.getByRole("heading", { name: /create an account/i })).toBeVisible();
  await page.getByLabel(/display name/i).fill(opts.displayName);
  await page.getByLabel(/email address/i).fill(opts.email);
  await page.getByLabel(/^password$/i).fill(TEST_PASSWORD);

  const registerPromise = page.waitForResponse(
    (res) => res.url().endsWith("/auth/register") && res.request().method() === "POST"
  );
  await page.getByRole("button", { name: /create account/i }).click();
  const registerRes = await registerPromise;
  expect(registerRes.status()).toBe(201);
  expect(registerRes.request().headers()["x-csrf-token"]).toBeTruthy();

  await expect(
    page
      .getByRole("complementary", { name: /sidebar/i })
      .getByRole("link", { name: opts.displayName })
  ).toBeVisible();
}

async function loginUserViaUi(
  page: Page,
  opts: { email: string; displayName: string }
): Promise<void> {
  await page.goto("/login");
  await page.getByLabel(/email address/i).fill(opts.email);
  await page.getByLabel(/^password$/i).fill(TEST_PASSWORD);

  const loginPromise = page.waitForResponse(
    (res) => res.url().endsWith("/auth/login") && res.request().method() === "POST"
  );
  await page.getByRole("button", { name: /^sign in$/i }).click();
  const loginRes = await loginPromise;
  expect(loginRes.status()).toBe(200);
  expect(loginRes.request().headers()["x-csrf-token"]).toBeTruthy();

  await expect(
    page
      .getByRole("complementary", { name: /sidebar/i })
      .getByRole("link", { name: opts.displayName })
  ).toBeVisible();
}

async function createPlaylistViaUi(
  page: Page,
  opts: { name: string; description?: string; visibility?: "private" | "public" }
): Promise<string> {
  if (!page.url().endsWith("/library")) {
    await page
      .getByRole("complementary", { name: /sidebar/i })
      .getByRole("link", { name: /^Library$/i })
      .click();
    await expect(page).toHaveURL(/\/library/);
  }
  await expect(page.getByRole("heading", { name: "Your Library" })).toBeVisible();

  await page.getByLabel(/^Playlist name$/i).fill(opts.name);
  if (opts.description !== undefined) {
    await page.getByLabel(/^Description/i).fill(opts.description);
  }
  if (opts.visibility) {
    await page.getByLabel(/^Visibility$/i).selectOption(opts.visibility);
  }

  const createPromise = page.waitForResponse(
    (res) => res.url().endsWith("/playlists") && res.request().method() === "POST"
  );
  await page.getByRole("button", { name: /^Create playlist$/i }).click();
  const createRes = await createPromise;
  expect(createRes.status()).toBe(201);
  expect(createRes.request().headers()["x-csrf-token"]).toBeTruthy();
  const created = (await createRes.json()) as PlaylistDetailResponse;

  const statusBanner = page.getByRole("status");
  await expect(statusBanner).toContainText(`Created playlist ${opts.name}`);
  return created.id;
}

async function addTrackToPlaylistViaMenu(
  page: Page,
  opts: { trackTitle: string; playlistId: string; playlistName: string }
): Promise<{ status: number; trackId: string | null }> {
  const trigger = page.getByRole("button", { name: `Add ${opts.trackTitle} to playlist` });
  await expect(trigger).toBeVisible();
  await trigger.click();

  const menu = page.getByRole("menu", { name: `Playlists for ${opts.trackTitle}` });
  const item = menu.getByRole("menuitem").filter({ hasText: opts.playlistName });
  await expect(item).toBeVisible();

  const addPromise = page.waitForResponse(
    (res) =>
      res.url().endsWith(`/playlists/${opts.playlistId}/tracks`) &&
      res.request().method() === "POST"
  );
  await item.click();
  const addRes = await addPromise;
  expect(addRes.request().headers()["x-csrf-token"]).toBeTruthy();

  let trackId: string | null = null;
  if (addRes.status() === 201) {
    const body = (await addRes.json()) as { track: { id: string } };
    trackId = body.track.id;
    await expect(page.getByRole("status").filter({ hasText: `Added to ${opts.playlistName}` })).toBeVisible();
  }

  await page.getByRole("button", { name: "Close playlist menu" }).click();
  await expect(menu).toBeHidden();
  return { status: addRes.status(), trackId };
}

async function getPlaylistTrackOrder(page: Page): Promise<string[]> {
  const section = page.getByRole("region", { name: "Playlist tracks" });
  return section
    .getByRole("button", { name: /^(?:Play|Pause) / })
    .evaluateAll((buttons) =>
      buttons.map((btn) => (btn.getAttribute("aria-label") ?? "").replace(/^(?:Play|Pause) /, ""))
    );
}

async function getAudioSnapshot(page: Page): Promise<AudioSnapshot> {
  return page.evaluate(() => {
    const audios = document.querySelectorAll("audio");
    const audio = audios[0] as HTMLAudioElement | undefined;
    if (!audio) {
      return {
        count: 0,
        paused: true,
        currentTime: 0,
        duration: 0,
        readyState: 0,
        src: "",
      };
    }
    return {
      count: audios.length,
      paused: audio.paused,
      currentTime: audio.currentTime,
      duration: Number.isFinite(audio.duration) ? audio.duration : 0,
      readyState: audio.readyState,
      src: audio.currentSrc || audio.src,
    };
  });
}

async function waitForRealAudioPlayback(page: Page): Promise<void> {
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
      { timeout: 15_000, message: "Expected real MP3 playback to decode and advance currentTime" }
    )
    .toBe(true);
}

async function fetchCsrfTokenInPage(page: Page): Promise<string> {
  return page.evaluate(async (apiUrl) => {
    const res = await fetch(`${apiUrl}/auth/csrf`, { credentials: "include", cache: "no-store" });
    if (!res.ok) {
      throw new Error(`Failed to fetch CSRF token: HTTP ${res.status}`);
    }
    return ((await res.json()) as { csrf_token: string }).csrf_token;
  }, API_BASE_URL);
}

async function bestEffortDeletePlaylist(page: Page, playlistId: string): Promise<void> {
  try {
    const csrfToken = await fetchCsrfTokenInPage(page);
    await page.evaluate(
      async ({ apiUrl, id, token }) => {
        await fetch(`${apiUrl}/playlists/${id}`, {
          method: "DELETE",
          credentials: "include",
          headers: { "X-CSRF-Token": token },
        });
      },
      { apiUrl: API_BASE_URL, id: playlistId, token: csrfToken }
    );
  } catch {
    // Best-effort cleanup when a session may already be closed/revoked.
  }
}

test.describe("TuneFlow M5.6 Library, Playlists & Listening History E2E", () => {
  test("1. registration via UI, liking a track, /liked reload persistence, and unlike cleanup", async ({
    page,
  }) => {
    expect(IS_SUBDOMAIN_TOPOLOGY).toBe(true);
    const { pageErrors, dialogs } = attachRuntimeGuards(page);

    const email = uniqueEmail("register-like");
    await registerUserViaUi(page, { email, displayName: "Mira Library" });
    await expect(page.getByText(TRACK_ONE)).toBeVisible();

    const likeBtn = page.getByRole("button", { name: `Like ${TRACK_ONE}` });
    await expect(likeBtn).toBeEnabled();
    await expect(likeBtn).toHaveAttribute("aria-pressed", "false");

    const likePromise = page.waitForResponse(
      (res) => res.url().includes("/me/liked-tracks/") && res.request().method() === "PUT"
    );
    await likeBtn.click();
    const likeRes = await likePromise;
    expect(likeRes.status()).toBe(204);
    expect(likeRes.request().headers()["x-csrf-token"]).toBeTruthy();

    const unlikeBtn = page.getByRole("button", { name: `Unlike ${TRACK_ONE}` });
    await expect(unlikeBtn).toHaveAttribute("aria-pressed", "true");

    const sidebar = page.getByRole("complementary", { name: /sidebar/i });
    const likedListPromise = page.waitForResponse(
      (res) =>
        res.url().includes("/me/liked-tracks?") && res.request().method() === "GET"
    );
    await sidebar.getByRole("link", { name: /^Liked Tracks$/i }).click();
    const likedListRes = await likedListPromise;
    expect(likedListRes.status()).toBe(200);
    assertPrivateNoStoreHeaders(likedListRes);

    await expect(page).toHaveURL(/\/liked/);
    await expect(page.getByText("1 saved track")).toBeVisible();
    await expect(page.getByRole("region", { name: "Liked tracks list" })).toContainText(TRACK_ONE);

    await page.reload();
    await expect(page.getByText("1 saved track")).toBeVisible();
    await expect(page.getByRole("region", { name: "Liked tracks list" })).toContainText(TRACK_ONE);

    const unlikePromise = page.waitForResponse(
      (res) => res.url().includes("/me/liked-tracks/") && res.request().method() === "DELETE"
    );
    await page.getByRole("button", { name: `Unlike ${TRACK_ONE}` }).click();
    const unlikeRes = await unlikePromise;
    expect(unlikeRes.status()).toBe(204);
    expect(unlikeRes.request().headers()["x-csrf-token"]).toBeTruthy();

    await expect(page.getByText("No liked tracks yet")).toBeVisible();
    await page.reload();
    await expect(page.getByText("No liked tracks yet")).toBeVisible();

    await assertBrowserStorageAndCookiesClean(page);
    expect(dialogs).toEqual([]);
    expect(pageErrors).toEqual([]);
  });

  test("2. playlist CRUD, track addition, Move Down/Up reorder persistence, removal, and accessible delete confirmation", async ({
    page,
  }) => {
    const { pageErrors, dialogs } = attachRuntimeGuards(page);
    const email = seedListener("playlist-crud", "Playlist Owner");
    let playlistId = "";
    let playlistDeleted = false;

    try {
      await loginUserViaUi(page, { email, displayName: "Playlist Owner" });

      const initialName = uniqueLabel("Night Drive");
      const updatedName = uniqueLabel("Night Drive Deluxe");
      playlistId = await createPlaylistViaUi(page, {
        name: initialName,
        description: "Initial late-night selection",
        visibility: "private",
      });

      await page.reload();
      await expect(page.getByRole("link", { name: new RegExp(initialName) })).toBeVisible();
      await expect(page.getByText("0 tracks")).toBeVisible();

      // Add two published tracks from Home via the reusable AddToPlaylistMenu.
      await page
        .getByRole("complementary", { name: /sidebar/i })
        .getByRole("link", { name: /^Home$/i })
        .click();
      await expect(page.getByText(TRACK_ONE)).toBeVisible();
      await expect(page.getByText(TRACK_TWO)).toBeVisible();

      const add1 = await addTrackToPlaylistViaMenu(page, {
        trackTitle: TRACK_ONE,
        playlistId,
        playlistName: initialName,
      });
      expect(add1.status).toBe(201);

      const add2 = await addTrackToPlaylistViaMenu(page, {
        trackTitle: TRACK_TWO,
        playlistId,
        playlistName: initialName,
      });
      expect(add2.status).toBe(201);

      // Duplicate add surfaces a 409 error alert cleanly inside the menu.
      const dupTrigger = page.getByRole("button", { name: `Add ${TRACK_ONE} to playlist` });
      await dupTrigger.click();
      const dupMenu = page.getByRole("menu", { name: `Playlists for ${TRACK_ONE}` });
      const dupAddPromise = page.waitForResponse(
        (res) =>
          res.url().endsWith(`/playlists/${playlistId}/tracks`) && res.request().method() === "POST"
      );
      await dupMenu.getByRole("menuitem").filter({ hasText: initialName }).click();
      expect((await dupAddPromise).status()).toBe(409);
      await expect(page.getByRole("alert").filter({ hasText: /already in/i })).toBeVisible();
      await page.getByRole("button", { name: "Close playlist menu" }).click();

      // Navigate to playlist detail and verify initial track ordering.
      await page
        .getByRole("complementary", { name: /sidebar/i })
        .getByRole("link", { name: /^Library$/i })
        .click();
      await page.getByRole("link", { name: new RegExp(initialName) }).click();
      await expect(page).toHaveURL(new RegExp(`/playlist/${playlistId}$`));
      await expect(page.getByRole("heading", { name: initialName })).toBeVisible();
      await expect.poll(() => getPlaylistTrackOrder(page)).toEqual([TRACK_ONE, TRACK_TWO]);

      // Move track one down and verify order persists across full reload.
      const moveDownPromise = page.waitForResponse(
        (res) =>
          res.url().endsWith(`/playlists/${playlistId}/tracks/order`) &&
          res.request().method() === "PUT"
      );
      await page.getByRole("button", { name: `Move ${TRACK_ONE} down` }).click();
      const moveDownRes = await moveDownPromise;
      expect(moveDownRes.status()).toBe(200);
      expect(moveDownRes.request().headers()["x-csrf-token"]).toBeTruthy();
      await expect(page.getByRole("status")).toContainText("Playlist order updated.");
      await expect.poll(() => getPlaylistTrackOrder(page)).toEqual([TRACK_TWO, TRACK_ONE]);

      await page.reload();
      await expect.poll(() => getPlaylistTrackOrder(page)).toEqual([TRACK_TWO, TRACK_ONE]);

      // Move track one back up (reload persistence verified after the metadata edit below).
      const moveUpPromise = page.waitForResponse(
        (res) =>
          res.url().endsWith(`/playlists/${playlistId}/tracks/order`) &&
          res.request().method() === "PUT"
      );
      await page.getByRole("button", { name: `Move ${TRACK_ONE} up` }).click();
      const moveUpRes = await moveUpPromise;
      expect(moveUpRes.status()).toBe(200);
      expect(moveUpRes.request().headers()["x-csrf-token"]).toBeTruthy();
      await expect.poll(() => getPlaylistTrackOrder(page)).toEqual([TRACK_ONE, TRACK_TWO]);

      // Edit metadata (name + description) and verify reload persistence.
      await page.getByRole("button", { name: /^Edit details$/i }).click();
      await page.getByLabel(/^Playlist name$/i).fill(updatedName);
      await page.getByLabel(/^Description/i).fill("Updated description after reorder");
      const patchPromise = page.waitForResponse(
        (res) => res.url().endsWith(`/playlists/${playlistId}`) && res.request().method() === "PATCH"
      );
      await page.getByRole("button", { name: /^Save changes$/i }).click();
      const patchRes = await patchPromise;
      expect(patchRes.status()).toBe(200);
      expect(patchRes.request().headers()["x-csrf-token"]).toBeTruthy();
      await expect(page.getByRole("status")).toContainText("Playlist updated.");

      await page.reload();
      await expect(page.getByRole("heading", { name: updatedName })).toBeVisible();
      await expect(page.getByText("Updated description after reorder")).toBeVisible();
      await expect.poll(() => getPlaylistTrackOrder(page)).toEqual([TRACK_ONE, TRACK_TWO]);

      // Remove second track and verify persistence.
      const removePromise = page.waitForResponse(
        (res) =>
          res.url().includes(`/playlists/${playlistId}/tracks/`) &&
          res.request().method() === "DELETE"
      );
      await page.getByRole("button", { name: `Remove ${TRACK_TWO} from playlist` }).click();
      const removeRes = await removePromise;
      expect(removeRes.status()).toBe(204);
      expect(removeRes.request().headers()["x-csrf-token"]).toBeTruthy();
      await expect(page.getByRole("status")).toContainText(`Removed "${TRACK_TWO}" from playlist.`);
      await expect(page.getByText(/1 track/)).toBeVisible();

      await page.reload();
      await expect.poll(() => getPlaylistTrackOrder(page)).toEqual([TRACK_ONE]);

      // Accessible inline delete confirmation: initial focus on Cancel, Escape dismiss + focus restore, click Cancel, then Confirm delete.
      const deleteTrigger = page.getByRole("button", { name: /^Delete playlist$/i });
      const dialog = page.getByRole("alertdialog");
      const cancelBtn = dialog.getByRole("button", { name: /^Cancel$/i });

      await deleteTrigger.click();
      await expect(dialog).toBeVisible();
      await expect(cancelBtn).toBeFocused();
      await page.keyboard.press("Escape");
      await expect(dialog).toBeHidden();
      await expect(deleteTrigger).toBeFocused();
      await expect(page.getByRole("heading", { name: updatedName })).toBeVisible();

      await deleteTrigger.click();
      await expect(dialog).toBeVisible();
      await expect(cancelBtn).toBeFocused();
      await cancelBtn.click();
      await expect(dialog).toBeHidden();
      await expect(deleteTrigger).toBeFocused();
      await expect(page.getByRole("heading", { name: updatedName })).toBeVisible();

      await deleteTrigger.click();
      await expect(dialog).toBeVisible();
      const deletePromise = page.waitForResponse(
        (res) => res.url().endsWith(`/playlists/${playlistId}`) && res.request().method() === "DELETE"
      );
      await dialog.getByRole("button", { name: /^Confirm delete$/i }).click();
      const deleteRes = await deletePromise;
      expect(deleteRes.status()).toBe(204);
      expect(deleteRes.request().headers()["x-csrf-token"]).toBeTruthy();
      playlistDeleted = true;

      await expect(page).toHaveURL(/\/library/);
      await expect(page.getByRole("heading", { name: "Your Library" })).toBeVisible();
      await page.reload();
      await expect(page.getByText("No playlists yet")).toBeVisible();

      const missingResPromise = page.waitForResponse(
        (res) => res.url().endsWith(`/playlists/${playlistId}`) && res.request().method() === "GET"
      );
      await page.goto(`/playlist/${playlistId}`);
      const missingRes = await missingResPromise;
      expect(missingRes.status()).toBe(404);
      assertPrivateNoStoreHeaders(missingRes);
      await expect(page.getByText("Playlist not found")).toBeVisible();

      await assertBrowserStorageAndCookiesClean(page);
      expect(dialogs).toEqual([]);
      expect(pageErrors).toEqual([]);
    } finally {
      if (playlistId && !playlistDeleted) {
        await bestEffortDeletePlaylist(page, playlistId);
      }
    }
  });

  test("3. public playlist sharing in fresh anonymous context plus User B private 404 and public 403 enforcement", async ({
    browser,
  }) => {
    const ownerEmail = seedListener("share-owner", "Share Owner");
    const otherEmail = seedListener("share-other", "Other Listener");
    const privateName = uniqueLabel("Owner Private Mix");
    const publicName = uniqueLabel("Shared Public Mix");

    const ownerCtx = await browser.newContext();
    const ownerPage = await ownerCtx.newPage();
    const ownerGuards = attachRuntimeGuards(ownerPage);
    let privateId = "";
    let publicId = "";
    let ownerId = "";

    try {
      await loginUserViaUi(ownerPage, { email: ownerEmail, displayName: "Share Owner" });

      const ownerDisplayName = "Share Owner";
      const privateDescription = "Secret tracks";
      privateId = await createPlaylistViaUi(ownerPage, {
        name: privateName,
        description: privateDescription,
        visibility: "private",
      });
      publicId = await createPlaylistViaUi(ownerPage, {
        name: publicName,
        description: "Initially private, then shared",
        visibility: "private",
      });

      await ownerPage
        .getByRole("complementary", { name: /sidebar/i })
        .getByRole("link", { name: /^Home$/i })
        .click();
      await expect(ownerPage.getByText(TRACK_ONE)).toBeVisible();
      const added = await addTrackToPlaylistViaMenu(ownerPage, {
        trackTitle: TRACK_ONE,
        playlistId: publicId,
        playlistName: publicName,
      });
      expect(added.status).toBe(201);
      expect(added.trackId).toBeTruthy();
      const trackOneId = added.trackId!;

      // Switch visibility to public via Edit details and capture shareable UUID URL.
      await ownerPage.goto(`/playlist/${publicId}`);
      await expect(ownerPage.getByRole("heading", { name: publicName })).toBeVisible();
      await ownerPage.getByRole("button", { name: /^Edit details$/i }).click();
      await ownerPage.getByLabel(/^Visibility$/i).selectOption("public");
      const patchVisibilityPromise = ownerPage.waitForResponse(
        (res) => res.url().endsWith(`/playlists/${publicId}`) && res.request().method() === "PATCH"
      );
      await ownerPage.getByRole("button", { name: /^Save changes$/i }).click();
      const patchVisibilityRes = await patchVisibilityPromise;
      expect(patchVisibilityRes.status()).toBe(200);
      await expect(ownerPage.getByText(/^public$/i)).toBeVisible();
      const shareUrl = ownerPage.url();
      expect(shareUrl).toBe(`${EXPECTED_SPA_ORIGIN}/playlist/${publicId}`);

      // Fresh anonymous browser context: read-only public playlist playback, zero /me/* or play events, private 404.
      const anonCtx = await browser.newContext();
      try {
        const anonPage = await anonCtx.newPage();
        const anonGuards = attachRuntimeGuards(anonPage);
        const meRequests: string[] = [];
        const anonPlayEventRequests: string[] = [];
        anonPage.on("request", (req) => {
          if (req.url().includes("/api/v1/me/")) {
            meRequests.push(req.url());
          }
          if (req.url().endsWith("/playback/events") && req.method() === "POST") {
            anonPlayEventRequests.push(req.url());
          }
        });

        const publicGetPromise = anonPage.waitForResponse(
          (res) => res.url().endsWith(`/playlists/${publicId}`) && res.request().method() === "GET"
        );
        await anonPage.goto(shareUrl);
        const publicGetRes = await publicGetPromise;
        expect(publicGetRes.status()).toBe(200);
        assertPrivateNoStoreHeaders(publicGetRes);
        const publicDetail = (await publicGetRes.json()) as PlaylistDetailResponse;
        expect(publicDetail.is_owner).toBe(false);
        expect(publicDetail.owner_id).toBeTruthy();
        ownerId = publicDetail.owner_id;

        await expect(anonPage.getByRole("heading", { name: publicName })).toBeVisible();
        await expect(anonPage.getByText("By Share Owner")).toBeVisible();
        await expect(anonPage.getByText(TRACK_ONE)).toBeVisible();
        await expect(anonPage.getByRole("button", { name: /^Edit details$/i })).toHaveCount(0);
        await expect(anonPage.getByRole("button", { name: /^Delete playlist$/i })).toHaveCount(0);
        await expect(anonPage.getByRole("button", { name: `Move ${TRACK_ONE} up` })).toHaveCount(0);
        await expect(anonPage.getByRole("button", { name: `Move ${TRACK_ONE} down` })).toHaveCount(0);
        await expect(
          anonPage.getByRole("button", { name: `Remove ${TRACK_ONE} from playlist` })
        ).toHaveCount(0);

        await anonPage.getByRole("button", { name: `Play playlist ${publicName}` }).click();
        await waitForRealAudioPlayback(anonPage);
        await expect
          .poll(async () => (await getAudioSnapshot(anonPage)).currentTime, { timeout: 15_000 })
          .toBeGreaterThan(4.5);

        expect(meRequests).toEqual([]);
        expect(anonPlayEventRequests).toEqual([]);

        const anonPrivateGetPromise = anonPage.waitForResponse(
          (res) => res.url().endsWith(`/playlists/${privateId}`) && res.request().method() === "GET"
        );
        await anonPage.goto(`/playlist/${privateId}`);
        const anonPrivateRes = await anonPrivateGetPromise;
        await assertNonDisclosingPlaylistNotFound(anonPrivateRes, [
          privateName,
          privateDescription,
          ownerDisplayName,
          ownerId,
        ]);
        await expect(anonPage.getByText("Playlist not found")).toBeVisible();
        await expect(anonPage.getByText(privateName)).toHaveCount(0);

        await assertBrowserStorageAndCookiesClean(anonPage);
        expect(anonGuards.dialogs).toEqual([]);
        expect(anonGuards.pageErrors).toEqual([]);
      } finally {
        await anonCtx.close();
      }

      // Authenticated non-owner (User B): private 404, public read-only, and direct API 403 playlist_forbidden.
      const otherCtx = await browser.newContext();
      try {
        const otherPage = await otherCtx.newPage();
        const otherGuards = attachRuntimeGuards(otherPage);
        await loginUserViaUi(otherPage, { email: otherEmail, displayName: "Other Listener" });

        const userBPrivateGetPromise = otherPage.waitForResponse(
          (res) => res.url().endsWith(`/playlists/${privateId}`) && res.request().method() === "GET"
        );
        await otherPage.goto(`/playlist/${privateId}`);
        const userBPrivateRes = await userBPrivateGetPromise;
        await assertNonDisclosingPlaylistNotFound(userBPrivateRes, [
          privateName,
          privateDescription,
          ownerDisplayName,
          ownerId,
        ]);
        await expect(otherPage.getByText("Playlist not found")).toBeVisible();
        await expect(otherPage.getByText(privateName)).toHaveCount(0);

        const userBPublicGetPromise = otherPage.waitForResponse(
          (res) => res.url().endsWith(`/playlists/${publicId}`) && res.request().method() === "GET"
        );
        await otherPage.goto(`/playlist/${publicId}`);
        const userBPublicRes = await userBPublicGetPromise;
        expect(userBPublicRes.status()).toBe(200);
        assertPrivateNoStoreHeaders(userBPublicRes);
        const userBPublicDetail = (await userBPublicRes.json()) as PlaylistDetailResponse;
        expect(userBPublicDetail.is_owner).toBe(false);

        await expect(otherPage.getByRole("heading", { name: publicName })).toBeVisible();
        await expect(otherPage.getByRole("button", { name: /^Edit details$/i })).toHaveCount(0);
        await expect(otherPage.getByRole("button", { name: /^Delete playlist$/i })).toHaveCount(0);
        await expect(otherPage.getByRole("button", { name: `Move ${TRACK_ONE} up` })).toHaveCount(0);
        await expect(
          otherPage.getByRole("button", { name: `Move ${TRACK_ONE} down` })
        ).toHaveCount(0);
        await expect(
          otherPage.getByRole("button", { name: `Remove ${TRACK_ONE} from playlist` })
        ).toHaveCount(0);

        // Include a valid User B CSRF token so FastAPI enforces ownership authz (403 playlist_forbidden / 404 playlist_not_found).
        const csrfToken = await fetchCsrfTokenInPage(otherPage);
        const authzResults = await otherPage.evaluate(
          async ({ apiUrl, pubId, privId, trackId, token }) => {
            const call = async (method: string, pathSuffix: string, body?: unknown) => {
              const headers: Record<string, string> = { "X-CSRF-Token": token };
              if (body !== undefined) {
                headers["Content-Type"] = "application/json";
              }
              const res = await fetch(`${apiUrl}${pathSuffix}`, {
                method,
                credentials: "include",
                headers,
                body: body !== undefined ? JSON.stringify(body) : undefined,
              });
              const rawBody = res.status === 204 ? "" : await res.text();
              let code: string | null = null;
              let message: string | null = null;
              let keys: string[] = [];
              if (rawBody) {
                const json = JSON.parse(rawBody) as {
                  error?: { code?: string; message?: string };
                  [key: string]: unknown;
                };
                keys = Object.keys(json);
                code = json.error?.code ?? null;
                message = json.error?.message ?? null;
              }
              return { status: res.status, code, message, keys, rawBody };
            };

            return {
              patchPublic: await call("PATCH", `/playlists/${pubId}`, { name: "Hijacked" }),
              deletePublic: await call("DELETE", `/playlists/${pubId}`),
              addPublicTrack: await call("POST", `/playlists/${pubId}/tracks`, {
                track_id: trackId,
              }),
              removePublicTrack: await call("DELETE", `/playlists/${pubId}/tracks/${trackId}`),
              reorderPublic: await call("PUT", `/playlists/${pubId}/tracks/order`, {
                track_ids: [trackId],
              }),
              patchPrivate: await call("PATCH", `/playlists/${privId}`, { name: "Probe" }),
              deletePrivate: await call("DELETE", `/playlists/${privId}`),
            };
          },
          {
            apiUrl: API_BASE_URL,
            pubId: publicId,
            privId: privateId,
            trackId: trackOneId,
            token: csrfToken,
          }
        );

        expect(authzResults.patchPublic).toMatchObject({
          status: 403,
          code: "playlist_forbidden",
        });
        expect(authzResults.deletePublic).toMatchObject({
          status: 403,
          code: "playlist_forbidden",
        });
        expect(authzResults.addPublicTrack).toMatchObject({
          status: 403,
          code: "playlist_forbidden",
        });
        expect(authzResults.removePublicTrack).toMatchObject({
          status: 403,
          code: "playlist_forbidden",
        });
        expect(authzResults.reorderPublic).toMatchObject({
          status: 403,
          code: "playlist_forbidden",
        });

        for (const privateAttempt of [authzResults.patchPrivate, authzResults.deletePrivate]) {
          expect(privateAttempt.status).toBe(404);
          expect(privateAttempt.keys).toEqual(["error"]);
          expect(privateAttempt.code).toBe("playlist_not_found");
          expect(privateAttempt.message).toBe("Playlist not found");
          for (const forbidden of [
            privateName,
            privateDescription,
            ownerDisplayName,
            ownerId,
          ]) {
            expect(privateAttempt.rawBody).not.toContain(forbidden);
          }
        }

        await assertBrowserStorageAndCookiesClean(otherPage);
        expect(otherGuards.dialogs).toEqual([]);
        expect(otherGuards.pageErrors).toEqual([]);
      } finally {
        await otherCtx.close();
      }

      await assertBrowserStorageAndCookiesClean(ownerPage);
      expect(ownerGuards.dialogs).toEqual([]);
      expect(ownerGuards.pageErrors).toEqual([]);
    } finally {
      if (publicId) await bestEffortDeletePlaylist(ownerPage, publicId);
      if (privateId) await bestEffortDeletePlaylist(ownerPage, privateId);
      await ownerCtx.close();
    }
  });

  test("4. meaningful-play event populates /recently-played across reload while audio persists uninterrupted across SPA routes", async ({
    page,
  }) => {
    const { pageErrors, dialogs } = attachRuntimeGuards(page);
    const email = seedListener("history-continuity", "History Listener");
    const playlistName = uniqueLabel("Continuity Mix");
    let playlistId = "";

    try {
      await loginUserViaUi(page, { email, displayName: "History Listener" });
      playlistId = await createPlaylistViaUi(page, {
        name: playlistName,
        visibility: "private",
      });

      await page
        .getByRole("complementary", { name: /sidebar/i })
        .getByRole("link", { name: /^Home$/i })
        .click();
      await expect(page.getByText(TRACK_ONE)).toBeVisible();

      const playbackUrlPromise = page.waitForResponse(
        (res) => res.url().includes("/playback-url") && res.request().method() === "POST"
      );
      const playEventPromise = page.waitForResponse(
        (res) => res.url().endsWith("/playback/events") && res.request().method() === "POST",
        { timeout: 20_000 }
      );

      await page.getByRole("button", { name: `Play ${TRACK_ONE}` }).click();
      const playbackUrlRes = await playbackUrlPromise;
      expect(playbackUrlRes.status()).toBe(200);
      const playbackMeta = (await playbackUrlRes.json()) as {
        track_id: string;
        duration_ms: number;
      };
      const expectedThresholdMs = computePlayThresholdMs(playbackMeta.duration_ms);

      await waitForRealAudioPlayback(page);
      await page.evaluate(() => {
        (window as unknown as { __tfLibraryAudio?: Element | null }).__tfLibraryAudio =
          document.querySelector("audio");
      });
      const t0 = (await getAudioSnapshot(page)).currentTime;

      const assertAudioUninterrupted = async () => {
        const state = await page.evaluate(() => {
          const audios = document.querySelectorAll("audio");
          const saved = (window as unknown as { __tfLibraryAudio?: Element | null })
            .__tfLibraryAudio;
          const audio = audios[0] as HTMLAudioElement | undefined;
          return {
            sameElement: audios.length === 1 && audios[0] === saved,
            paused: audio ? audio.paused : true,
            currentTime: audio ? audio.currentTime : 0,
          };
        });
        expect(state.sameElement).toBe(true);
        expect(state.paused).toBe(false);
        return state.currentTime;
      };

      const sidebar = page.getByRole("complementary", { name: /sidebar/i });

      // / -> /library -> /playlist/:id -> /liked -> /recently-played without interrupting audio
      await sidebar.getByRole("link", { name: /^Library$/i }).click();
      await expect(page).toHaveURL(/\/library/);
      await assertAudioUninterrupted();

      await page.getByRole("link", { name: new RegExp(playlistName) }).click();
      await expect(page).toHaveURL(new RegExp(`/playlist/${playlistId}$`));
      await assertAudioUninterrupted();

      await sidebar.getByRole("link", { name: /^Liked Tracks$/i }).click();
      await expect(page).toHaveURL(/\/liked/);
      await assertAudioUninterrupted();

      await sidebar.getByRole("link", { name: /^Recently Played$/i }).click();
      await expect(page).toHaveURL(/\/recently-played/);
      const timeAfterHops = await assertAudioUninterrupted();
      expect(timeAfterHops).toBeGreaterThan(t0);

      // Wait for real threshold-triggered POST /playback/events (201) and live invalidation.
      const playEventRes = await playEventPromise;
      expect(playEventRes.status()).toBe(201);
      expect(playEventRes.request().headers()["x-csrf-token"]).toBeTruthy();
      const eventBody = (await playEventRes.json()) as PlayEventRecordResponse;
      expect(eventBody.recorded).toBe(true);
      expect(eventBody.reason).toBe("recorded");
      expect(eventBody.event?.track_id).toBe(playbackMeta.track_id);
      expect(eventBody.event?.source).toBe("home");
      expect(eventBody.event?.played_ms ?? 0).toBeGreaterThanOrEqual(expectedThresholdMs);

      const historyRegion = page.getByRole("region", { name: "Recently played tracks list" });
      await expect(historyRegion).toContainText(TRACK_ONE);
      await expect(page.getByText("1 recently played track")).toBeVisible();
      await expect(historyRegion.locator("time[datetime]")).toHaveCount(1);

      // Reload verifies persistence in PostgreSQL.
      const historyGetPromise = page.waitForResponse(
        (res) => res.url().includes("/me/recently-played?") && res.request().method() === "GET"
      );
      await page.reload();
      const historyGetRes = await historyGetPromise;
      expect(historyGetRes.status()).toBe(200);
      assertPrivateNoStoreHeaders(historyGetRes);
      await expect(page.getByText("1 recently played track")).toBeVisible();
      await expect(
        page.getByRole("region", { name: "Recently played tracks list" })
      ).toContainText(TRACK_ONE);

      await assertBrowserStorageAndCookiesClean(page);
      expect(dialogs).toEqual([]);
      expect(pageErrors).toEqual([]);
    } finally {
      if (playlistId) await bestEffortDeletePlaylist(page, playlistId);
    }
  });

  test("5. in-SPA logout purges private playlist view and reload-backed User B session stays isolated", async ({
    page,
  }) => {
    const { pageErrors, dialogs } = attachRuntimeGuards(page);
    const userAEmail = seedListener("isolation-a", "Isolation User A");
    const userBEmail = seedListener("isolation-b", "Isolation User B");
    const privateName = uniqueLabel("User A Secret");
    const publicName = uniqueLabel("User A Public");

    await loginUserViaUi(page, { email: userAEmail, displayName: "Isolation User A" });

    // Create private and public playlists and like a track as User A.
    const privateId = await createPlaylistViaUi(page, {
      name: privateName,
      visibility: "private",
    });
    const publicId = await createPlaylistViaUi(page, {
      name: publicName,
      visibility: "public",
    });

    await page
      .getByRole("complementary", { name: /sidebar/i })
      .getByRole("link", { name: /^Home$/i })
      .click();
    await expect(page.getByText(TRACK_ONE)).toBeVisible();
    const likeBtn = page.getByRole("button", { name: `Like ${TRACK_ONE}` });
    await expect(likeBtn).toBeEnabled();
    const likePromise = page.waitForResponse(
      (res) => res.url().includes("/me/liked-tracks/") && res.request().method() === "PUT"
    );
    await likeBtn.click();
    expect((await likePromise).status()).toBe(204);

    // Owner viewing private playlist sees contents and management controls.
    await page.goto(`/playlist/${privateId}`);
    await expect(page.getByRole("heading", { name: privateName })).toBeVisible();
    await expect(page.getByRole("button", { name: /^Edit details$/i })).toBeVisible();

    // Part A — in-SPA logout must immediately purge the mounted private playlist view to non-disclosing 404 (no document reload).
    const logoutPromise = page.waitForResponse(
      (res) => res.url().endsWith("/auth/logout") && res.request().method() === "POST"
    );
    const postLogoutPrivatePromise = page.waitForResponse(
      (res) => res.url().endsWith(`/playlists/${privateId}`) && res.request().method() === "GET"
    );
    await page
      .getByRole("complementary", { name: /sidebar/i })
      .getByRole("button", { name: /^Sign out$/i })
      .click();
    expect((await logoutPromise).status()).toBe(204);
    expect((await postLogoutPrivatePromise).status()).toBe(404);
    await expect(page.getByText("Playlist not found")).toBeVisible();
    await expect(page.getByText(privateName)).toHaveCount(0);

    // Part B — cross-session isolation verified after full document reloads (loginUserViaUi uses page.goto("/login"),
    // so this verifies cookie/server session isolation rather than in-memory same-SPA account switching).
    await loginUserViaUi(page, { email: userBEmail, displayName: "Isolation User B" });

    const userBPublicGetPromise = page.waitForResponse(
      (res) => res.url().endsWith(`/playlists/${publicId}`) && res.request().method() === "GET"
    );
    await page.goto(`/playlist/${publicId}`);
    const userBPublicRes = await userBPublicGetPromise;
    expect(userBPublicRes.status()).toBe(200);
    expect(((await userBPublicRes.json()) as PlaylistDetailResponse).is_owner).toBe(false);
    await expect(page.getByRole("heading", { name: publicName })).toBeVisible();
    await expect(page.getByRole("button", { name: /^Edit details$/i })).toHaveCount(0);
    await expect(page.getByRole("button", { name: /^Delete playlist$/i })).toHaveCount(0);

    await page.goto(`/playlist/${privateId}`);
    await expect(page.getByText("Playlist not found")).toBeVisible();
    await expect(page.getByText(privateName)).toHaveCount(0);

    const sidebar = page.getByRole("complementary", { name: /sidebar/i });
    await sidebar.getByRole("link", { name: /^Library$/i }).click();
    await expect(page.getByText("No playlists yet")).toBeVisible();
    await expect(page.getByText(privateName)).toHaveCount(0);
    await expect(page.getByText(publicName)).toHaveCount(0);

    await sidebar.getByRole("link", { name: /^Liked Tracks$/i }).click();
    await expect(page.getByText("No liked tracks yet")).toBeVisible();

    await sidebar.getByRole("link", { name: /^Recently Played$/i }).click();
    await expect(page.getByText("No recently played tracks yet")).toBeVisible();

    await assertBrowserStorageAndCookiesClean(page);
    expect(dialogs).toEqual([]);
    expect(pageErrors).toEqual([]);
  });
});
