import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { MemoryRouter, Route, Routes, useLocation } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AppShell } from "@/app/AppShell";
import { AccountPage } from "@/features/auth/AccountPage";
import { LoginPage } from "@/features/auth/LoginPage";
import { ProtectedRoute } from "@/features/auth/ProtectedRoute";
import { RegisterPage } from "@/features/auth/RegisterPage";
import { sanitizeNextPath, sanitizePostAuthRedirect } from "@/features/auth/validation";
import { registerAuthUnauthenticatedHandler } from "@/shared/api/auth";
import { clearCsrfToken } from "@/shared/api/client";

function jsonResponse(body: unknown, status = 200, headers?: Record<string, string>): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: {
      "Content-Type": "application/json",
      ...headers,
    },
  });
}

function LocationDisplay() {
  const loc = useLocation();
  return <div data-testid="location-display">{`${loc.pathname}${loc.search}`}</div>;
}

function renderAuthApp(initialEntries: string[] = ["/"]) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  registerAuthUnauthenticatedHandler(queryClient);

  return {
    queryClient,
    ...render(
      <QueryClientProvider client={queryClient}>
        <MemoryRouter initialEntries={initialEntries}>
          <Routes>
            <Route element={<AppShell />}>
              <Route path="/" element={<div>Home Public</div>} />
              <Route path="/login" element={<LoginPage />} />
              <Route path="/register" element={<RegisterPage />} />
              <Route element={<ProtectedRoute />}>
                <Route path="/account" element={<AccountPage />} />
                <Route path="/playlists" element={<div>Protected Destination</div>} />
              </Route>
            </Route>
          </Routes>
          <LocationDisplay />
        </MemoryRouter>
      </QueryClientProvider>
    ),
  };
}

describe("Auth validation, pages, ProtectedRoute, and AppShell", () => {
  beforeEach(() => {
    clearCsrfToken();
    localStorage.clear();
    sessionStorage.clear();
  });

  afterEach(() => {
    vi.restoreAllMocks();
    clearCsrfToken();
    localStorage.clear();
    sessionStorage.clear();
  });

  it("sanitizes next paths strictly to prevent open redirects", () => {
    expect(sanitizeNextPath(null)).toBe("/");
    expect(sanitizeNextPath("")).toBe("/");
    expect(sanitizeNextPath("/account")).toBe("/account");
    expect(sanitizeNextPath("/account?tab=profile#top")).toBe("/account?tab=profile#top");

    for (const unsafe of [
      "//evil.com",
      "///evil.com",
      "/\\evil.com",
      "\\/evil.com",
      "/%5cevil.com",
      "https://evil.com/account",
      "http://evil.com",
      "javascript:alert(1)",
      "relative/path",
      "/bad/%E0%A4%A",
      "/bad\npath",
    ]) {
      expect(sanitizeNextPath(unsafe)).toBe("/");
    }

    expect(sanitizePostAuthRedirect("/login?next=/account")).toBe("/");
    expect(sanitizePostAuthRedirect("/register")).toBe("/");
    expect(sanitizePostAuthRedirect("/account?tab=1")).toBe("/account?tab=1");
  });

  it("validates login form, preserves verbatim password, handles 429 Retry-After, and redirects safely", async () => {
    let loginAttempts = 0;
    const rawPasswordWithSpaces = "  keep spaces Secret12! ";
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/auth/me")) {
        return jsonResponse({ error: { code: "unauthenticated", message: "No session", request_id: "1" } }, 401);
      }
      if (url.endsWith("/auth/csrf")) {
        return jsonResponse({ csrf_token: "v1.ctx.tok" });
      }
      if (url.endsWith("/auth/login")) {
        loginAttempts += 1;
        if (loginAttempts === 1) {
          return jsonResponse(
            { error: { code: "rate_limit_exceeded", message: "Too many", request_id: "2" } },
            429,
            { "Retry-After": "18" }
          );
        }
        const parsedBody = JSON.parse(String(init?.body)) as { email: string; password: string };
        expect(parsedBody.email).toBe("mira@example.com");
        expect(parsedBody.password).toBe(rawPasswordWithSpaces);
        return jsonResponse({
          id: "u-1",
          email: "mira@example.com",
          display_name: "Mira Listener",
          role: "listener",
          created_at: "2026-12-15T00:00:00Z",
        });
      }
      if (url.endsWith("/users/me")) {
        return jsonResponse({
          id: "u-1",
          email: "mira@example.com",
          display_name: "Mira Listener",
          role: "listener",
          is_active: true,
          created_at: "2026-12-15T00:00:00Z",
          updated_at: "2026-12-15T00:00:00Z",
        });
      }
      return jsonResponse({});
    });
    vi.stubGlobal("fetch", fetchMock);

    renderAuthApp(["/login?next=%2Faccount"]);

    expect(await screen.findByRole("heading", { name: /sign in to tuneflow/i })).toBeInTheDocument();

    // Client-side validation: empty form
    fireEvent.click(screen.getByRole("button", { name: /^sign in$/i }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/email address is required/i);

    fireEvent.change(screen.getByLabelText(/email address/i), {
      target: { value: "  MIRA@EXAMPLE.COM " },
    });
    fireEvent.click(screen.getByRole("button", { name: /^sign in$/i }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/password is required/i);

    // Rate-limited first attempt surfaces Retry-After
    fireEvent.change(screen.getByLabelText(/password/i), {
      target: { value: rawPasswordWithSpaces },
    });
    fireEvent.click(screen.getByRole("button", { name: /^sign in$/i }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/wait 18 seconds/i);

    // Second attempt succeeds and redirects to /account
    fireEvent.click(screen.getByRole("button", { name: /^sign in$/i }));
    expect(await screen.findByRole("heading", { name: /^account$/i })).toBeInTheDocument();
    expect(screen.getByTestId("location-display")).toHaveTextContent("/account");
    expect(localStorage.length).toBe(0);
    expect(sessionStorage.length).toBe(0);
  });

  it("validates registration inputs, shows 409 duplicate error, and registers listener", async () => {
    let regAttempt = 0;
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/auth/me")) {
        return jsonResponse({ error: { code: "unauthenticated", message: "No session", request_id: "1" } }, 401);
      }
      if (url.endsWith("/auth/csrf")) {
        return jsonResponse({ csrf_token: "v1.ctx.tok" });
      }
      if (url.endsWith("/auth/register")) {
        regAttempt += 1;
        if (regAttempt === 1) {
          return jsonResponse(
            {
              error: {
                code: "email_already_exists",
                message: "An account with this email already exists",
                request_id: "2",
              },
            },
            409
          );
        }
        return jsonResponse(
          {
            id: "u-2",
            email: "newuser@example.com",
            display_name: "New Listener",
            role: "listener",
            created_at: "2026-12-15T00:00:00Z",
          },
          201
        );
      }
      return jsonResponse({});
    });
    vi.stubGlobal("fetch", fetchMock);

    renderAuthApp(["/register"]);
    expect(await screen.findByRole("heading", { name: /create an account/i })).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText(/display name/i), {
      target: { value: "New Listener" },
    });
    fireEvent.change(screen.getByLabelText(/email address/i), {
      target: { value: "newuser@example.com" },
    });
    fireEvent.change(screen.getByLabelText(/password/i), {
      target: { value: "short" },
    });
    fireEvent.click(screen.getByRole("button", { name: /create account/i }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/at least 12 characters/i);

    fireEvent.change(screen.getByLabelText(/password/i), {
      target: { value: "            " },
    });
    fireEvent.click(screen.getByRole("button", { name: /create account/i }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/only of whitespace/i);

    fireEvent.change(screen.getByLabelText(/password/i), {
      target: { value: "valid-password-123" },
    });
    fireEvent.click(screen.getByRole("button", { name: /create account/i }));
    expect(await screen.findByRole("alert")).toHaveTextContent(/already exists/i);

    fireEvent.click(screen.getByRole("button", { name: /create account/i }));
    expect(await screen.findByText("Home Public")).toBeInTheDocument();
  });

  it("redirects anonymous visitor from ProtectedRoute with next and preserves session across ProtectedRoute", async () => {
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/auth/me")) {
        return jsonResponse({ error: { code: "unauthenticated", message: "No session", request_id: "1" } }, 401);
      }
      if (url.endsWith("/auth/csrf")) {
        return jsonResponse({ csrf_token: "v1.ctx.tok" });
      }
      if (url.endsWith("/auth/login")) {
        return jsonResponse({
          id: "u-3",
          email: "listener@example.com",
          display_name: "Route Tester",
          role: "listener",
          created_at: "2026-12-15T00:00:00Z",
        });
      }
      return jsonResponse({});
    });
    vi.stubGlobal("fetch", fetchMock);

    renderAuthApp(["/playlists?view=recent"]);

    await waitFor(() => {
      expect(screen.getByTestId("location-display")).toHaveTextContent(
        "/login?next=%2Fplaylists%3Fview%3Drecent"
      );
    });

    // Anonymous AppShell responsive navigation shows Sign in in both sidebar and mobile header
    const sidebar = screen.getByRole("complementary", { name: /sidebar/i });
    const header = screen.getByRole("banner");
    expect(within(sidebar).getByRole("link", { name: /sign in/i })).toBeInTheDocument();
    expect(within(sidebar).getByRole("link", { name: /create account/i })).toBeInTheDocument();
    expect(within(header).getByRole("link", { name: /sign in/i })).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText(/email address/i), {
      target: { value: "listener@example.com" },
    });
    fireEvent.change(screen.getByLabelText(/password/i), {
      target: { value: "strong-password-123" },
    });
    fireEvent.click(screen.getByRole("button", { name: /^sign in$/i }));

    expect(await screen.findByText("Protected Destination")).toBeInTheDocument();
    expect(screen.getByTestId("location-display")).toHaveTextContent("/playlists?view=recent");
  });

  it("displays account profile, updates display_name, logs out, and preserves PlayerBar audio element", async () => {
    const authUser = {
      id: "u-4",
      email: "account@example.com",
      display_name: "Initial Name",
      role: "listener",
      created_at: "2026-12-15T00:00:00Z",
    };

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/auth/me")) {
        return jsonResponse(authUser);
      }
      if (url.endsWith("/users/me") && init?.method === "GET") {
        return jsonResponse({
          ...authUser,
          is_active: true,
          updated_at: "2026-12-15T00:00:00Z",
        });
      }
      if (url.endsWith("/auth/csrf")) {
        return jsonResponse({ csrf_token: "v1.s.acct" });
      }
      if (url.endsWith("/users/me") && init?.method === "PATCH") {
        return jsonResponse({
          ...authUser,
          display_name: "Updated Listener",
          is_active: true,
          updated_at: "2026-12-15T01:00:00Z",
        });
      }
      if (url.endsWith("/auth/logout")) {
        return new Response(null, { status: 204 });
      }
      return jsonResponse({});
    });
    vi.stubGlobal("fetch", fetchMock);

    const { container } = renderAuthApp(["/account"]);
    const audioEl = container.querySelector("audio");
    expect(audioEl).not.toBeNull();

    expect(await screen.findByText("account@example.com")).toBeInTheDocument();
    const sidebar = screen.getByRole("complementary", { name: /sidebar/i });
    const header = screen.getByRole("banner");
    expect(within(sidebar).getByRole("link", { name: /initial name/i })).toBeInTheDocument();
    expect(within(header).getByRole("link", { name: /initial name/i })).toBeInTheDocument();

    const saveButton = screen.getByRole("button", { name: /save changes/i });
    expect(saveButton).toBeDisabled();

    fireEvent.change(screen.getByLabelText(/display name/i), {
      target: { value: "Updated Listener" },
    });
    expect(saveButton).toBeEnabled();
    fireEvent.click(saveButton);

    expect(await screen.findByRole("status")).toHaveTextContent(/profile updated/i);
    expect(within(sidebar).getByRole("link", { name: /updated listener/i })).toBeInTheDocument();

    // Logout from Account page
    const signOutButtons = screen.getAllByRole("button", { name: /sign out/i });
    fireEvent.click(signOutButtons[0]!);

    await waitFor(() => {
      expect(screen.getByTestId("location-display")).toHaveTextContent("/");
    });
    expect(within(sidebar).getByRole("link", { name: /sign in/i })).toBeInTheDocument();
    expect(container.querySelector("audio")).toBe(audioEl);
  });

  it("shows loading state during auth bootstrap and redirects when session expires on /account", async () => {
    let resolveAuth!: (res: Response) => void;
    const authUser = {
      id: "u-5",
      email: "expiring@example.com",
      display_name: "Expiring User",
      role: "listener",
      created_at: "2026-12-15T00:00:00Z",
    };

    const fetchMock = vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith("/auth/me")) {
        return new Promise<Response>((resolve) => {
          resolveAuth = resolve;
        });
      }
      if (url.endsWith("/users/me")) {
        return Promise.resolve(
          jsonResponse(
            { error: { code: "unauthenticated", message: "Session expired", request_id: "r-exp" } },
            401
          )
        );
      }
      return Promise.resolve(jsonResponse({}));
    });
    vi.stubGlobal("fetch", fetchMock);

    renderAuthApp(["/account"]);
    expect(screen.getByLabelText(/checking authentication/i)).toBeInTheDocument();

    resolveAuth(jsonResponse(authUser));

    // When /users/me returns 401, unauthenticated handler clears cache and ProtectedRoute redirects
    await waitFor(() => {
      expect(screen.getByTestId("location-display")).toHaveTextContent("/login?next=%2Faccount");
    });
  });
});
