import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { safeInternalPath } from "@/context/AuthContext";
import type { SessionInvalidDetail } from "@/lib/api";

const CSRF_URL = "/auth/csrf";
const REFRESH_URL = "/auth/refresh";

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function errorResponse(status: number, code: string, message = code): Response {
  return jsonResponse(
    { error: { code, message, retryable: false, request_id: "req-test" } },
    status,
  );
}

describe("API client session lifecycle", () => {
  beforeEach(() => {
    vi.resetModules();
    vi.unstubAllGlobals();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("refreshes once and retries the original request only once", async () => {
    const api = await import("@/lib/api");
    let originalAttempts = 0;
    let refreshAttempts = 0;
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith(CSRF_URL)) return jsonResponse({ csrf_token: "csrf-test" });
      if (url.endsWith(REFRESH_URL)) {
        refreshAttempts += 1;
        return jsonResponse({ user: {}, tenant: {} });
      }
      originalAttempts += 1;
      if (originalAttempts === 1) return errorResponse(401, "AUTHENTICATION_ERROR");
      return jsonResponse({ ok: true });
    });
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.apiRequest<{ ok: boolean }>("/users/me")).resolves.toEqual({
      ok: true,
    });
    expect(refreshAttempts).toBe(1);
    expect(originalAttempts).toBe(2);
  });

  it("reports a revoked refresh token as a session error and emits one event", async () => {
    const api = await import("@/lib/api");
    const events: CustomEvent<SessionInvalidDetail>[] = [];
    const listener = (event: Event) => {
      events.push(event as CustomEvent<SessionInvalidDetail>);
    };
    window.addEventListener(api.SESSION_INVALID_EVENT, listener);

    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith(CSRF_URL)) return jsonResponse({ csrf_token: "csrf-test" });
      if (url.endsWith(REFRESH_URL)) {
        return errorResponse(401, "SESSION_REVOKED", "Session has expired");
      }
      return errorResponse(401, "AUTHENTICATION_ERROR");
    });
    vi.stubGlobal("fetch", fetchMock);

    try {
      await expect(api.apiRequest("/users/me")).rejects.toMatchObject({
        status: 401,
        code: "SESSION_REVOKED",
        kind: "session",
      });
    } finally {
      window.removeEventListener(api.SESSION_INVALID_EVENT, listener);
    }

    expect(events).toHaveLength(1);
    expect(events[0].detail.code).toBe("SESSION_REVOKED");
  });

  it("does not treat a refresh network failure as a revoked session", async () => {
    const api = await import("@/lib/api");
    const events: Event[] = [];
    const listener = (event: Event) => events.push(event);
    window.addEventListener(api.SESSION_INVALID_EVENT, listener);

    let refreshCalls = 0;
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith(CSRF_URL)) return jsonResponse({ csrf_token: "csrf-test" });
      if (url.endsWith(REFRESH_URL)) {
        refreshCalls += 1;
        throw new TypeError("network down");
      }
      return errorResponse(401, "AUTHENTICATION_ERROR");
    });
    vi.stubGlobal("fetch", fetchMock);

    try {
      await expect(api.apiRequest("/users/me")).rejects.toMatchObject({
        code: "NETWORK_ERROR",
        kind: "network",
      });
    } finally {
      window.removeEventListener(api.SESSION_INVALID_EVENT, listener);
    }

    expect(refreshCalls).toBe(1);
    expect(events).toHaveLength(0);
  });

  it("keeps CSRF failures distinct from session expiry", async () => {
    const api = await import("@/lib/api");
    const events: Event[] = [];
    const listener = (event: Event) => events.push(event);
    window.addEventListener(api.SESSION_INVALID_EVENT, listener);

    let refreshCalls = 0;
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith(CSRF_URL)) return jsonResponse({ csrf_token: "csrf-test" });
      if (url.endsWith(REFRESH_URL)) {
        refreshCalls += 1;
        return errorResponse(403, "CSRF_VALIDATION_FAILED");
      }
      return errorResponse(401, "AUTHENTICATION_ERROR");
    });
    vi.stubGlobal("fetch", fetchMock);

    try {
      await expect(api.apiRequest("/users/me")).rejects.toMatchObject({
        status: 403,
        code: "CSRF_VALIDATION_FAILED",
        kind: "csrf",
      });
    } finally {
      window.removeEventListener(api.SESSION_INVALID_EVENT, listener);
    }

    expect(refreshCalls).toBe(2);
    expect(events).toHaveLength(0);
  });

  it("uses a single refresh for concurrent expired access tokens", async () => {
    const api = await import("@/lib/api");
    const attempts = new Map<string, number>();
    let refreshCalls = 0;
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith(CSRF_URL)) return jsonResponse({ csrf_token: "csrf-test" });
      if (url.endsWith(REFRESH_URL)) {
        refreshCalls += 1;
        return jsonResponse({ user: {}, tenant: {} });
      }
      const seen = (attempts.get(url) ?? 0) + 1;
      attempts.set(url, seen);
      if (seen === 1) return errorResponse(401, "AUTHENTICATION_ERROR");
      return jsonResponse({ ok: true });
    });
    vi.stubGlobal("fetch", fetchMock);

    const [profile, history] = await Promise.all([
      api.apiRequest<{ ok: boolean }>("/users/me"),
      api.apiRequest<{ ok: boolean }>("/history"),
    ]);

    expect(profile).toEqual({ ok: true });
    expect(history).toEqual({ ok: true });
    expect(refreshCalls).toBe(1);
  });

  it("classifies request timeouts separately from HTTP errors", async () => {
    const api = await import("@/lib/api");
    const fetchMock = vi.fn(
      (_input: RequestInfo | URL, init?: RequestInit) =>
        new Promise<Response>((_resolve, reject) => {
          init?.signal?.addEventListener("abort", () => {
            reject(new DOMException("Aborted", "AbortError"));
          });
        }),
    );
    vi.stubGlobal("fetch", fetchMock);

    await expect(api.apiRequest("/slow", { timeoutMs: 5 })).rejects.toMatchObject({
      code: "REQUEST_TIMEOUT",
      kind: "timeout",
    });
  });
});

describe("safeInternalPath", () => {
  it("accepts only same-origin internal paths", () => {
    expect(safeInternalPath("/ads/29359699450323156?platform=meta")).toBe(
      "/ads/29359699450323156?platform=meta",
    );
    expect(safeInternalPath("/login?next=%2Fads%2F123#top")).toBe(
      "/login?next=%2Fads%2F123#top",
    );
    expect(safeInternalPath("//evil.example/ads")).toBeNull();
    expect(safeInternalPath("https://evil.example/ads")).toBeNull();
    expect(safeInternalPath("/\\evil.example")).toBeNull();
    expect(safeInternalPath("javascript:alert(1)")).toBeNull();
  });
});
