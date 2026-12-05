import {
  assertOnlyKeys,
  readArray,
  readBoolean,
  readDateTime,
  readLiteral,
  readNonEmptyString,
  readNonNegativeInteger,
  readNullableString,
  readPositiveInteger,
  readRecord,
  readString,
  type UnknownRecord,
  ValidationError,
} from "./validation";

export type EntityId = string;
export type OpaqueCursor = string;
export type AgentStatus = "idle" | "running" | "failed";
export type TurnStatus = "running" | "completed" | "failed";
export type RecordStatus = "normal" | "deleted";
export type UserRole = "user" | "admin";
export type MessageRole = "user" | "assistant" | "tool";

export type PublicError = Readonly<{
  code: string;
  message: string;
  request_id: string;
}>;

export type ErrorEnvelope = Readonly<{
  error: PublicError;
}>;

export type CurrentUser = Readonly<{
  id: EntityId;
  email: string;
  display_name: string;
  role: UserRole;
}>;

export type FrontendConfig = Readonly<{
  max_message_length: number;
}>;

export type BootstrapResponse = Readonly<{
  user: CurrentUser;
  csrf_token: string;
  config: FrontendConfig;
}>;

export type RegisterRequest = Readonly<{
  email: string;
  display_name: string;
  password: string;
}>;

export type LoginRequest = Readonly<{
  email: string;
  password: string;
}>;

export type ConversationError = Readonly<{
  code: string;
  message: string;
}>;

export type ConversationSummary = Readonly<{
  id: EntityId;
  title: string;
  status: RecordStatus;
  agent_status: AgentStatus;
  created_at: string;
  updated_at: string;
}>;

export type ConversationResponse = ConversationSummary &
  Readonly<{
    events_url: string;
    last_error: ConversationError | null;
  }>;

export type PublicToolCall = Readonly<{
  id: string;
  type: "function";
  function: Readonly<{
    name: string;
    arguments: string;
  }>;
}>;

export type TurnUsage = Readonly<{
  input_tokens: number;
  output_tokens: number;
  total_tokens: number;
}>;

export type TurnResponse = Readonly<{
  id: EntityId;
  conversation_id: EntityId;
  turn_no: string;
  parent_turn_id: EntityId | null;
  request_message_id: EntityId;
  attempt_no: number;
  is_active: boolean;
  turn_status: TurnStatus;
  final_message_id: EntityId | null;
  provider: string;
  model: string;
  model_calls: number;
  tool_calls: number;
  usage: TurnUsage | null;
  error: ConversationError | null;
  started_at: string;
  first_token_at: string | null;
  finished_at: string | null;
}>;

export type TurnListResponse = Readonly<{
  items: readonly TurnResponse[];
  total_usage: TurnUsage | null;
}>;

export type MessageResponse = Readonly<{
  id: EntityId;
  conversation_id: EntityId;
  sequence_no: string;
  role: MessageRole;
  content: string | null;
  tool_calls: readonly PublicToolCall[] | null;
  tool_call_id: string | null;
  request_message_id: EntityId | null;
  turn_id: EntityId | null;
  created_at: string;
}>;

export type ConversationListResponse = Readonly<{
  items: readonly ConversationSummary[];
  next_cursor: OpaqueCursor | null;
}>;

export type MessageListResponse = Readonly<{
  items: readonly MessageResponse[];
  next_cursor: OpaqueCursor | null;
}>;

export type ConversationCreate = Readonly<{
  title?: string;
}>;

export type ConversationUpdate = Readonly<{
  title: string;
}>;

export type MessageCreate = Readonly<{
  content: string;
  client_message_id: string;
}>;

export type MessageSubmissionResponse = Readonly<{
  conversation: ConversationResponse;
  user_message: MessageResponse;
  turn: TurnResponse;
}>;

const ENTITY_ID_PATTERN = /^[1-9][0-9]*$/u;
const SEQUENCE_PATTERN = /^[1-9][0-9]*$/u;

export function parseEntityId(value: unknown, path: string): EntityId {
  const result = readString(value, path);
  if (!ENTITY_ID_PATTERN.test(result)) {
    throw new ValidationError(`${path} must be a positive decimal string`);
  }
  return result;
}

function parseSequenceNumber(value: unknown, path: string): string {
  const result = readString(value, path);
  if (!SEQUENCE_PATTERN.test(result)) {
    throw new ValidationError(`${path} must be a positive decimal string`);
  }
  return result;
}

function parsePublicError(value: unknown, path: string): PublicError {
  const record = readRecord(value, path);
  assertOnlyKeys(record, ["code", "message", "request_id"], path);
  return {
    code: readNonEmptyString(record.code, `${path}.code`),
    message: readNonEmptyString(record.message, `${path}.message`),
    request_id: readNonEmptyString(record.request_id, `${path}.request_id`),
  };
}

export function parseErrorEnvelope(value: unknown): ErrorEnvelope {
  const record = readRecord(value, "error envelope");
  assertOnlyKeys(record, ["error"], "error envelope");
  return { error: parsePublicError(record.error, "error envelope.error") };
}

function parseConversationError(value: unknown, path: string): ConversationError | null {
  if (value === null) {
    return null;
  }
  const record = readRecord(value, path);
  assertOnlyKeys(record, ["code", "message"], path);
  return {
    code: readNonEmptyString(record.code, `${path}.code`),
    message: readNonEmptyString(record.message, `${path}.message`),
  };
}

function parseConversationSummaryRecord(
  record: UnknownRecord,
  path: string,
): ConversationSummary {
  return {
    id: parseEntityId(record.id, `${path}.id`),
    title: readString(record.title, `${path}.title`),
    status: readLiteral(record.status, ["normal", "deleted"], `${path}.status`),
    agent_status: readLiteral(
      record.agent_status,
      ["idle", "running", "failed"],
      `${path}.agent_status`,
    ),
    created_at: readDateTime(record.created_at, `${path}.created_at`),
    updated_at: readDateTime(record.updated_at, `${path}.updated_at`),
  };
}

export function parseConversationSummary(
  value: unknown,
  path = "conversation",
): ConversationSummary {
  const record = readRecord(value, path);
  assertOnlyKeys(
    record,
    ["id", "title", "status", "agent_status", "created_at", "updated_at"],
    path,
  );
  return parseConversationSummaryRecord(record, path);
}

export function parseConversationResponse(
  value: unknown,
  path = "conversation",
): ConversationResponse {
  const record = readRecord(value, path);
  assertOnlyKeys(
    record,
    [
      "id",
      "title",
      "status",
      "agent_status",
      "events_url",
      "last_error",
      "created_at",
      "updated_at",
    ],
    path,
  );
  const eventsUrl = readNonEmptyString(record.events_url, `${path}.events_url`);
  if (!eventsUrl.startsWith("/api/")) {
    throw new ValidationError(`${path}.events_url must stay under /api`);
  }
  return {
    ...parseConversationSummaryRecord(record, path),
    events_url: eventsUrl,
    last_error: parseConversationError(record.last_error, `${path}.last_error`),
  };
}

export function parsePublicToolCall(value: unknown, path: string): PublicToolCall {
  const record = readRecord(value, path);
  assertOnlyKeys(record, ["id", "type", "function"], path);
  const functionRecord = readRecord(record.function, `${path}.function`);
  assertOnlyKeys(functionRecord, ["name", "arguments"], `${path}.function`);
  return {
    id: readNonEmptyString(record.id, `${path}.id`),
    type: readLiteral(record.type, ["function"], `${path}.type`),
    function: {
      name: readNonEmptyString(functionRecord.name, `${path}.function.name`),
      arguments: readString(functionRecord.arguments, `${path}.function.arguments`),
    },
  };
}

export function parseTurnUsage(value: unknown, path = "usage"): TurnUsage {
  const record = readRecord(value, path);
  assertOnlyKeys(record, ["input_tokens", "output_tokens", "total_tokens"], path);
  return {
    input_tokens: readNonNegativeInteger(record.input_tokens, `${path}.input_tokens`),
    output_tokens: readNonNegativeInteger(record.output_tokens, `${path}.output_tokens`),
    total_tokens: readNonNegativeInteger(record.total_tokens, `${path}.total_tokens`),
  };
}

export function parseNullableTurnUsage(value: unknown, path = "usage"): TurnUsage | null {
  return value === null ? null : parseTurnUsage(value, path);
}

function readNullableDateTime(value: unknown, path: string): string | null {
  return value === null ? null : readDateTime(value, path);
}

export function parseTurnResponse(value: unknown, path = "turn"): TurnResponse {
  const record = readRecord(value, path);
  assertOnlyKeys(
    record,
    [
      "id",
      "conversation_id",
      "turn_no",
      "parent_turn_id",
      "request_message_id",
      "attempt_no",
      "is_active",
      "turn_status",
      "final_message_id",
      "provider",
      "model",
      "model_calls",
      "tool_calls",
      "usage",
      "error",
      "started_at",
      "first_token_at",
      "finished_at",
    ],
    path,
  );
  return {
    id: parseEntityId(record.id, `${path}.id`),
    conversation_id: parseEntityId(record.conversation_id, `${path}.conversation_id`),
    turn_no: parseSequenceNumber(record.turn_no, `${path}.turn_no`),
    parent_turn_id:
      record.parent_turn_id === null
        ? null
        : parseEntityId(record.parent_turn_id, `${path}.parent_turn_id`),
    request_message_id: parseEntityId(
      record.request_message_id,
      `${path}.request_message_id`,
    ),
    attempt_no: readPositiveInteger(record.attempt_no, `${path}.attempt_no`),
    is_active: readBoolean(record.is_active, `${path}.is_active`),
    turn_status: readLiteral(
      record.turn_status,
      ["running", "completed", "failed"],
      `${path}.turn_status`,
    ),
    final_message_id:
      record.final_message_id === null
        ? null
        : parseEntityId(record.final_message_id, `${path}.final_message_id`),
    provider: readNonEmptyString(record.provider, `${path}.provider`),
    model: readNonEmptyString(record.model, `${path}.model`),
    model_calls: readNonNegativeInteger(record.model_calls, `${path}.model_calls`),
    tool_calls: readNonNegativeInteger(record.tool_calls, `${path}.tool_calls`),
    usage: parseNullableTurnUsage(record.usage, `${path}.usage`),
    error: parseConversationError(record.error, `${path}.error`),
    started_at: readDateTime(record.started_at, `${path}.started_at`),
    first_token_at: readNullableDateTime(record.first_token_at, `${path}.first_token_at`),
    finished_at: readNullableDateTime(record.finished_at, `${path}.finished_at`),
  };
}

export function parseTurnListResponse(value: unknown): TurnListResponse {
  const record = readRecord(value, "turn list");
  assertOnlyKeys(record, ["items", "total_usage"], "turn list");
  return {
    items: readArray(record.items, "turn list.items").map((item, index) =>
      parseTurnResponse(item, `turn list.items[${index}]`),
    ),
    total_usage: parseNullableTurnUsage(record.total_usage, "turn list.total_usage"),
  };
}

export function parseMessageResponse(
  value: unknown,
  path = "message",
): MessageResponse {
  const record = readRecord(value, path);
  assertOnlyKeys(
    record,
    [
      "id",
      "conversation_id",
      "sequence_no",
      "role",
      "content",
      "tool_calls",
      "tool_call_id",
      "request_message_id",
      "turn_id",
      "created_at",
    ],
    path,
  );
  const role = readLiteral(record.role, ["user", "assistant", "tool"], `${path}.role`);
  const content = readNullableString(record.content, `${path}.content`);
  const toolCallId = readNullableString(record.tool_call_id, `${path}.tool_call_id`);
  const requestMessageId =
    record.request_message_id === null
      ? null
      : parseEntityId(record.request_message_id, `${path}.request_message_id`);
  const turnId =
    record.turn_id === null ? null : parseEntityId(record.turn_id, `${path}.turn_id`);
  const toolCalls =
    record.tool_calls === null
      ? null
      : readArray(record.tool_calls, `${path}.tool_calls`).map((item, index) =>
          parsePublicToolCall(item, `${path}.tool_calls[${index}]`),
        );
  validateMessageRole(
    role,
    content,
    toolCalls,
    toolCallId,
    requestMessageId,
    turnId,
    path,
  );
  return {
    id: parseEntityId(record.id, `${path}.id`),
    conversation_id: parseEntityId(record.conversation_id, `${path}.conversation_id`),
    sequence_no: parseSequenceNumber(record.sequence_no, `${path}.sequence_no`),
    role,
    content,
    tool_calls: toolCalls,
    tool_call_id: toolCallId,
    request_message_id: requestMessageId,
    turn_id: turnId,
    created_at: readDateTime(record.created_at, `${path}.created_at`),
  };
}

export function validateMessageRole(
  role: MessageRole,
  content: string | null,
  toolCalls: readonly PublicToolCall[] | null,
  toolCallId: string | null,
  requestMessageId: EntityId | null,
  turnId: EntityId | null,
  path: string,
): void {
  if (role === "user") {
    if (
      content === null ||
      toolCalls !== null ||
      toolCallId !== null ||
      requestMessageId !== null ||
      turnId !== null
    ) {
      throw new ValidationError(`${path} has invalid user message fields`);
    }
    return;
  }
  if (requestMessageId === null) {
    throw new ValidationError(`${path} requires request_message_id`);
  }
  if (turnId === null) {
    throw new ValidationError(`${path} requires turn_id`);
  }
  if (role === "assistant") {
    if (toolCallId !== null || (content === null && (toolCalls === null || toolCalls.length === 0))) {
      throw new ValidationError(`${path} has invalid assistant message fields`);
    }
    return;
  }
  if (content === null || toolCallId === null || toolCalls !== null) {
    throw new ValidationError(`${path} has invalid tool message fields`);
  }
}

export function parseConversationListResponse(value: unknown): ConversationListResponse {
  const record = readRecord(value, "conversation list");
  assertOnlyKeys(record, ["items", "next_cursor"], "conversation list");
  return {
    items: readArray(record.items, "conversation list.items").map((item, index) =>
      parseConversationSummary(item, `conversation list.items[${index}]`),
    ),
    next_cursor: readNullableString(record.next_cursor, "conversation list.next_cursor"),
  };
}

export function parseMessageListResponse(value: unknown): MessageListResponse {
  const record = readRecord(value, "message list");
  assertOnlyKeys(record, ["items", "next_cursor"], "message list");
  return {
    items: readArray(record.items, "message list.items").map((item, index) =>
      parseMessageResponse(item, `message list.items[${index}]`),
    ),
    next_cursor: readNullableString(record.next_cursor, "message list.next_cursor"),
  };
}

export function parseMessageSubmissionResponse(value: unknown): MessageSubmissionResponse {
  const record = readRecord(value, "message submission");
  assertOnlyKeys(record, ["conversation", "user_message", "turn"], "message submission");
  const conversation = parseConversationResponse(
    record.conversation,
    "message submission.conversation",
  );
  const userMessage = parseMessageResponse(
    record.user_message,
    "message submission.user_message",
  );
  const turn = parseTurnResponse(record.turn, "message submission.turn");
  if (
    conversation.agent_status !== "running" ||
    conversation.id !== userMessage.conversation_id ||
    userMessage.role !== "user" ||
    turn.conversation_id !== conversation.id ||
    turn.request_message_id !== userMessage.id
  ) {
    throw new ValidationError("message submission has inconsistent entities");
  }
  return { conversation, user_message: userMessage, turn };
}

export function parseBootstrapResponse(value: unknown): BootstrapResponse {
  const record = readRecord(value, "bootstrap");
  assertOnlyKeys(record, ["user", "csrf_token", "config"], "bootstrap");
  const user = readRecord(record.user, "bootstrap.user");
  assertOnlyKeys(user, ["id", "email", "display_name", "role"], "bootstrap.user");
  const config = readRecord(record.config, "bootstrap.config");
  assertOnlyKeys(config, ["max_message_length"], "bootstrap.config");
  const csrfToken = readString(record.csrf_token, "bootstrap.csrf_token");
  if (!/^[A-Za-z0-9_-]{43}$/u.test(csrfToken)) {
    throw new ValidationError("bootstrap.csrf_token must be canonical base64url");
  }
  return {
    user: {
      id: parseEntityId(user.id, "bootstrap.user.id"),
      email: readNonEmptyString(user.email, "bootstrap.user.email"),
      display_name: readNonEmptyString(user.display_name, "bootstrap.user.display_name"),
      role: readLiteral(user.role, ["user", "admin"], "bootstrap.user.role"),
    },
    csrf_token: csrfToken,
    config: {
      max_message_length: readPositiveInteger(
        config.max_message_length,
        "bootstrap.config.max_message_length",
      ),
    },
  };
}
