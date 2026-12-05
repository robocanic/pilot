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
export type StepMessageRole = "assistant" | "tool";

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
    active_turn_id: EntityId | null;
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

export type TurnUserMessageResponse = Readonly<{
  id: EntityId;
  sequence_no: string;
  role: "user";
  content: string;
  created_at: string;
}>;

export type TurnStepMessageResponse = Readonly<{
  id: EntityId;
  turn_id: EntityId;
  sequence_no: string;
  role: StepMessageRole;
  content: string | null;
  tool_calls: readonly PublicToolCall[] | null;
  tool_call_id: string | null;
  created_at: string;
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
  events_url: string;
  started_at: string;
  first_token_at: string | null;
  finished_at: string | null;
  user_message: TurnUserMessageResponse;
  final_message: TurnStepMessageResponse | null;
}>;

export type CursorPageQuery = Readonly<{
  cursor?: OpaqueCursor;
  limit?: number;
}>;

export type CursorPageResponse<Item> = Readonly<{
  items: readonly Item[];
  next_cursor: OpaqueCursor | null;
}>;

export type TurnListResponse = CursorPageResponse<TurnResponse> &
  Readonly<{
    active_turn_id: EntityId | null;
  }>;

export type TurnMessagesResponse = Readonly<{
  items: readonly TurnStepMessageResponse[];
}>;

export type ConversationListResponse = CursorPageResponse<ConversationSummary>;

export type ConversationSubmitRequest = Readonly<{
  conversation_id?: EntityId | null;
  content: string;
  client_message_id: string;
  title?: string | null;
}>;

export type ConversationUpdate = Readonly<{
  title: string;
}>;

export type TurnSubmissionResponse = Readonly<{
  conversation: ConversationResponse;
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
      "active_turn_id",
      "last_error",
      "created_at",
      "updated_at",
    ],
    path,
  );
  return {
    ...parseConversationSummaryRecord(record, path),
    active_turn_id:
      record.active_turn_id === null
        ? null
        : parseEntityId(record.active_turn_id, `${path}.active_turn_id`),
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

export function readNullableDateTime(value: unknown, path: string): string | null {
  return value === null ? null : readDateTime(value, path);
}

export function parseTurnUserMessageResponse(
  value: unknown,
  path = "user_message",
): TurnUserMessageResponse {
  const record = readRecord(value, path);
  assertOnlyKeys(record, ["id", "sequence_no", "role", "content", "created_at"], path);
  return {
    id: parseEntityId(record.id, `${path}.id`),
    sequence_no: parseSequenceNumber(record.sequence_no, `${path}.sequence_no`),
    role: readLiteral(record.role, ["user"], `${path}.role`),
    content: readString(record.content, `${path}.content`),
    created_at: readDateTime(record.created_at, `${path}.created_at`),
  };
}

export function parseTurnStepMessageResponse(
  value: unknown,
  path = "message",
): TurnStepMessageResponse {
  const record = readRecord(value, path);
  assertOnlyKeys(
    record,
    [
      "id",
      "turn_id",
      "sequence_no",
      "role",
      "content",
      "tool_calls",
      "tool_call_id",
      "created_at",
    ],
    path,
  );
  const role = readLiteral(record.role, ["assistant", "tool"], `${path}.role`);
  const content = readNullableString(record.content, `${path}.content`);
  const toolCallId = readNullableString(record.tool_call_id, `${path}.tool_call_id`);
  const turnId = parseEntityId(record.turn_id, `${path}.turn_id`);
  const toolCalls =
    record.tool_calls === null
      ? null
      : readArray(record.tool_calls, `${path}.tool_calls`).map((item, index) =>
          parsePublicToolCall(item, `${path}.tool_calls[${index}]`),
        );
  if (role === "assistant") {
    if (
      toolCallId !== null ||
      (content === null && (toolCalls === null || toolCalls.length === 0))
    ) {
      throw new ValidationError(`${path} has invalid assistant message fields`);
    }
  } else if (content === null || toolCallId === null || toolCallId.length === 0 || toolCalls !== null) {
    throw new ValidationError(`${path} has invalid tool message fields`);
  }
  return {
    id: parseEntityId(record.id, `${path}.id`),
    turn_id: turnId,
    sequence_no: parseSequenceNumber(record.sequence_no, `${path}.sequence_no`),
    role,
    content,
    tool_calls: toolCalls,
    tool_call_id: toolCallId,
    created_at: readDateTime(record.created_at, `${path}.created_at`),
  };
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
      "events_url",
      "started_at",
      "first_token_at",
      "finished_at",
      "user_message",
      "final_message",
    ],
    path,
  );
  const id = parseEntityId(record.id, `${path}.id`);
  const requestMessageId = parseEntityId(
    record.request_message_id,
    `${path}.request_message_id`,
  );
  const finalMessageId =
    record.final_message_id === null
      ? null
      : parseEntityId(record.final_message_id, `${path}.final_message_id`);
  const eventsUrl = readNonEmptyString(record.events_url, `${path}.events_url`);
  if (!eventsUrl.startsWith("/api/")) {
    throw new ValidationError(`${path}.events_url must stay under /api`);
  }
  const userMessage = parseTurnUserMessageResponse(
    record.user_message,
    `${path}.user_message`,
  );
  if (userMessage.id !== requestMessageId) {
    throw new ValidationError(`${path}.user_message.id must match request_message_id`);
  }
  const finalMessage =
    record.final_message === null
      ? null
      : parseTurnStepMessageResponse(record.final_message, `${path}.final_message`);
  if (finalMessage !== null) {
    if (
      finalMessage.role !== "assistant" ||
      finalMessage.tool_calls !== null ||
      finalMessage.turn_id !== id ||
      (finalMessageId !== null && finalMessage.id !== finalMessageId)
    ) {
      throw new ValidationError(`${path}.final_message is inconsistent with turn`);
    }
  }
  return {
    id,
    conversation_id: parseEntityId(record.conversation_id, `${path}.conversation_id`),
    turn_no: parseSequenceNumber(record.turn_no, `${path}.turn_no`),
    parent_turn_id:
      record.parent_turn_id === null
        ? null
        : parseEntityId(record.parent_turn_id, `${path}.parent_turn_id`),
    request_message_id: requestMessageId,
    attempt_no: readPositiveInteger(record.attempt_no, `${path}.attempt_no`),
    is_active: readBoolean(record.is_active, `${path}.is_active`),
    turn_status: readLiteral(
      record.turn_status,
      ["running", "completed", "failed"],
      `${path}.turn_status`,
    ),
    final_message_id: finalMessageId,
    provider: readNonEmptyString(record.provider, `${path}.provider`),
    model: readNonEmptyString(record.model, `${path}.model`),
    model_calls: readNonNegativeInteger(record.model_calls, `${path}.model_calls`),
    tool_calls: readNonNegativeInteger(record.tool_calls, `${path}.tool_calls`),
    usage: parseNullableTurnUsage(record.usage, `${path}.usage`),
    error: parseConversationError(record.error, `${path}.error`),
    events_url: eventsUrl,
    started_at: readDateTime(record.started_at, `${path}.started_at`),
    first_token_at: readNullableDateTime(record.first_token_at, `${path}.first_token_at`),
    finished_at: readNullableDateTime(record.finished_at, `${path}.finished_at`),
    user_message: userMessage,
    final_message: finalMessage,
  };
}

export function parseCursorPageFields<Item>(
  record: Readonly<Record<string, unknown>>,
  parseItem: (item: unknown, path: string) => Item,
  path: string,
): CursorPageResponse<Item> {
  return {
    items: readArray(record.items, `${path}.items`).map((item, index) =>
      parseItem(item, `${path}.items[${index}]`),
    ),
    next_cursor: readNullableString(record.next_cursor, `${path}.next_cursor`),
  };
}

export function parseTurnListResponse(value: unknown): TurnListResponse {
  const record = readRecord(value, "turn list");
  assertOnlyKeys(
    record,
    ["items", "next_cursor", "active_turn_id"],
    "turn list",
  );
  return {
    ...parseCursorPageFields(record, parseTurnResponse, "turn list"),
    active_turn_id:
      record.active_turn_id === null
        ? null
        : parseEntityId(record.active_turn_id, "turn list.active_turn_id"),
  };
}

export function parseTurnMessagesResponse(value: unknown): TurnMessagesResponse {
  const record = readRecord(value, "turn messages");
  assertOnlyKeys(record, ["items"], "turn messages");
  return {
    items: readArray(record.items, "turn messages.items").map((item, index) =>
      parseTurnStepMessageResponse(item, `turn messages.items[${index}]`),
    ),
  };
}

export function parseConversationListResponse(value: unknown): ConversationListResponse {
  const record = readRecord(value, "conversation list");
  assertOnlyKeys(record, ["items", "next_cursor"], "conversation list");
  return parseCursorPageFields(record, parseConversationSummary, "conversation list");
}

export function parseTurnSubmissionResponse(value: unknown): TurnSubmissionResponse {
  const record = readRecord(value, "turn submission");
  assertOnlyKeys(record, ["conversation", "turn"], "turn submission");
  const conversation = parseConversationResponse(
    record.conversation,
    "turn submission.conversation",
  );
  const turn = parseTurnResponse(record.turn, "turn submission.turn");
  if (turn.conversation_id !== conversation.id) {
    throw new ValidationError("turn submission has inconsistent entities");
  }
  return { conversation, turn };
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
