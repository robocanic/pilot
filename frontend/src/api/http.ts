import {
  type BootstrapResponse,
  type ConversationListResponse,
  type ConversationResponse,
  type ConversationSubmitRequest,
  type ConversationUpdate,
  type CursorPageQuery,
  type EntityId,
  type ErrorEnvelope,
  type LoginRequest,
  type RegisterRequest,
  type TurnListResponse,
  type TurnMessagesResponse,
  type TurnResponse,
  type TurnSubmissionResponse,
  parseBootstrapResponse,
  parseConversationListResponse,
  parseConversationResponse,
  parseErrorEnvelope,
  parseTurnListResponse,
  parseTurnMessagesResponse,
  parseTurnResponse,
  parseTurnSubmissionResponse,
  ValidationError,
} from "@/types";

export type HttpMethod = "GET" | "POST" | "PATCH" | "DELETE";

export type HttpRequest = Readonly<{
  method: HttpMethod;
  url: string;
  body?: string;
  headers?: Readonly<Record<string, string>>;
  signal?: AbortSignal;
}>;

export type HttpResponse = Readonly<{
  status: number;
  body: string;
}>;

export abstract class BaseHttpTransport {
  public abstract request(request: HttpRequest): Promise<HttpResponse>;
}

export class BrowserHttpTransport extends BaseHttpTransport {
  public override async request(request: HttpRequest): Promise<HttpResponse> {
    const response = await fetch(request.url, {
      method: request.method,
      body: request.body,
      headers: request.headers,
      signal: request.signal,
      credentials: "same-origin",
    });
    return {
      status: response.status,
      body: await response.text(),
    };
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

export type ListQuery = CursorPageQuery;

const API_BASE_PATH = "/api/v1";

type RequestAuthentication = "anonymous" | "bootstrap" | "protected";

export type ApiClientAuthContext = Readonly<{
  getCsrfToken: () => string | null;
  onUnauthorized: () => Promise<void>;
}>;

let browserCsrfToken: (() => string | null) = () => null;
let browserUnauthorizedHandler: (() => Promise<void>) = async () => undefined;

export function configureBrowserApiAuthentication(context: ApiClientAuthContext): void {
  browserCsrfToken = context.getCsrfToken;
  browserUnauthorizedHandler = context.onUnauthorized;
}

export class ApiClient {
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

  public async getBootstrap(signal?: AbortSignal): Promise<BootstrapResponse> {
    return this.#request(
      "GET",
      "/bootstrap",
      parseBootstrapResponse,
      undefined,
      signal,
      undefined,
      "bootstrap",
    );
  }

  public async register(
    input: RegisterRequest,
    signal?: AbortSignal,
  ): Promise<BootstrapResponse> {
    return this.#request(
      "POST",
      "/auth/register",
      parseBootstrapResponse,
      input,
      signal,
      201,
      "anonymous",
    );
  }

  public async login(
    input: LoginRequest,
    signal?: AbortSignal,
  ): Promise<BootstrapResponse> {
    return this.#request(
      "POST",
      "/auth/login",
      parseBootstrapResponse,
      input,
      signal,
      200,
      "anonymous",
    );
  }

  public async logout(signal?: AbortSignal): Promise<void> {
    const response = await this.#send(
      {
        method: "POST",
        url: `${API_BASE_PATH}/auth/logout`,
        signal,
      },
      "protected",
    );
    if (response.status !== 204) {
      throw await this.#error(response, "protected");
    }
  }

  public async listConversations(
    query: ListQuery = {},
    signal?: AbortSignal,
  ): Promise<ConversationListResponse> {
    return this.#request(
      "GET",
      `/conversations${buildListQuery(query)}`,
      parseConversationListResponse,
      undefined,
      signal,
    );
  }

  public async submitConversationTurn(
    input: ConversationSubmitRequest,
    signal?: AbortSignal,
  ): Promise<TurnSubmissionResponse> {
    return this.#request(
      "POST",
      "/conversations",
      parseTurnSubmissionResponse,
      input,
      signal,
      202,
    );
  }

  public async getConversation(
    conversationId: EntityId,
    signal?: AbortSignal,
  ): Promise<ConversationResponse> {
    return this.#request(
      "GET",
      `/conversations/${encodeEntityId(conversationId)}`,
      parseConversationResponse,
      undefined,
      signal,
    );
  }

  public async updateConversation(
    conversationId: EntityId,
    input: ConversationUpdate,
    signal?: AbortSignal,
  ): Promise<ConversationResponse> {
    return this.#request(
      "PATCH",
      `/conversations/${encodeEntityId(conversationId)}`,
      parseConversationResponse,
      input,
      signal,
    );
  }

  public async deleteConversation(
    conversationId: EntityId,
    signal?: AbortSignal,
  ): Promise<void> {
    const response = await this.#send(
      {
        method: "DELETE",
        url: `${API_BASE_PATH}/conversations/${encodeEntityId(conversationId)}`,
        signal,
      },
      "protected",
    );
    if (response.status < 200 || response.status >= 300) {
      throw await this.#error(response, "protected");
    }
  }

  public async listTurns(
    conversationId: EntityId,
    query: ListQuery = {},
    signal?: AbortSignal,
  ): Promise<TurnListResponse> {
    return this.#request(
      "GET",
      `/conversations/${encodeEntityId(conversationId)}/turns${buildListQuery(query)}`,
      parseTurnListResponse,
      undefined,
      signal,
    );
  }

  public async getTurn(
    conversationId: EntityId,
    turnId: EntityId,
    signal?: AbortSignal,
  ): Promise<TurnResponse> {
    return this.#request(
      "GET",
      `/conversations/${encodeEntityId(conversationId)}/turns/${encodeEntityId(turnId)}`,
      parseTurnResponse,
      undefined,
      signal,
    );
  }

  public async listTurnMessages(
    conversationId: EntityId,
    turnIds: readonly EntityId[],
    signal?: AbortSignal,
  ): Promise<TurnMessagesResponse> {
    return this.#request(
      "GET",
      `/conversations/${encodeEntityId(conversationId)}/messages${buildTurnIdsQuery(turnIds)}`,
      parseTurnMessagesResponse,
      undefined,
      signal,
    );
  }

  async #request<Result>(
    method: HttpMethod,
    path: string,
    parser: (value: unknown) => Result,
    body: object | undefined,
    signal: AbortSignal | undefined,
    expectedStatus?: number,
    authentication: RequestAuthentication = "protected",
  ): Promise<Result> {
    const response = await this.#send(
      {
        method,
        url: `${API_BASE_PATH}${path}`,
        body: body === undefined ? undefined : JSON.stringify(body),
        signal,
      },
      authentication,
    );
    if (
      (expectedStatus !== undefined && response.status !== expectedStatus) ||
      (expectedStatus === undefined && (response.status < 200 || response.status >= 300))
    ) {
      throw await this.#error(response, authentication);
    }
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
      throw new ApiError(
        0,
        "network_error",
        "The server could not be reached.",
        null,
        error,
      );
    }
  }

  async #error(
    response: HttpResponse,
    authentication: RequestAuthentication,
  ): Promise<ApiError> {
    const error = mapHttpError(response);
    if (response.status === 401 && authentication === "protected") {
      await this.#auth.onUnauthorized();
    }
    return error;
  }
}

function encodeEntityId(value: EntityId): string {
  return encodeURIComponent(value);
}

function buildListQuery(query: ListQuery): string {
  const params = new URLSearchParams();
  if (query.cursor !== undefined) {
    params.set("cursor", query.cursor);
  }
  if (query.limit !== undefined) {
    params.set("limit", String(query.limit));
  }
  const result = params.toString();
  return result.length === 0 ? "" : `?${result}`;
}

function buildTurnIdsQuery(turnIds: readonly EntityId[]): string {
  const params = new URLSearchParams();
  for (const turnId of new Set(turnIds)) {
    params.append("turn_id", turnId);
  }
  const result = params.toString();
  if (result.length === 0) {
    throw new ValidationError("turnIds must contain at least one turn ID");
  }
  return `?${result}`;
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
    );
  }
  return new ApiError(
    response.status,
    envelope.error.code,
    envelope.error.message,
    envelope.error.request_id,
  );
}

export const apiClient = new ApiClient(new BrowserHttpTransport(), {
  getCsrfToken: () => browserCsrfToken(),
  onUnauthorized: () => browserUnauthorizedHandler(),
});
