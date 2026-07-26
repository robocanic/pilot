import {
  type BootstrapResponse,
  type ConversationCreate,
  type ConversationListResponse,
  type ConversationResponse,
  type ConversationUpdate,
  type EntityId,
  type ErrorEnvelope,
  type MessageCreate,
  type MessageListResponse,
  type MessageSubmissionResponse,
  parseBootstrapResponse,
  parseConversationListResponse,
  parseConversationResponse,
  parseErrorEnvelope,
  parseMessageListResponse,
  parseMessageSubmissionResponse,
  ValidationError,
} from "@/types";

export type HttpMethod = "GET" | "POST" | "PATCH" | "DELETE";

export type HttpRequest = Readonly<{
  method: HttpMethod;
  url: string;
  body?: string;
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
      headers: request.body === undefined ? undefined : { "Content-Type": "application/json" },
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

type ListQuery = Readonly<{
  cursor?: string;
  limit?: number;
}>;

const API_BASE_PATH = "/api/v1";

export class ApiClient {
  readonly #transport: BaseHttpTransport;

  public constructor(transport: BaseHttpTransport) {
    this.#transport = transport;
  }

  public async getBootstrap(signal?: AbortSignal): Promise<BootstrapResponse> {
    return this.#request("GET", "/bootstrap", parseBootstrapResponse, undefined, signal);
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

  public async createConversation(
    input: ConversationCreate = {},
    signal?: AbortSignal,
  ): Promise<ConversationResponse> {
    return this.#request(
      "POST",
      "/conversations",
      parseConversationResponse,
      input,
      signal,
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
    const response = await this.#transport.request({
      method: "DELETE",
      url: `${API_BASE_PATH}/conversations/${encodeEntityId(conversationId)}`,
      signal,
    });
    if (response.status < 200 || response.status >= 300) {
      throw mapHttpError(response);
    }
  }

  public async listMessages(
    conversationId: EntityId,
    query: ListQuery = {},
    signal?: AbortSignal,
  ): Promise<MessageListResponse> {
    return this.#request(
      "GET",
      `/conversations/${encodeEntityId(conversationId)}/messages${buildListQuery(query)}`,
      parseMessageListResponse,
      undefined,
      signal,
    );
  }

  public async submitMessage(
    conversationId: EntityId,
    input: MessageCreate,
    signal?: AbortSignal,
  ): Promise<MessageSubmissionResponse> {
    const result = await this.#request(
      "POST",
      `/conversations/${encodeEntityId(conversationId)}/messages`,
      parseMessageSubmissionResponse,
      input,
      signal,
      202,
    );
    return result;
  }

  async #request<Result>(
    method: HttpMethod,
    path: string,
    parser: (value: unknown) => Result,
    body: object | undefined,
    signal: AbortSignal | undefined,
    expectedStatus?: number,
  ): Promise<Result> {
    const response = await this.#transport.request({
      method,
      url: `${API_BASE_PATH}${path}`,
      body: body === undefined ? undefined : JSON.stringify(body),
      signal,
    });
    if (
      (expectedStatus !== undefined && response.status !== expectedStatus) ||
      (expectedStatus === undefined && (response.status < 200 || response.status >= 300))
    ) {
      throw mapHttpError(response);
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

export const apiClient = new ApiClient(new BrowserHttpTransport());
