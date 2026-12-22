const API_BASE_URL =
  import.meta.env.VITE_API_BASE_URL ?? "http://localhost:8000/api/v1";

const UNSAFE_METHODS = new Set(["POST", "PUT", "PATCH", "DELETE"]);

export type ApiErrorBody = {
  error: {
    code: string;
    message: string;
    request_id: string;
  };
};

export type ApiRequestOptions = {
  signal?: AbortSignal;
  skipCsrf?: boolean;
  skipAuthInvalidation?: boolean;
};

type CsrfTokenResponse = {
  csrf_token: string;
};

type UnauthenticatedHandler = () => void;

export class ApiClientError extends Error {
  readonly status: number;
  readonly code: string;
  readonly requestId?: string;
  readonly retryAfterSeconds?: number;

  constructor(
    status: number,
    code: string,
    message: string,
    requestId?: string,
    retryAfterSeconds?: number
  ) {
    super(message);
    this.name = "ApiClientError";
    this.status = status;
    this.code = code;
    this.requestId = requestId;
    this.retryAfterSeconds = retryAfterSeconds;
  }
}

let inMemoryCsrfToken: string | null = null;
let csrfEpoch = 0;
let inFlightCsrfFetch: { epoch: number; promise: Promise<string> } | null = null;
let onUnauthenticatedHandler: UnauthenticatedHandler | null = null;

function parseRetryAfterSeconds(rawHeader: string | null | undefined): number | undefined {
  if (!rawHeader) {
    return undefined;
  }
  const trimmed = rawHeader.trim();
  if (/^\d+$/.test(trimmed)) {
    const parsed = Number.parseInt(trimmed, 10);
    return Number.isFinite(parsed) && parsed >= 0 ? parsed : undefined;
  }
  const parsedDateMs = Date.parse(trimmed);
  if (Number.isFinite(parsedDateMs)) {
    return Math.max(1, Math.ceil((parsedDateMs - Date.now()) / 1000));
  }
  return undefined;
}

function isAbortSignal(value: unknown): value is AbortSignal {
  return (
    typeof AbortSignal !== "undefined" &&
    value instanceof AbortSignal
  );
}

function normalizeRequestOptions(
  optionsOrSignal?: AbortSignal | ApiRequestOptions
): ApiRequestOptions {
  if (!optionsOrSignal) {
    return {};
  }
  if (isAbortSignal(optionsOrSignal)) {
    return { signal: optionsOrSignal };
  }
  return optionsOrSignal;
}

async function parseResponse<T>(response: Response): Promise<T> {
  if (!response.ok) {
    const retryAfterSeconds = parseRetryAfterSeconds(
      response.headers?.get?.("Retry-After")
    );
    try {
      const payload = (await response.json()) as Partial<ApiErrorBody>;
      if (payload.error) {
        throw new ApiClientError(
          response.status,
          payload.error.code,
          payload.error.message,
          payload.error.request_id,
          retryAfterSeconds
        );
      }
    } catch (err) {
      if (err instanceof ApiClientError) {
        throw err;
      }
    }
    throw new ApiClientError(
      response.status,
      `http_${response.status}`,
      `Request failed with status ${response.status}`,
      undefined,
      retryAfterSeconds
    );
  }

  if (
    response.status === 204 ||
    response.status === 205 ||
    response.headers?.get?.("Content-Length") === "0"
  ) {
    return undefined as T;
  }

  return (await response.json()) as T;
}

export function getSessionEpoch(): number {
  return csrfEpoch;
}

export function clearCsrfToken(): void {
  inMemoryCsrfToken = null;
  csrfEpoch += 1;
  inFlightCsrfFetch = null;
}

export function setUnauthenticatedHandler(handler: UnauthenticatedHandler | null): void {
  onUnauthenticatedHandler = handler;
}

export async function fetchCsrfToken(forceRefresh = false): Promise<string> {
  if (!forceRefresh && inMemoryCsrfToken) {
    return inMemoryCsrfToken;
  }

  if (forceRefresh) {
    inMemoryCsrfToken = null;
    if (inFlightCsrfFetch && inFlightCsrfFetch.epoch === csrfEpoch) {
      return inFlightCsrfFetch.promise;
    }
  } else if (inFlightCsrfFetch && inFlightCsrfFetch.epoch === csrfEpoch) {
    return inFlightCsrfFetch.promise;
  }

  const targetEpoch = csrfEpoch;
  const fetchPromise = (async (): Promise<string> => {
    const response = await fetch(`${API_BASE_URL}/auth/csrf`, {
      method: "GET",
      headers: { Accept: "application/json" },
      credentials: "include",
      cache: "no-store",
    });
    const data = await parseResponse<CsrfTokenResponse>(response);
    if (!data || typeof data.csrf_token !== "string" || !data.csrf_token) {
      throw new ApiClientError(
        500,
        "csrf_bootstrap_invalid",
        "Received invalid CSRF token response from server"
      );
    }
    if (csrfEpoch === targetEpoch) {
      inMemoryCsrfToken = data.csrf_token;
    }
    return data.csrf_token;
  })().finally(() => {
    if (inFlightCsrfFetch?.promise === fetchPromise) {
      inFlightCsrfFetch = null;
    }
  });

  inFlightCsrfFetch = { epoch: targetEpoch, promise: fetchPromise };
  return fetchPromise;
}

async function refreshCsrfAfterInvalid(staleToken: string): Promise<string> {
  if (inMemoryCsrfToken && inMemoryCsrfToken !== staleToken) {
    return inMemoryCsrfToken;
  }
  if (inMemoryCsrfToken === staleToken) {
    inMemoryCsrfToken = null;
  }
  return fetchCsrfToken(true);
}

async function sendRequest<T>(
  method: "GET" | "POST" | "PUT" | "PATCH" | "DELETE",
  path: string,
  serializedBody: string | undefined,
  options: ApiRequestOptions,
  hasRetriedCsrf = false
): Promise<T> {
  const requestEpoch = csrfEpoch;
  const isUnsafe = UNSAFE_METHODS.has(method);
  const shouldAttachCsrf = isUnsafe && !options.skipCsrf;
  const headers: Record<string, string> = {
    Accept: "application/json",
  };

  if (serializedBody !== undefined) {
    headers["Content-Type"] = "application/json";
  }

  let sentCsrfToken: string | null = null;
  if (shouldAttachCsrf) {
    sentCsrfToken = await fetchCsrfToken();
    if (requestEpoch !== csrfEpoch) {
      throw new DOMException("Session changed before request was sent", "AbortError");
    }
    headers["X-CSRF-Token"] = sentCsrfToken;
  }

  const response = await fetch(`${API_BASE_URL}${path}`, {
    method,
    headers,
    credentials: "include",
    body: serializedBody,
    signal: options.signal,
  });

  try {
    return await parseResponse<T>(response);
  } catch (err) {
    if (err instanceof ApiClientError) {
      if (
        err.status === 403 &&
        err.code === "csrf_invalid" &&
        shouldAttachCsrf &&
        !hasRetriedCsrf &&
        sentCsrfToken !== null &&
        requestEpoch === csrfEpoch
      ) {
        await refreshCsrfAfterInvalid(sentCsrfToken);
        if (requestEpoch !== csrfEpoch) {
          throw err;
        }
        return sendRequest<T>(method, path, serializedBody, options, true);
      }

      if (
        err.status === 401 &&
        !options.skipAuthInvalidation &&
        requestEpoch === csrfEpoch
      ) {
        clearCsrfToken();
        onUnauthenticatedHandler?.();
      }
    }
    throw err;
  }
}

export async function apiGet<T>(
  path: string,
  options?: ApiRequestOptions
): Promise<T> {
  return sendRequest<T>("GET", path, undefined, options ?? {});
}

export async function apiPost<T>(
  path: string,
  body: unknown = {},
  optionsOrSignal?: AbortSignal | ApiRequestOptions
): Promise<T> {
  const serializedBody = body === undefined ? undefined : JSON.stringify(body);
  return sendRequest<T>(
    "POST",
    path,
    serializedBody,
    normalizeRequestOptions(optionsOrSignal)
  );
}

export async function apiPut<T>(
  path: string,
  body?: unknown,
  options?: ApiRequestOptions
): Promise<T> {
  const serializedBody = body === undefined ? undefined : JSON.stringify(body);
  return sendRequest<T>("PUT", path, serializedBody, options ?? {});
}

export async function apiPatch<T>(
  path: string,
  body: unknown = {},
  options?: ApiRequestOptions
): Promise<T> {
  const serializedBody = body === undefined ? undefined : JSON.stringify(body);
  return sendRequest<T>("PATCH", path, serializedBody, options ?? {});
}

export async function apiDelete<T>(
  path: string,
  body?: unknown,
  options?: ApiRequestOptions
): Promise<T> {
  const serializedBody = body === undefined ? undefined : JSON.stringify(body);
  return sendRequest<T>("DELETE", path, serializedBody, options ?? {});
}
