import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  ApiClientError,
  apiDelete,
  apiGet,
  apiPatch,
  apiPost,
  apiPut,
  clearCsrfToken,
  fetchCsrfToken,
  setUnauthenticatedHandler,
} from "@/shared/api/client";
import { requestPlaybackUrl } from "@/shared/api/playback";

function jsonResponse(body: unknown, status = 200, headers?: Record<string, string>): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: {
      "Content-Type": "application/json",
      ...headers,
    },
  });
}

describe("API client & CSRF lifecycle", () => {
  beforeEach(() => {
    clearCsrfToken();
    setUnauthenticatedHandler(null);
    localStorage.clear();
    sessionStorage.clear();
  });

  afterEach(() => {
    vi.restoreAllMocks();
    clearCsrfToken();
    setUnauthenticatedHandler(null);
    localStorage.clear();
    sessionStorage.clear();
  });

  it("bootstraps CSRF token once, injects X-CSRF-Token on unsafe methods, and preserves credentials", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/auth/csrf")) {
        return jsonResponse({ csrf_token: "v1.p.initial" });
      }
      if (url.endsWith("/users/me") && init?.method === "PATCH") {
        return jsonResponse({ id: "u-1", display_name: "Updated" });
      }
      if (url.endsWith("/items/1") && init?.method === "PUT") {
        return jsonResponse({ ok: true });
      }
      if (url.endsWith("/items/1") && init?.method === "DELETE") {
        return new Response(null, { status: 204 });
      }
      return jsonResponse({ items: [] });
    });
    vi.stubGlobal("fetch", fetchMock);

    await apiGet<{ items: unknown[] }>("/home");
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const getInit = fetchMock.mock.calls[0]?.[1];
    expect(getInit?.credentials).toBe("include");
    expect((getInit?.headers as Record<string, string>)["X-CSRF-Token"]).toBeUndefined();

    await apiPatch("/users/me", { display_name: "Updated" });
    await apiPut("/items/1", { name: "x" });
    const delResult = await apiDelete<void>("/items/1");
    expect(delResult).toBeUndefined();

    // Only 1 GET /auth/csrf call across 3 unsafe mutations
    const csrfCalls = fetchMock.mock.calls.filter(([u]) => String(u).endsWith("/auth/csrf"));
    expect(csrfCalls).toHaveLength(1);
    expect(csrfCalls[0]?.[1]?.credentials).toBe("include");

    const patchHeaders = fetchMock.mock.calls[2]?.[1]?.headers as Record<string, string>;
    const putHeaders = fetchMock.mock.calls[3]?.[1]?.headers as Record<string, string>;
    const delHeaders = fetchMock.mock.calls[4]?.[1]?.headers as Record<string, string>;
    expect(patchHeaders["X-CSRF-Token"]).toBe("v1.p.initial");
    expect(putHeaders["X-CSRF-Token"]).toBe("v1.p.initial");
    expect(delHeaders["X-CSRF-Token"]).toBe("v1.p.initial");

    expect(localStorage.length).toBe(0);
    expect(sessionStorage.length).toBe(0);
  });

  it("deduplicates concurrent CSRF bootstrap calls", async () => {
    let resolveCsrf!: (res: Response) => void;
    const fetchMock = vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/auth/csrf")) {
        return new Promise<Response>((resolve) => {
          resolveCsrf = resolve;
        });
      }
      return Promise.resolve(jsonResponse({ ok: true }));
    });
    vi.stubGlobal("fetch", fetchMock);

    const p1 = apiPost("/auth/login", { email: "a@example.com", password: "secret" });
    const p2 = fetchCsrfToken();

    resolveCsrf(jsonResponse({ csrf_token: "v1.p.deduped" }));
    const [, tok2] = await Promise.all([p1, p2]);
    expect(tok2).toBe("v1.p.deduped");

    const csrfCalls = fetchMock.mock.calls.filter(([u]) => String(u).endsWith("/auth/csrf"));
    expect(csrfCalls).toHaveLength(1);
  });

  it("skips CSRF bootstrap and X-CSRF-Token for playback URL requests while keeping credentials", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      jsonResponse({
        track_id: "t-1",
        url: "http://localhost:8000/api/v1/media/stream?key=a.mp3&sig=1",
        expires_at: "2026-12-15T00:00:00Z",
        content_type: "audio/mpeg",
        duration_ms: 120000,
      })
    );
    vi.stubGlobal("fetch", fetchMock);

    await requestPlaybackUrl("t-1");
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [, init] = fetchMock.mock.calls[0]!;
    expect(init?.credentials).toBe("include");
    expect((init?.headers as Record<string, string>)["X-CSRF-Token"]).toBeUndefined();
  });

  it("retries exactly once on 403 csrf_invalid and replays original JSON body", async () => {
    let csrfCallNum = 0;
    let patchAttempt = 0;
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      expect(init?.credentials).toBe("include");
      const url = String(input);
      if (url.endsWith("/auth/csrf")) {
        csrfCallNum += 1;
        return jsonResponse({ csrf_token: csrfCallNum === 1 ? "v1.s.stale" : "v1.s.fresh" });
      }
      if (url.endsWith("/users/me")) {
        patchAttempt += 1;
        if (patchAttempt === 1) {
          return jsonResponse(
            { error: { code: "csrf_invalid", message: "CSRF validation failed", request_id: "r1" } },
            403
          );
        }
        return jsonResponse({ id: "u-1", display_name: "Replayed" });
      }
      return jsonResponse({});
    });
    vi.stubGlobal("fetch", fetchMock);

    const res = await apiPatch<{ id: string; display_name: string }>("/users/me", {
      display_name: "Replayed",
    });
    expect(res.display_name).toBe("Replayed");
    expect(patchAttempt).toBe(2);

    const patchCalls = fetchMock.mock.calls.filter(([u]) => String(u).endsWith("/users/me"));
    expect((patchCalls[0]?.[1]?.headers as Record<string, string>)["X-CSRF-Token"]).toBe("v1.s.stale");
    expect((patchCalls[1]?.[1]?.headers as Record<string, string>)["X-CSRF-Token"]).toBe("v1.s.fresh");
    expect(patchCalls[1]?.[1]?.body).toBe(JSON.stringify({ display_name: "Replayed" }));
  });

  it("stops after one retry if 403 csrf_invalid persists", async () => {
    let patchAttempt = 0;
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      if (String(input).endsWith("/auth/csrf")) {
        return jsonResponse({ csrf_token: `v1.s.tok${fetchMock.mock.calls.length}` });
      }
      patchAttempt += 1;
      return jsonResponse(
        { error: { code: "csrf_invalid", message: "CSRF validation failed", request_id: "r2" } },
        403
      );
    });
    vi.stubGlobal("fetch", fetchMock);

    await expect(apiPatch("/users/me", { display_name: "Nope" })).rejects.toMatchObject({
      status: 403,
      code: "csrf_invalid",
    });
    expect(patchAttempt).toBe(2);
  });

  it("never retries 403 forbidden, 403 origin_not_allowed, or 429 and parses Retry-After", async () => {
    const cases: Array<{
      status: number;
      code: string;
      message: string;
      headers?: Record<string, string>;
    }> = [
      { status: 403, code: "forbidden", message: "Forbidden" },
      { status: 403, code: "origin_not_allowed", message: "Bad origin" },
      {
        status: 429,
        code: "rate_limit_exceeded",
        message: "Slow down",
        headers: { "Retry-After": "42" },
      },
    ];
    for (const errCase of cases) {
      clearCsrfToken();
      let postCount = 0;
      const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
        if (String(input).endsWith("/auth/csrf")) {
          return jsonResponse({ csrf_token: "v1.s.tok" });
        }
        postCount += 1;
        return jsonResponse(
          { error: { code: errCase.code, message: errCase.message, request_id: "r3" } },
          errCase.status,
          errCase.headers
        );
      });
      vi.stubGlobal("fetch", fetchMock);

      let caught: unknown;
      try {
        await apiPost("/auth/login", { email: "a@example.com", password: "pw" });
      } catch (err) {
        caught = err;
      }

      expect(postCount).toBe(1);
      expect(caught).toBeInstanceOf(ApiClientError);
      expect((caught as ApiClientError).code).toBe(errCase.code);
      if (errCase.status === 429) {
        expect((caught as ApiClientError).retryAfterSeconds).toBe(42);
      }
    }
  });

  it("deduplicates concurrent csrf_invalid refresh across simultaneous failing requests", async () => {
    let csrfFetches = 0;
    let firstWave = true;
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/auth/csrf")) {
        csrfFetches += 1;
        return jsonResponse({ csrf_token: csrfFetches === 1 ? "v1.s.old" : "v1.s.new" });
      }
      const sentTok = (init?.headers as Record<string, string>)["X-CSRF-Token"];
      if (sentTok === "v1.s.old" && firstWave) {
        return jsonResponse(
          { error: { code: "csrf_invalid", message: "CSRF validation failed", request_id: "r-conc" } },
          403
        );
      }
      firstWave = false;
      return jsonResponse({ ok: true, token: sentTok });
    });
    vi.stubGlobal("fetch", fetchMock);

    await fetchCsrfToken();
    const [r1, r2] = await Promise.all([
      apiPatch<{ ok: boolean; token: string }>("/users/me", { display_name: "A" }),
      apiPatch<{ ok: boolean; token: string }>("/users/me", { display_name: "B" }),
    ]);

    expect(r1).toEqual({ ok: true, token: "v1.s.new" });
    expect(r2).toEqual({ ok: true, token: "v1.s.new" });
    // 1 initial bootstrap + 1 shared refresh (deduplicated)
    expect(csrfFetches).toBe(2);
  });

  it("invokes unauthenticated handler and clears CSRF token on 401 unless skipped", async () => {
    const onUnauth = vi.fn();
    setUnauthenticatedHandler(onUnauth);

    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      if (String(input).endsWith("/auth/csrf")) {
        return jsonResponse({ csrf_token: "v1.s.valid" });
      }
      return jsonResponse(
        { error: { code: "unauthenticated", message: "Authentication required", request_id: "r4" } },
        401
      );
    });
    vi.stubGlobal("fetch", fetchMock);

    await fetchCsrfToken();

    await expect(apiGet("/auth/me", { skipAuthInvalidation: true })).rejects.toMatchObject({
      status: 401,
    });
    expect(onUnauth).not.toHaveBeenCalled();

    await expect(apiGet("/users/me")).rejects.toMatchObject({ status: 401 });
    expect(onUnauth).toHaveBeenCalledTimes(1);

    // Token was cleared, so next fetchCsrfToken hits /auth/csrf again
    await fetchCsrfToken();
    const csrfCalls = fetchMock.mock.calls.filter(([u]) => String(u).endsWith("/auth/csrf"));
    expect(csrfCalls).toHaveLength(2);
  });

  it("never touches document.cookie, localStorage, or sessionStorage during auth and CSRF flows", async () => {
    const cookieDescriptor = Object.getOwnPropertyDescriptor(Document.prototype, "cookie");
    const cookieGetterSpy = vi.fn(() => "tuneflow_csrf=shadow");
    const cookieSetterSpy = vi.fn();
    Object.defineProperty(document, "cookie", {
      configurable: true,
      get: cookieGetterSpy,
      set: cookieSetterSpy,
    });
    const setItemSpy = vi.spyOn(Storage.prototype, "setItem");
    const getItemSpy = vi.spyOn(Storage.prototype, "getItem");

    try {
      const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
        if (String(input).endsWith("/auth/csrf")) {
          return jsonResponse({ csrf_token: "v1.s.inmemory" });
        }
        return jsonResponse({ ok: true });
      });
      vi.stubGlobal("fetch", fetchMock);

      await fetchCsrfToken();
      await apiPost("/auth/login", { email: "a@example.com", password: "pw" });

      expect(cookieGetterSpy).not.toHaveBeenCalled();
      expect(cookieSetterSpy).not.toHaveBeenCalled();
      expect(setItemSpy).not.toHaveBeenCalled();
      expect(getItemSpy).not.toHaveBeenCalled();
      expect(localStorage.length).toBe(0);
      expect(sessionStorage.length).toBe(0);
    } finally {
      if (cookieDescriptor) {
        Object.defineProperty(Document.prototype, "cookie", cookieDescriptor);
      }
      // Remove own property override cleanly so document falls back to Document.prototype.cookie
      delete (document as unknown as Record<string, unknown>).cookie;
    }
  });
});
