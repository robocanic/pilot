import { afterEach, describe, expect, it, vi } from "vitest";

import {
  ApiClient,
  ApiError,
  BaseHttpTransport,
  BrowserHttpTransport,
  type HttpRequest,
  type HttpResponse,
} from "@/api";

import { RecordingHttpTransport } from "./fakes";

class FailingTransport extends BaseHttpTransport {
  readonly #errorFactory: (request: HttpRequest) => unknown;

  public constructor(errorFactory: (request: HttpRequest) => unknown) {
    super();
    this.#errorFactory = errorFactory;
  }

  public override async request(request: HttpRequest): Promise<HttpResponse> {
    throw this.#errorFactory(request);
  }
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe("HTTP client hardening", () => {
  it("distinguishes timeout, caller abort, and network errors", async () => {
    vi.useFakeTimers();
    const fetchMock = vi.fn(
      (_url: string, init?: RequestInit) =>
        new Promise<Response>((_resolve, reject) => {
          init?.signal?.addEventListener("abort", () => {
            reject(init.signal?.reason ?? new DOMException("Aborted", "AbortError"));
          });
        }),
    );
    vi.stubGlobal("fetch", fetchMock);

    const timeoutClient = new ApiClient(new BrowserHttpTransport(100));
    const pendingTimeout = timeoutClient.listConversations();
    const timeoutAssertion = expect(pendingTimeout).rejects.toMatchObject({
      name: "ApiError",
      status: 0,
      code: "request_timeout",
    });
    await vi.advanceTimersByTimeAsync(120);
    await timeoutAssertion;

    const controller = new AbortController();
    const abortClient = new ApiClient(new BrowserHttpTransport(5000));
    const pendingAbort = abortClient.listConversations({}, controller.signal);
    controller.abort();
    await expect(pendingAbort).rejects.toMatchObject({
      name: "ApiError",
      status: 0,
      code: "request_aborted",
    });

    const networkClient = new ApiClient(
      new FailingTransport(() => new TypeError("Failed to fetch")),
    );
    await expect(networkClient.listConversations()).rejects.toMatchObject({
      name: "ApiError",
      status: 0,
      code: "network_error",
    });
  });

  it("enforces 204 via requestVoid for logout and deleteConversation", async () => {
    const transport = new RecordingHttpTransport([
      { status: 204, body: "" },
      { status: 204, body: "" },
      { status: 200, body: "{}" },
    ]);
    const client = new ApiClient(transport, {
      getCsrfToken: () => "token-1",
      onUnauthorized: async () => undefined,
    });

    await client.logout();
    await client.deleteConversation("123");
    await expect(client.deleteConversation("123")).rejects.toMatchObject({
      status: 200,
      code: "unexpected_http_error",
    });

    expect(transport.requests[0]?.headers?.["X-CSRF-Token"]).toBe("token-1");
    expect(transport.requests[1]?.headers?.["X-CSRF-Token"]).toBe("token-1");
  });

  it("retries protected mutating requests once on 403 csrf_failed and guards against loops", async () => {
    let csrfToken = "stale-token";
    const csrfErrorBody = JSON.stringify({
      error: {
        code: "csrf_failed",
        message: "CSRF token is invalid.",
        request_id: "req-csrf-1",
      },
    });
    const transport = new RecordingHttpTransport([
      { status: 403, body: csrfErrorBody },
      { status: 204, body: "" },
    ]);
    const refreshCsrfToken = vi.fn(async () => {
      csrfToken = "fresh-token";
      return csrfToken;
    });
    const client = new ApiClient(transport, {
      getCsrfToken: () => csrfToken,
      onUnauthorized: async () => undefined,
      refreshCsrfToken,
    });

    await client.deleteConversation("42");

    expect(refreshCsrfToken).toHaveBeenCalledOnce();
    expect(transport.requests).toHaveLength(2);
    expect(transport.requests[0]?.headers?.["X-CSRF-Token"]).toBe("stale-token");
    expect(transport.requests[1]?.headers?.["X-CSRF-Token"]).toBe("fresh-token");

    // Second consecutive 403 must not loop
    const loopTransport = new RecordingHttpTransport([
      { status: 403, body: csrfErrorBody },
      { status: 403, body: csrfErrorBody },
    ]);
    const loopRefresh = vi.fn(async () => "still-bad");
    const loopClient = new ApiClient(loopTransport, {
      getCsrfToken: () => "still-bad",
      onUnauthorized: async () => undefined,
      refreshCsrfToken: loopRefresh,
    });

    await expect(loopClient.deleteConversation("42")).rejects.toMatchObject({
      status: 403,
      code: "csrf_failed",
    });
    expect(loopRefresh).toHaveBeenCalledOnce();
    expect(loopTransport.requests).toHaveLength(2);
  });

  it("preserves original parse error as cause when HTTP error body is malformed", async () => {
    const transport = new RecordingHttpTransport([
      { status: 502, body: "<html>Bad Gateway</html>" },
    ]);
    const client = new ApiClient(transport);

    let caught: unknown;
    try {
      await client.listConversations();
    } catch (error: unknown) {
      caught = error;
    }

    expect(caught).toBeInstanceOf(ApiError);
    const apiError = caught as ApiError;
    expect(apiError.code).toBe("unexpected_http_error");
    expect(apiError.originalCause).toBeInstanceOf(Error);
  });
});
