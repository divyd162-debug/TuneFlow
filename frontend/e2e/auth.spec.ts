import { execFileSync } from "node:child_process";
import { lookup } from "node:dns/promises";
import { existsSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { expect, test, type BrowserContext, type Page } from "@playwright/test";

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
const API_ORIGIN = new URL(API_BASE_URL).origin;
const API_HOSTNAME = new URL(API_BASE_URL).hostname;
const API_HOST_HEADER = new URL(API_BASE_URL).host;
const IS_SUBDOMAIN_TOPOLOGY = new URL(EXPECTED_SPA_ORIGIN).hostname !== API_HOSTNAME;

let nodeRequestApiBase = API_BASE_URL;
let nodeRequestHostHeaders: Record<string, string> = {};

test.beforeAll(async () => {
  try {
    await lookup(API_HOSTNAME);
    nodeRequestApiBase = API_BASE_URL;
    nodeRequestHostHeaders = {};
  } catch {
    const parsed = new URL(API_BASE_URL);
    nodeRequestApiBase = `${parsed.protocol}//127.0.0.1:${parsed.port}${parsed.pathname}`;
    nodeRequestHostHeaders = { Host: API_HOST_HEADER };
  }
});

const RUN_PREFIX = `e2e-${Date.now()}-${Math.floor(Math.random() * 100_000)}`;
const TEST_PASSWORD = "  Correct Horse Battery 2026! ";

function uniqueEmail(tag: string): string {
  return `${RUN_PREFIX}-${tag}@example.com`;
}

function runDbFixture<T>(payload: Record<string, unknown>): T {
  const stdout = execFileSync(PYTHON_BIN, [DB_FIXTURE_SCRIPT], {
    input: JSON.stringify(payload),
    encoding: "utf8",
    env: { ...process.env },
  });
  return JSON.parse(stdout.trim()) as T;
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

async function getApiCookieMap(context: BrowserContext) {
  const cookies = await context.cookies(API_ORIGIN);
  return new Map(cookies.map((c) => [c.name, c]));
}

async function registerUserViaUi(
  page: Page,
  opts: { email: string; displayName: string; password?: string }
): Promise<void> {
  const password = opts.password ?? TEST_PASSWORD;
  await page.goto("/register");
  await expect(page.getByRole("heading", { name: /create an account/i })).toBeVisible();
  await page.getByLabel(/display name/i).fill(opts.displayName);
  await page.getByLabel(/email address/i).fill(opts.email);
  await page.getByLabel(/^password$/i).fill(password);

  const registerResponsePromise = page.waitForResponse(
    (res) => res.url().endsWith("/auth/register") && res.request().method() === "POST"
  );
  await page.getByRole("button", { name: /create account/i }).click();
  const registerRes = await registerResponsePromise;
  expect(registerRes.status()).toBe(201);
  expect(registerRes.request().headers()["x-csrf-token"]).toBeTruthy();
}

async function loginUserViaUi(
  page: Page,
  opts: { email: string; password?: string; expectedPath?: string }
): Promise<void> {
  const password = opts.password ?? TEST_PASSWORD;
  if (!page.url().includes("/login")) {
    await page.goto("/login");
  }
  await page.getByLabel(/email address/i).fill(opts.email);
  await page.getByLabel(/^password$/i).fill(password);

  const loginResponsePromise = page.waitForResponse(
    (res) => res.url().endsWith("/auth/login") && res.request().method() === "POST"
  );
  await page.getByRole("button", { name: /^sign in$/i }).click();
  const loginRes = await loginResponsePromise;
  expect(loginRes.status()).toBe(200);
  expect(loginRes.request().headers()["x-csrf-token"]).toBeTruthy();

  if (opts.expectedPath) {
    await expect(page).toHaveURL(new RegExp(opts.expectedPath));
  }
}

test.describe("TuneFlow M4.2.4 Separate-Subdomain Auth & Security E2E", () => {
  test("1. anonymous CSRF bootstrap returns Cache-Control: no-store and host-only HttpOnly cookies", async ({
    page,
    context,
  }) => {
    expect(IS_SUBDOMAIN_TOPOLOGY).toBe(true);
    const pageErrors: string[] = [];
    page.on("pageerror", (err) => pageErrors.push(err.message));

    const authMePromise = page.waitForResponse(
      (res) => res.url().endsWith("/auth/me") && res.request().method() === "GET"
    );
    await page.goto("/login");
    const authMeRes = await authMePromise;
    expect(authMeRes.status()).toBe(401);

    const bootstrapResult = await page.evaluate(async (apiUrl) => {
      const response = await fetch(`${apiUrl}/auth/csrf`, {
        method: "GET",
        credentials: "include",
        cache: "no-store",
      });
      return {
        status: response.status,
        cacheControl: response.headers.get("cache-control"),
        body: (await response.json()) as { csrf_token?: string },
      };
    }, API_BASE_URL);

    expect(bootstrapResult.status).toBe(200);
    expect(bootstrapResult.cacheControl).toContain("no-store");
    expect(bootstrapResult.body.csrf_token).toMatch(/^v1\.p\./);

    await assertBrowserStorageAndCookiesClean(page);

    const cookieMap = await getApiCookieMap(context);
    const csrfCookie = cookieMap.get("tuneflow_csrf");
    const nonceCookie = cookieMap.get("tuneflow_preauth_nonce");
    expect(csrfCookie).toBeDefined();
    expect(nonceCookie).toBeDefined();
    expect(csrfCookie?.httpOnly).toBe(true);
    expect(csrfCookie?.sameSite).toBe("Lax");
    expect(csrfCookie?.path).toBe("/");
    expect(csrfCookie?.domain).toBe(API_HOSTNAME);
    expect(nonceCookie?.httpOnly).toBe(true);
    expect(nonceCookie?.domain).toBe(API_HOSTNAME);
    expect(pageErrors).toEqual([]);
  });

  test("2. registration hashes password with Argon2id, transitions CSRF context, and sets host-only session", async ({
    page,
    context,
  }) => {
    const email = uniqueEmail("reg");
    await registerUserViaUi(page, { email, displayName: "Mira Register" });

    const sidebar = page.getByRole("complementary", { name: /sidebar/i });
    await expect(sidebar.getByRole("link", { name: /mira register/i })).toBeVisible();
    await assertBrowserStorageAndCookiesClean(page);

    const cookieMap = await getApiCookieMap(context);
    const sessionCookie = cookieMap.get("tuneflow_session");
    const csrfCookie = cookieMap.get("tuneflow_csrf");
    expect(sessionCookie?.httpOnly).toBe(true);
    expect(sessionCookie?.domain).toBe(API_HOSTNAME);
    expect(sessionCookie?.sameSite).toBe("Lax");
    expect(csrfCookie?.value).toMatch(/^v1\.s\./);

    const dbRecord = runDbFixture<{
      found: boolean;
      role: string;
      is_argon2id: boolean;
      active_session_count: number;
      token_hash_lengths: number[];
    }>({ action: "get-user-record", email });
    expect(dbRecord.found).toBe(true);
    expect(dbRecord.role).toBe("listener");
    expect(dbRecord.is_argon2id).toBe(true);
    expect(dbRecord.active_session_count).toBe(1);
    expect(dbRecord.token_hash_lengths).toEqual([64]);
  });

  test("3. login rejects wrong credentials generically and authenticates verbatim password", async ({
    page,
  }) => {
    const email = uniqueEmail("login");
    runDbFixture({
      action: "seed-user",
      email,
      password: TEST_PASSWORD,
      display_name: "Login Listener",
      role: "listener",
    });

    await page.goto("/login");
    await page.getByLabel(/email address/i).fill(email);
    await page.getByLabel(/^password$/i).fill("wrong-password-123");

    const invalidPromise = page.waitForResponse(
      (res) => res.url().endsWith("/auth/login") && res.request().method() === "POST"
    );
    await page.getByRole("button", { name: /^sign in$/i }).click();
    expect((await invalidPromise).status()).toBe(401);
    await expect(page.getByRole("alert")).toContainText(/invalid email or password/i);

    await loginUserViaUi(page, { email, expectedPath: "\\/$" });
    const sidebar = page.getByRole("complementary", { name: /sidebar/i });
    await expect(sidebar.getByRole("link", { name: /login listener/i })).toBeVisible();
    await assertBrowserStorageAndCookiesClean(page);
  });

  test("4. authenticated account page displays profile without exposing sensitive fields", async ({
    page,
  }) => {
    const email = uniqueEmail("profile-view");
    runDbFixture({
      action: "seed-user",
      email,
      password: TEST_PASSWORD,
      display_name: "Profile Viewer",
      role: "listener",
    });

    await loginUserViaUi(page, { email, expectedPath: "\\/$" });
    const profilePromise = page.waitForResponse(
      (res) => res.url().endsWith("/users/me") && res.request().method() === "GET"
    );
    await page.getByRole("complementary", { name: /sidebar/i }).getByRole("link", {
      name: /profile viewer/i,
    }).click();

    const profileRes = await profilePromise;
    expect(profileRes.status()).toBe(200);
    const payload = (await profileRes.json()) as Record<string, unknown>;
    expect(payload).not.toHaveProperty("password_hash");
    expect(payload).not.toHaveProperty("token_hash");
    await expect(page.getByText(email)).toBeVisible();
    await expect(page.getByText("listener")).toBeVisible();
  });

  test("5. profile updates use X-CSRF-Token and persist across full reload", async ({ page }) => {
    const email = uniqueEmail("profile-update");
    runDbFixture({
      action: "seed-user",
      email,
      password: TEST_PASSWORD,
      display_name: "Before Update",
      role: "listener",
    });

    await loginUserViaUi(page, { email });
    await page.goto("/account");
    await expect(page.getByText(email)).toBeVisible();

    const input = page.getByLabel(/display name/i);
    await input.fill("After Reload Update");

    const patchPromise = page.waitForResponse(
      (res) => res.url().endsWith("/users/me") && res.request().method() === "PATCH"
    );
    await page.getByRole("button", { name: /save changes/i }).click();
    const patchRes = await patchPromise;
    expect(patchRes.status()).toBe(200);
    expect(patchRes.request().headers()["x-csrf-token"]).toBeTruthy();
    await expect(page.getByRole("status")).toContainText(/profile updated/i);

    await page.reload();
    await expect(page.getByLabel(/display name/i)).toHaveValue("After Reload Update");
    await expect(
      page.getByRole("complementary", { name: /sidebar/i }).getByRole("link", {
        name: /after reload update/i,
      })
    ).toBeVisible();
  });

  test("6. missing and invalid X-CSRF-Token headers are rejected with 403 csrf_invalid", async ({
    page,
  }) => {
    const email = uniqueEmail("csrf-reject");
    runDbFixture({
      action: "seed-user",
      email,
      password: TEST_PASSWORD,
      display_name: "CSRF Tester",
      role: "listener",
    });

    await loginUserViaUi(page, { email });

    const missingResult = await page.evaluate(async (apiUrl) => {
      const res = await fetch(`${apiUrl}/users/me`, {
        method: "PATCH",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ display_name: "Should Fail" }),
      });
      return { status: res.status, json: (await res.json()) as { error: { code: string } } };
    }, API_BASE_URL);
    expect(missingResult.status).toBe(403);
    expect(missingResult.json.error.code).toBe("csrf_invalid");

    const tamperedResult = await page.evaluate(async (apiUrl) => {
      const res = await fetch(`${apiUrl}/users/me`, {
        method: "PATCH",
        credentials: "include",
        headers: {
          "Content-Type": "application/json",
          "X-CSRF-Token": "v1.s.tampered-invalid-signature",
        },
        body: JSON.stringify({ display_name: "Should Fail" }),
      });
      return { status: res.status, json: (await res.json()) as { error: { code: string } } };
    }, API_BASE_URL);
    expect(tamperedResult.status).toBe(403);
    expect(tamperedResult.json.error.code).toBe("csrf_invalid");
  });

  test("7. untrusted, null, and malformed Origin/Referer headers are rejected with 403", async ({
    page,
    request,
  }) => {
    // Direct HTTP protocol checks for untrusted / null / malformed Origin & Referer
    for (const headers of [
      { Origin: "https://evil.example", "Content-Type": "application/json" },
      { Origin: "null", "Content-Type": "application/json" },
      { Origin: "not a valid origin", "Content-Type": "application/json" },
      { Referer: "https://evil.example/phish", "Content-Type": "application/json" },
    ]) {
      const res = await request.post(`${nodeRequestApiBase}/auth/login`, {
        headers: { ...nodeRequestHostHeaders, ...headers },
        data: { email: "nobody@example.com", password: "password-1234" },
      });
      expect(res.status()).toBe(403);
      const body = (await res.json()) as { error: { code: string } };
      expect(body.error.code).toBe("origin_not_allowed");
    }

    // Real Chromium sandboxed iframe (sends Origin: null natively on fetch)
    await page.goto("/");
    const nullOriginRejected = await page.evaluate(async (apiUrl) => {
      return new Promise<boolean>((resolve) => {
        const iframe = document.createElement("iframe");
        iframe.setAttribute("sandbox", "allow-scripts");
        iframe.srcdoc = `<script>
          fetch("${apiUrl}/auth/login", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ email: "a@example.com", password: "password-1234" })
          })
          .then(r => parent.postMessage({ status: r.status }, "*"))
          .catch(() => parent.postMessage({ status: "blocked" }, "*"));
        </script>`;
        const onMsg = (ev: MessageEvent<{ status: number | string }>) => {
          window.removeEventListener("message", onMsg);
          iframe.remove();
          resolve(ev.data.status === 403 || ev.data.status === "blocked");
        };
        window.addEventListener("message", onMsg);
        document.body.appendChild(iframe);
      });
    }, API_BASE_URL);
    expect(nullOriginRejected).toBe(true);
  });

  test("8. pre-authentication CSRF token is invalidated after login while rotated session token works", async ({
    page,
  }) => {
    const email = uniqueEmail("preauth-replay");
    runDbFixture({
      action: "seed-user",
      email,
      password: TEST_PASSWORD,
      display_name: "Replay Check",
      role: "listener",
    });

    await page.goto("/login");
    const preAuthToken = await page.evaluate(async (apiUrl) => {
      const res = await fetch(`${apiUrl}/auth/csrf`, { credentials: "include" });
      const body = (await res.json()) as { csrf_token: string };
      return body.csrf_token;
    }, API_BASE_URL);
    expect(preAuthToken).toMatch(/^v1\.p\./);

    await loginUserViaUi(page, { email });

    const replayPreAuth = await page.evaluate(
      async ({ apiUrl, staleToken }) => {
        const res = await fetch(`${apiUrl}/users/me`, {
          method: "PATCH",
          credentials: "include",
          headers: {
            "Content-Type": "application/json",
            "X-CSRF-Token": staleToken,
          },
          body: JSON.stringify({ display_name: "Preauth Replay" }),
        });
        return { status: res.status, json: (await res.json()) as { error: { code: string } } };
      },
      { apiUrl: API_BASE_URL, staleToken: preAuthToken }
    );
    expect(replayPreAuth.status).toBe(403);
    expect(replayPreAuth.json.error.code).toBe("csrf_invalid");

    // Rotated session-bound CSRF token in SPA continues working
    await page.goto("/account");
    await page.getByLabel(/display name/i).fill("Session Token Valid");
    await page.getByRole("button", { name: /save changes/i }).click();
    await expect(page.getByRole("status")).toContainText(/profile updated/i);
  });

  test("9. logout revokes server session, clears API cookies, and rejects prior session CSRF replay", async ({
    page,
    context,
  }) => {
    const email = uniqueEmail("logout");
    runDbFixture({
      action: "seed-user",
      email,
      password: TEST_PASSWORD,
      display_name: "Logout User",
      role: "listener",
    });

    await loginUserViaUi(page, { email });
    const sessionCsrfToken = await page.evaluate(async (apiUrl) => {
      const res = await fetch(`${apiUrl}/auth/csrf`, { credentials: "include" });
      return ((await res.json()) as { csrf_token: string }).csrf_token;
    }, API_BASE_URL);
    expect(sessionCsrfToken).toMatch(/^v1\.s\./);

    const logoutPromise = page.waitForResponse(
      (res) => res.url().endsWith("/auth/logout") && res.request().method() === "POST"
    );
    await page.getByRole("complementary", { name: /sidebar/i }).getByRole("button", {
      name: /sign out/i,
    }).click();
    expect((await logoutPromise).status()).toBe(204);

    await expect(
      page.getByRole("complementary", { name: /sidebar/i }).getByRole("link", {
        name: /sign in/i,
      })
    ).toBeVisible();

    const postLogoutMeStatus = await page.evaluate(async (apiUrl) => {
      const res = await fetch(`${apiUrl}/auth/me`, { credentials: "include" });
      return res.status;
    }, API_BASE_URL);
    expect(postLogoutMeStatus).toBe(401);

    const replayStatus = await page.evaluate(
      async ({ apiUrl, token }) => {
        const res = await fetch(`${apiUrl}/auth/logout`, {
          method: "POST",
          credentials: "include",
          headers: { "Content-Type": "application/json", "X-CSRF-Token": token },
          body: "{}",
        });
        return res.status;
      },
      { apiUrl: API_BASE_URL, token: sessionCsrfToken }
    );
    expect(replayStatus).toBe(403);

    const cookieMap = await getApiCookieMap(context);
    expect(cookieMap.has("tuneflow_session")).toBe(false);
    expect(cookieMap.has("tuneflow_csrf")).toBe(false);
    expect(cookieMap.has("tuneflow_preauth_nonce")).toBe(false);
  });

  test("10. revoked session in PostgreSQL triggers 401 and clears stale SPA auth state", async ({
    page,
  }) => {
    const email = uniqueEmail("revoked");
    runDbFixture({
      action: "seed-user",
      email,
      password: TEST_PASSWORD,
      display_name: "Revoked Session",
      role: "listener",
    });

    await loginUserViaUi(page, { email });
    await page.goto("/account");
    await expect(page.getByText(email)).toBeVisible();

    const revoked = runDbFixture<{ revoked_count: number }>({
      action: "revoke-sessions",
      email,
    });
    expect(revoked.revoked_count).toBeGreaterThanOrEqual(1);

    await page.getByLabel(/display name/i).fill("Should Redirect 401");
    const expiredPatchPromise = page.waitForResponse(
      (res) => res.url().endsWith("/users/me") && res.request().method() === "PATCH"
    );
    await page.getByRole("button", { name: /save changes/i }).click();
    expect((await expiredPatchPromise).status()).toBe(401);

    await expect(page).toHaveURL(/\/login\?next=%2Faccount/);
    await expect(
      page.getByRole("complementary", { name: /sidebar/i }).getByRole("link", {
        name: /sign in/i,
      })
    ).toBeVisible();
  });

  test("11. enforces listener vs admin role boundaries and rejects client-supplied role escalation", async ({
    page,
  }) => {
    const listenerEmail = uniqueEmail("rbac-listener");
    const adminEmail = uniqueEmail("rbac-admin");

    await registerUserViaUi(page, { email: listenerEmail, displayName: "Normal Listener" });

    // Direct browser attempt to self-register with role=admin fails 422
    const escalationAttempt = await page.evaluate(async (apiUrl) => {
      const csrfRes = await fetch(`${apiUrl}/auth/csrf`, { credentials: "include" });
      const { csrf_token } = (await csrfRes.json()) as { csrf_token: string };
      const res = await fetch(`${apiUrl}/auth/register`, {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf_token },
        body: JSON.stringify({
          email: `escalate-${Date.now()}@example.com`,
          password: "ValidPassword1234!",
          display_name: "Fake Admin",
          role: "admin",
        }),
      });
      return res.status;
    }, API_BASE_URL);
    expect(escalationAttempt).toBe(422);

    // Seed real admin in PostgreSQL fixture and verify role surfaces cleanly on /account
    runDbFixture({
      action: "seed-user",
      email: adminEmail,
      password: TEST_PASSWORD,
      display_name: "Site Admin",
      role: "admin",
    });

    await page.getByRole("complementary", { name: /sidebar/i }).getByRole("button", {
      name: /sign out/i,
    }).click();
    await loginUserViaUi(page, { email: adminEmail });
    await page.goto("/account");
    await expect(page.getByText("admin", { exact: true })).toBeVisible();

    const rbacCheck = runDbFixture<{ listener_status: number; admin_role: string }>({
      action: "verify-rbac-dependency",
      listener_email: listenerEmail,
      admin_email: adminEmail,
    });
    expect(rbacCheck.listener_status).toBe(403);
    expect(rbacCheck.admin_role).toBe("admin");
  });

  test("12. login rate limiting triggers 429 and cross-origin JS reads exposed Retry-After header", async ({
    page,
  }) => {
    const victimEmail = uniqueEmail("ratelimit");
    runDbFixture({
      action: "seed-user",
      email: victimEmail,
      password: TEST_PASSWORD,
      display_name: "Rate Limit Target",
      role: "listener",
    });

    await page.goto("/login");
    await page.getByLabel(/email address/i).fill(victimEmail);
    await page.getByLabel(/^password$/i).fill("wrong-password-attempt");

    // Exhaust AUTH_LOGIN_ACCOUNT_RATE_LIMIT (5 per 900s)
    for (let i = 0; i < 5; i += 1) {
      const attemptPromise = page.waitForResponse(
        (res) => res.url().endsWith("/auth/login") && res.request().method() === "POST"
      );
      await page.getByRole("button", { name: /^sign in$/i }).click();
      expect((await attemptPromise).status()).toBe(401);
    }

    // 6th attempt returns 429 and UI displays readable wait duration
    const limitedPromise = page.waitForResponse(
      (res) => res.url().endsWith("/auth/login") && res.request().method() === "POST"
    );
    await page.getByRole("button", { name: /^sign in$/i }).click();
    const limitedRes = await limitedPromise;
    expect(limitedRes.status()).toBe(429);
    await expect(page.getByRole("alert")).toContainText(/too many attempts\. please wait \d+ seconds/i);

    // Direct cross-origin browser JS fetch proves CORS expose_headers allows reading Retry-After
    const browserRateLimitHeaders = await page.evaluate(
      async ({ apiUrl, email }) => {
        const csrfRes = await fetch(`${apiUrl}/auth/csrf`, { credentials: "include" });
        const { csrf_token } = (await csrfRes.json()) as { csrf_token: string };
        const res = await fetch(`${apiUrl}/auth/login`, {
          method: "POST",
          credentials: "include",
          headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf_token },
          body: JSON.stringify({ email, password: "wrong-password-attempt" }),
        });
        return {
          status: res.status,
          retryAfter: res.headers.get("Retry-After"),
        };
      },
      { apiUrl: API_BASE_URL, email: victimEmail }
    );
    expect(browserRateLimitHeaders.status).toBe(429);
    expect(browserRateLimitHeaders.retryAfter).toMatch(/^\d+$/);
    expect(Number(browserRateLimitHeaders.retryAfter)).toBeGreaterThan(0);
  });

  test("13. anonymous playback-url skips X-CSRF-Token and streams real audio across navigation", async ({
    page,
  }) => {
    let sawPlaybackUrlWithoutCsrf = false;
    let csrfCalls = 0;
    page.on("request", (req) => {
      if (req.url().endsWith("/auth/csrf")) {
        csrfCalls += 1;
      }
      if (req.url().includes("/playback-url") && req.method() === "POST") {
        expect(req.headers()["x-csrf-token"]).toBeUndefined();
        sawPlaybackUrlWithoutCsrf = true;
      }
    });

    await page.goto("/");
    await expect(page.getByText("Glass Skyline")).toBeVisible();
    await page.getByRole("button", { name: /^Play Glass Skyline$/i }).click();

    await expect
      .poll(
        async () =>
          page.evaluate(() => {
            const audio = document.querySelector("audio");
            return Boolean(
              audio &&
                !audio.paused &&
                audio.readyState >= 2 &&
                audio.currentTime > 0.1 &&
                audio.currentSrc.includes("/api/v1/media/stream")
            );
          }),
        { timeout: 15_000 }
      )
      .toBe(true);

    expect(sawPlaybackUrlWithoutCsrf).toBe(true);
    expect(csrfCalls).toBe(0);

    // Navigate Home -> Album preserving same <audio> element
    const beforeAudio = await page.evaluate(() => {
      (window as unknown as { __tfAuthAudio?: Element | null }).__tfAuthAudio =
        document.querySelector("audio");
      return true;
    });
    expect(beforeAudio).toBe(true);
    await page.getByRole("link", { name: /Neon Horizons/i }).first().click();
    await expect(page).toHaveURL(/\/album\//);
    const sameElement = await page.evaluate(() => {
      const audios = document.querySelectorAll("audio");
      const saved = (window as unknown as { __tfAuthAudio?: Element | null }).__tfAuthAudio;
      return audios.length === 1 && audios[0] === saved;
    });
    expect(sameElement).toBe(true);
  });

  test("14. protected-route next preservation, reload persistence, and open-redirect sanitization", async ({
    page,
  }) => {
    const email = uniqueEmail("redirect");
    runDbFixture({
      action: "seed-user",
      email,
      password: TEST_PASSWORD,
      display_name: "Redirect Tester",
      role: "listener",
    });

    await page.goto("/account?tab=profile");
    await expect(page).toHaveURL(/\/login\?next=%2Faccount%3Ftab%3Dprofile/);

    await loginUserViaUi(page, { email });
    await expect(page).toHaveURL(/\/account\?tab=profile/);
    await page.reload();
    await expect(page).toHaveURL(/\/account\?tab=profile/);
    await expect(page.getByText(email)).toBeVisible();

    // Sign out and verify unsafe open-redirect target falls back to '/'
    const logoutPromise = page.waitForResponse(
      (res) => res.url().endsWith("/auth/logout") && res.request().method() === "POST"
    );
    await page.getByRole("complementary", { name: /sidebar/i }).getByRole("button", {
      name: /sign out/i,
    }).click();
    expect((await logoutPromise).status()).toBe(204);
    await expect(
      page.getByRole("complementary", { name: /sidebar/i }).getByRole("link", {
        name: /sign in/i,
      })
    ).toBeVisible();
    await page.goto("/login?next=//evil.example.com/steal");
    await loginUserViaUi(page, { email });
    await expect(page).toHaveURL(`${EXPECTED_SPA_ORIGIN}/`);
  });

  test("15. two-tab anonymous CSRF bootstrap stays idempotent AND simultaneous first-time race recovers cleanly", async ({
    browser,
  }) => {
    const email = uniqueEmail("multitab-anon");
    runDbFixture({
      action: "seed-user",
      email,
      password: TEST_PASSWORD,
      display_name: "MultiTab Anon",
      role: "listener",
    });

    // Part A: Sequential two-tab idempotent bootstrap sharing cookies
    const sharedCtx = await browser.newContext();
    try {
      const tab1 = await sharedCtx.newPage();
      const tab2 = await sharedCtx.newPage();
      await tab1.goto("/login");
      await tab2.goto("/login");

      const tok1 = await tab1.evaluate(async (apiUrl) => {
        const res = await fetch(`${apiUrl}/auth/csrf`, { credentials: "include" });
        return ((await res.json()) as { csrf_token: string }).csrf_token;
      }, API_BASE_URL);
      const tok2 = await tab2.evaluate(async (apiUrl) => {
        const res = await fetch(`${apiUrl}/auth/csrf`, { credentials: "include" });
        return ((await res.json()) as { csrf_token: string }).csrf_token;
      }, API_BASE_URL);
      expect(tok1).toBe(tok2);

      // Tab 1 submits login using tok1 without being invalidated by Tab 2's bootstrap
      const loginViaTab1 = await tab1.evaluate(
        async ({ apiUrl, token, userEmail, userPassword }) => {
          const res = await fetch(`${apiUrl}/auth/login`, {
            method: "POST",
            credentials: "include",
            headers: { "Content-Type": "application/json", "X-CSRF-Token": token },
            body: JSON.stringify({ email: userEmail, password: userPassword }),
          });
          return res.status;
        },
        { apiUrl: API_BASE_URL, token: tok1, userEmail: email, userPassword: TEST_PASSWORD }
      );
      expect(loginViaTab1).toBe(200);
    } finally {
      await sharedCtx.close();
    }

    // Part B: Simultaneous first-time CSRF bootstrap race with zero pre-existing API cookies
    const raceCtx = await browser.newContext();
    try {
      const raceTabA = await raceCtx.newPage();
      const raceTabB = await raceCtx.newPage();
      await raceTabA.goto("/login");
      await raceTabB.goto("/login");

      await raceTabA.getByLabel(/email address/i).fill(email);
      await raceTabA.getByLabel(/^password$/i).fill(TEST_PASSWORD);

      const csrfTokens: string[] = [];
      let releaseFirstCsrf!: () => void;
      let releaseSecondCsrf!: () => void;
      const firstCsrfArrived = new Promise<void>((resolve) => {
        releaseFirstCsrf = resolve;
      });
      const secondCsrfArrived = new Promise<void>((resolve) => {
        releaseSecondCsrf = resolve;
      });
      let csrfInterceptCount = 0;

      await raceCtx.route("**/api/v1/auth/csrf", async (route) => {
        csrfInterceptCount += 1;
        const myIndex = csrfInterceptCount;
        if (myIndex === 1) {
          // Wait until Tab B's first-time /auth/csrf is also in flight before continuing Tab A
          releaseFirstCsrf();
          await secondCsrfArrived;
          await route.continue();
        } else if (myIndex === 2) {
          releaseSecondCsrf();
          // Let Tab A receive & commit its Set-Cookie first, then Tab B overwrites the jar
          await new Promise((r) => setTimeout(r, 80));
          await route.continue();
        } else {
          await route.continue();
        }
      });

      const tabALoginPostStatuses: number[] = [];
      raceTabA.on("response", async (res) => {
        if (res.url().endsWith("/auth/csrf") && res.status() === 200) {
          const data = (await res.json()) as { csrf_token: string };
          csrfTokens.push(data.csrf_token);
        }
        if (res.url().endsWith("/auth/login") && res.request().method() === "POST") {
          tabALoginPostStatuses.push(res.status());
        }
      });

      // Delay Tab A's first /auth/login POST slightly until Tab B's /auth/csrf overwrites cookies
      let loginIntercepts = 0;
      await raceTabA.route("**/api/v1/auth/login", async (route) => {
        loginIntercepts += 1;
        if (loginIntercepts === 1) {
          await new Promise((r) => setTimeout(r, 150));
        }
        await route.continue();
      });

      // Trigger simultaneous first-time CSRF bootstraps: Tab A clicks Sign in, Tab B bootstraps concurrently
      await raceTabA.getByRole("button", { name: /^sign in$/i }).click();
      await firstCsrfArrived;
      const tabBToken = await raceTabB.evaluate(async (apiUrl) => {
        const res = await fetch(`${apiUrl}/auth/csrf`, { credentials: "include" });
        return ((await res.json()) as { csrf_token: string }).csrf_token;
      }, API_BASE_URL);

      await expect(
        raceTabA.getByRole("complementary", { name: /sidebar/i }).getByRole("link", {
          name: /multitab anon/i,
        })
      ).toBeVisible();

      await raceCtx.unroute("**/api/v1/auth/csrf");
      await raceTabA.unroute("**/api/v1/auth/login");

      expect(tabBToken).toMatch(/^v1\.p\./);
      expect(csrfTokens.length).toBeGreaterThanOrEqual(1);
      // Either Tab A hit [403, 200] single recovery when its token lost the Set-Cookie race,
      // or won cleanly with [200] — never more than 1 retry and never accepted a stale token.
      expect(tabALoginPostStatuses.at(-1)).toBe(200);
      expect(tabALoginPostStatuses.length).toBeLessThanOrEqual(2);
      if (csrfTokens[0] !== tabBToken) {
        expect(tabALoginPostStatuses).toEqual([403, 200]);
      }
    } finally {
      await raceCtx.close();
    }
  });

  test("16. concurrent authenticated multi-tab profile updates succeed without clobbering", async ({
    browser,
  }) => {
    const email = uniqueEmail("multitab-auth");
    runDbFixture({
      action: "seed-user",
      email,
      password: TEST_PASSWORD,
      display_name: "Tab Initial",
      role: "listener",
    });

    const ctx = await browser.newContext();
    try {
      const tab1 = await ctx.newPage();
      await loginUserViaUi(tab1, { email });
      await tab1.goto("/account");
      await expect(tab1.getByText(email)).toBeVisible();

      const tab2 = await ctx.newPage();
      await tab2.goto("/account");
      await expect(tab2.getByText(email)).toBeVisible();

      // Tab 2 bootstraps CSRF and updates profile; Tab 1 still completes its update cleanly
      await tab2.getByLabel(/display name/i).fill("Updated From Tab 2");
      const patch2 = tab2.waitForResponse(
        (res) => res.url().endsWith("/users/me") && res.request().method() === "PATCH"
      );
      await tab2.getByRole("button", { name: /save changes/i }).click();
      expect((await patch2).status()).toBe(200);

      await tab1.getByLabel(/display name/i).fill("Updated From Tab 1");
      const patch1 = tab1.waitForResponse(
        (res) => res.url().endsWith("/users/me") && res.request().method() === "PATCH"
      );
      await tab1.getByRole("button", { name: /save changes/i }).click();
      expect((await patch1).status()).toBe(200);

      await tab2.reload();
      await expect(tab2.getByLabel(/display name/i)).toHaveValue("Updated From Tab 1");
    } finally {
      await ctx.close();
    }
  });

  test("17. duplicate protected Cookie headers are rejected fail-closed", async ({ request }) => {
    const dupCsrfRes = await request.post(`${nodeRequestApiBase}/auth/login`, {
      headers: {
        ...nodeRequestHostHeaders,
        Origin: EXPECTED_SPA_ORIGIN,
        "Content-Type": "application/json",
        "X-CSRF-Token": "v1.p.fake",
        Cookie: "tuneflow_csrf=v1.p.fake; tuneflow_csrf=v1.p.shadow",
      },
      data: { email: "dup@example.com", password: "password-1234" },
    });
    expect(dupCsrfRes.status()).toBe(403);
    const dupCsrfBody = (await dupCsrfRes.json()) as { error: { code: string } };
    expect(dupCsrfBody.error.code).toBe("csrf_invalid");

    const dupSessionRes = await request.get(`${nodeRequestApiBase}/auth/me`, {
      headers: {
        ...nodeRequestHostHeaders,
        Cookie: "tuneflow_session=tokA; tuneflow_session=tokB",
      },
    });
    expect(dupSessionRes.status()).toBe(401);
  });
});
