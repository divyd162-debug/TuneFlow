import { ApiClientError } from "@/shared/api/client";

export const MIN_PASSWORD_LENGTH = 12;
export const MAX_PASSWORD_LENGTH = 128;
export const MAX_DISPLAY_NAME_LENGTH = 100;

const CANONICAL_EMAIL_RE =
  /^[a-z0-9!#$%&'*+/=?^_`{|}~-]+(\.[a-z0-9!#$%&'*+/=?^_`{|}~-]+)*@([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+([a-z]{2,63}|xn--[a-z0-9]{1,59})$/;

// eslint-disable-next-line no-control-regex
const CONTROL_CHARS_RE = /[\u0000-\u001f\u007f]/;

export function sanitizeNextPath(raw: string | null): string {
  if (!raw) {
    return "/";
  }
  const candidate = raw.trim();
  if (
    !candidate ||
    !candidate.startsWith("/") ||
    candidate.startsWith("//") ||
    candidate.includes("\\") ||
    candidate.toLowerCase().includes("%5c") ||
    CONTROL_CHARS_RE.test(candidate)
  ) {
    return "/";
  }

  try {
    const parsed = new URL(candidate, "https://tuneflow.invalid");
    if (
      parsed.origin !== "https://tuneflow.invalid" ||
      !parsed.pathname.startsWith("/") ||
      parsed.pathname.startsWith("//")
    ) {
      return "/";
    }
    decodeURIComponent(parsed.pathname);
    return `${parsed.pathname}${parsed.search}${parsed.hash}`;
  } catch {
    return "/";
  }
}

export function sanitizePostAuthRedirect(raw: string | null): string {
  const safePath = sanitizeNextPath(raw);
  const pathOnly = safePath.split(/[?#]/, 1)[0];
  if (pathOnly === "/login" || pathOnly === "/register") {
    return "/";
  }
  return safePath;
}

export function validateEmailInput(rawEmail: string): string | null {
  const normalized = rawEmail.trim().toLowerCase();
  if (!normalized) {
    return "Email address is required.";
  }
  if (normalized.length > 254 || !CANONICAL_EMAIL_RE.test(normalized)) {
    return "Please enter a valid email address.";
  }
  return null;
}

export function validateDisplayNameInput(rawName: string): string | null {
  const trimmed = rawName.trim();
  if (!trimmed) {
    return "Display name is required.";
  }
  if (trimmed.length > MAX_DISPLAY_NAME_LENGTH) {
    return `Display name must be at most ${MAX_DISPLAY_NAME_LENGTH} characters.`;
  }
  return null;
}

export function validateLoginPassword(password: string): string | null {
  if (password.length === 0) {
    return "Password is required.";
  }
  if (password.length > MAX_PASSWORD_LENGTH) {
    return `Password must be at most ${MAX_PASSWORD_LENGTH} characters.`;
  }
  return null;
}

export function validateRegisterPassword(password: string): string | null {
  if (password.length < MIN_PASSWORD_LENGTH) {
    return `Password must be at least ${MIN_PASSWORD_LENGTH} characters.`;
  }
  if (password.length > MAX_PASSWORD_LENGTH) {
    return `Password must be at most ${MAX_PASSWORD_LENGTH} characters.`;
  }
  if (!password.trim()) {
    return "Password cannot consist only of whitespace.";
  }
  return null;
}

export function formatAuthApiError(err: unknown): string {
  if (err instanceof ApiClientError) {
    if (err.status === 429) {
      const waitNote = err.retryAfterSeconds
        ? ` Please wait ${err.retryAfterSeconds} seconds and try again.`
        : " Please wait a moment and try again.";
      return `Too many attempts.${waitNote}`;
    }
    if (err.status === 503) {
      const retryNote = err.retryAfterSeconds
        ? ` Please retry in ${err.retryAfterSeconds} seconds.`
        : " Please try again shortly.";
      return `Authentication service is temporarily busy.${retryNote}`;
    }
    if (err.code === "csrf_invalid") {
      return "Your security token expired. Please try submitting again.";
    }
    if (err.code === "origin_not_allowed") {
      return "Request blocked because this origin is not permitted.";
    }
    return err.message;
  }
  return "Unable to reach the server. Please try again.";
}
