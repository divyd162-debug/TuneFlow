import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import {
  authQueryKeys,
  registerAuthUnauthenticatedHandler,
  useAuthQuery,
  useLoginMutation,
  useLogoutMutation,
  useRegisterMutation,
  useUpdateProfileMutation,
  useUserProfileQuery,
} from "@/shared/api/auth";
import { clearCsrfToken, fetchCsrfToken } from "@/shared/api/client";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function createWrapper(queryClient: QueryClient) {
  return function Wrapper({ children }: { children: ReactNode }) {
    return <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>;
  };
}

describe("Auth TanStack Query hooks", () => {
  beforeEach(() => {
    clearCsrfToken();
  });

  afterEach(() => {
    vi.restoreAllMocks();
    clearCsrfToken();
  });

  it("maps anonymous 401 on /auth/me to null without retries", async () => {
    const queryClient = new QueryClient();
    const fetchMock = vi.fn().mockResolvedValue(
      jsonResponse(
        { error: { code: "unauthenticated", message: "Authentication required", request_id: "r1" } },
        401
      )
    );
    vi.stubGlobal("fetch", fetchMock);

    const { result } = renderHook(() => useAuthQuery(), { wrapper: createWrapper(queryClient) });
    await waitFor(() => expect(result.current.isSuccess).toBe(true));

    expect(result.current.data).toBeNull();
    expect(result.current.isError).toBe(false);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it("rotates CSRF token on login and register and updates auth cache", async () => {
    const queryClient = new QueryClient();
    let csrfSequence = 0;
    const userPayload = {
      id: "user-1",
      email: "mira@example.com",
      display_name: "Mira Listener",
      role: "listener",
      created_at: "2026-12-15T00:00:00Z",
    };

    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/auth/csrf")) {
        csrfSequence += 1;
        return jsonResponse({ csrf_token: `v1.ctx.tok${csrfSequence}` });
      }
      if (url.endsWith("/auth/register")) {
        return jsonResponse(userPayload, 201);
      }
      if (url.endsWith("/auth/login")) {
        return jsonResponse(userPayload, 200);
      }
      return jsonResponse({});
    });
    vi.stubGlobal("fetch", fetchMock);

    const wrapper = createWrapper(queryClient);
    const { result: registerHook } = renderHook(() => useRegisterMutation(), { wrapper });

    await act(async () => {
      await registerHook.current.mutateAsync({
        email: "mira@example.com",
        password: "correct horse battery staple",
        display_name: "Mira Listener",
      });
    });

    expect(queryClient.getQueryData(authQueryKeys.me)).toEqual(userPayload);
    // Token 1 was pre-auth; post-register refreshed token 2 immediately into memory
    expect(await fetchCsrfToken()).toBe("v1.ctx.tok2");

    const { result: loginHook } = renderHook(() => useLoginMutation(), { wrapper });
    await act(async () => {
      await loginHook.current.mutateAsync({
        email: "mira@example.com",
        password: "correct horse battery staple",
      });
    });
    expect(await fetchCsrfToken()).toBe("v1.ctx.tok3");
  });

  it("updates caches on profile edit, clears caches on logout, and handles 401 session expiry", async () => {
    const queryClient = new QueryClient();
    const unregister = registerAuthUnauthenticatedHandler(queryClient);

    const initialUser = {
      id: "user-1",
      email: "mira@example.com",
      display_name: "Mira Listener",
      role: "listener" as const,
      created_at: "2026-12-15T00:00:00Z",
    };
    queryClient.setQueryData(authQueryKeys.me, initialUser);

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/auth/csrf")) {
        return jsonResponse({ csrf_token: "v1.s.session" });
      }
      if (url.endsWith("/users/me") && init?.method === "PATCH") {
        return jsonResponse({
          ...initialUser,
          display_name: "Mira Updated",
          is_active: true,
          updated_at: "2026-12-15T01:00:00Z",
        });
      }
      if (url.endsWith("/auth/logout")) {
        return new Response(null, { status: 204 });
      }
      if (url.endsWith("/users/me") && init?.method === "GET") {
        return jsonResponse(
          { error: { code: "unauthenticated", message: "Expired", request_id: "r5" } },
          401
        );
      }
      return jsonResponse({});
    });
    vi.stubGlobal("fetch", fetchMock);

    const wrapper = createWrapper(queryClient);
    const { result: updateHook } = renderHook(() => useUpdateProfileMutation(), { wrapper });

    await act(async () => {
      await updateHook.current.mutateAsync({ display_name: "Mira Updated" });
    });
    expect(queryClient.getQueryData(authQueryKeys.me)).toMatchObject({
      display_name: "Mira Updated",
    });

    const { result: logoutHook } = renderHook(() => useLogoutMutation(), { wrapper });
    await act(async () => {
      await logoutHook.current.mutateAsync();
    });
    expect(queryClient.getQueryData(authQueryKeys.me)).toBeNull();
    expect(queryClient.getQueryData(authQueryKeys.profile)).toBeUndefined();

    // Simulate expired session hitting /users/me triggers unauthenticated handler
    queryClient.setQueryData(authQueryKeys.me, initialUser);
    renderHook(() => useUserProfileQuery(true), { wrapper });
    await waitFor(() => expect(queryClient.getQueryData(authQueryKeys.me)).toBeNull());
    expect(queryClient.getQueryData(authQueryKeys.profile)).toBeUndefined();

    unregister();
  });
});
