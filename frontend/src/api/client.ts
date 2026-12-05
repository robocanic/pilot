import {
  type EntityId,
  type ErrorEnvelope,
  parseErrorEnvelope,
  ValidationError,
} from "@/types";

export type HttpMethod = "GET" | "POST" | "PATCH" | "DELETE";

export type HttpRequest = Readonly<{
  method: HttpMethod;
  url: string;
  body?: string;
  headers?: Readonly<Record<string, string>>;
  signal?: AbortSignal;
  timeoutMs?: number;
}>;

export type HttpResponse = Readonly<{
  status: number;
  body: string;
}>;

export const API_BASE_PATH = "/api/v1";
export const DEFAULT_HTTP_TIMEOUT_MS = 15_000;

export type RequestAuthentication = "anonymous" | "bootstrap" | "protected";

export type ApiClientAuthContext = Readonly<{
  getCsrfToken: () => string | null;
  onUnauthorized: () => Promise<void>;
  refreshCsrfToken?: () => Promise<string | null>;
}>;

class HttpTimeoutSignalError extends Error {
  public constructor(timeoutMs: number) {
    super(`Request timed out after ${timeoutMs}ms.`);
    this.name = "HttpTimeoutSignalError";
  }
}

export abstract class BaseHttpTransport {
  public abstract request(request: HttpRequest): Promise<HttpResponse>;
}

export class BrowserHttpTransport extends BaseHttpTransport {
  readonly #defaultTimeoutMs: number;

  public constructor(defaultTimeoutMs: number = DEFAULT_HTTP_TIMEOUT_MS) {
    super();
    this.#defaultTimeoutMs = defaultTimeoutMs;
  }

  public override async request(request: HttpRequest): Promise<HttpResponse> {
    const timeoutMs = request.timeoutMs ?? this.#defaultTimeoutMs;
    const controller = new AbortController();
    let timedOut = false;
    let timerId: ReturnType<typeof setTimeout> | null = null;

    const externalSignal = request.signal;
    const onExternalAbort = (): void => {
      controller.abort(externalSignal?.reason);
    };

    if (externalSignal !== undefined) {
      if (externalSignal.aborted) {
        controller.abort(externalSignal.reason);
      } else {
        externalSignal.addEventListener("abort", onExternalAbort, { once: true });
      }
    }

    if (timeoutMs > 0 && Number.isFinite(timeoutMs)) {
      timerId = setTimeout(() => {
        timedOut = true;
        controller.abort(new HttpTimeoutSignalError(timeoutMs));
      }, timeoutMs);
    }

    try {
      const response = await fetch(request.url, {
        method: request.method,
        body: request.body,
        headers: request.headers,
        signal: controller.signal,
        credentials: "same-origin",
      });
      return {
        status: response.status,
        body: await response.text(),
      };
    } catch (error: unknown) {
      if (timedOut) {
        throw new HttpTimeoutSignalError(timeoutMs);
      }
      throw error;
    } finally {
      if (timerId !== null) {
        clearTimeout(timerId);
      }
      externalSignal?.removeEventListener("abort", onExternalAbort);
    }
  }
}

export class ApiError extends Error {
  public readonly status: number;
  public readonly code: string;
  public readonly requestId: string | null;
  public readonly originalCause: unknown;

  public constructor(
    status: number,
    code: string,
    message: string,
    requestId: string | null,
    cause?: unknown,
  ) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.requestId = requestId;
    this.originalCause = cause;
  }
}

export class HttpClientCore {
  readonly #transport: BaseHttpTransport;
  readonly #auth: ApiClientAuthContext;

  public constructor(
    transport: BaseHttpTransport,
    auth: ApiClientAuthContext = {
      getCsrfToken: () => null,
      onUnauthorized: async () => undefined,
    },
  ) {
    this.#transport = transport;
    this.#auth = auth;
  }

  public async requestJson<Result>(
    method: HttpMethod,
    path: string,
    parser: (value: unknown) => Result,
    body?: object,
    signal?: AbortSignal,
    expectedStatus?: number,
    authentication: RequestAuthentication = "protected",
    timeoutMs?: number,
  ): Promise<Result> {
    const response = await this.#executeWithCsrfRetry(
      {
        method,
        url: `${API_BASE_PATH}${path}`,
        body: body === undefined ? undefined : JSON.stringify(body),
        signal,
        timeoutMs,
      },
      expectedStatus,
      authentication,
    );
    let value: unknown;
    try {
      value = JSON.parse(response.body);
    } catch (error: unknown) {
      throw new ApiError(
        response.status,
        "invalid_server_response",
        "The server returned invalid JSON.",
        null,
        error,
      );
    }
    try {
      return parser(value);
    } catch (error: unknown) {
      if (error instanceof ValidationError) {
        throw new ApiError(
          response.status,
          "invalid_server_response",
          "The server response did not match the public contract.",
          null,
          error,
        );
      }
      throw error;
    }
  }

  public async requestVoid(
    method: HttpMethod,
    path: string,
    signal?: AbortSignal,
    expectedStatus: number = 204,
    authentication: RequestAuthentication = "protected",
    timeoutMs?: number,
  ): Promise<void> {
    await this.#executeWithCsrfRetry(
      {
        method,
        url: `${API_BASE_PATH}${path}`,
        signal,
        timeoutMs,
      },
      expectedStatus,
      authentication,
    );
  }

  async #executeWithCsrfRetry(
    request: HttpRequest,
    expectedStatus: number | undefined,
    authentication: RequestAuthentication,
    retriedCsrf = false,
  ): Promise<HttpResponse> {
    const response = await this.#send(request, authentication);
    if (isExpectedStatus(response.status, expectedStatus)) {
      return response;
    }
    const error = mapHttpError(response);
    if (
      !retriedCsrf &&
      authentication === "protected" &&
      request.method !== "GET" &&
      response.status === 403 &&
      error.code === "csrf_failed" &&
      this.#auth.refreshCsrfToken !== undefined
    ) {
      const refreshedToken = await this.#auth.refreshCsrfToken();
      if (refreshedToken !== null) {
        return this.#executeWithCsrfRetry(
          request,
          expectedStatus,
          authentication,
          true,
        );
      }
    }
    if (response.status === 401 && authentication === "protected") {
      await this.#auth.onUnauthorized();
    }
    throw error;
  }

  async #send(
    request: HttpRequest,
    authentication: RequestAuthentication,
  ): Promise<HttpResponse> {
    const headers: Record<string, string> = {};
    if (request.body !== undefined) {
      headers["Content-Type"] = "application/json";
    }
    const csrfToken = this.#auth.getCsrfToken();
    if (
      authentication === "protected" &&
      request.method !== "GET" &&
      csrfToken !== null
    ) {
      headers["X-CSRF-Token"] = csrfToken;
    }
    try {
      return await this.#transport.request({
        ...request,
        ...(Object.keys(headers).length === 0 ? {} : { headers }),
      });
    } catch (error: unknown) {
      if (error instanceof HttpTimeoutSignalError) {
        throw new ApiError(
          0,
          "request_timeout",
          "The request timed out.",
          null,
          error,
        );
      }
      if (isAbortError(error, request.signal)) {
        throw new ApiError(
          0,
          "request_aborted",
          "The request was cancelled.",
          null,
          error,
        );
      }
      throw new ApiError(
        0,
        "network_error",
        "The server could not be reached.",
        null,
        error,
      );
    }
  }
}

export function encodeEntityId(value: EntityId): string {
  return encodeURIComponent(value);
}

function isExpectedStatus(
  status: number,
  expectedStatus: number | undefined,
): boolean {
  if (expectedStatus !== undefined) {
    return status === expectedStatus;
  }
  return status >= 200 && status < 300;
}

function isAbortError(error: unknown, signal: AbortSignal | undefined): boolean {
  if (signal?.aborted === true) {
    return true;
  }
  if (error instanceof DOMException && error.name === "AbortError") {
    return true;
  }
  return error instanceof Error && error.name === "AbortError";
}

function mapHttpError(response: HttpResponse): ApiError {
  let envelope: ErrorEnvelope;
  try {
    const value: unknown = JSON.parse(response.body);
    envelope = parseErrorEnvelope(value);
  } catch (error: unknown) {
    return new ApiError(
      response.status,
      "unexpected_http_error",
      "The request could not be completed.",
      null,
      error,
    );
  }
  return new ApiError(
    response.status,
    envelope.error.code,
    envelope.error.message,
    envelope.error.request_id,
  );
}
