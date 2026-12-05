import {
  type EntityId,
  type MessageRole,
  parseEntityId,
  parseNullableTurnUsage,
  parsePublicToolCall,
  type PublicToolCall,
  type TurnUsage,
  validateMessageRole,
} from "./api";
import {
  assertOnlyKeys,
  readArray,
  readDateTime,
  readLiteral,
  readNonEmptyString,
  readNonNegativeInteger,
  readNullableString,
  readRecord,
  readString,
  type UnknownRecord,
  ValidationError,
} from "./validation";

declare const redisStreamIdBrand: unique symbol;
declare const completionIdBrand: unique symbol;

export type RedisStreamId = string & { readonly [redisStreamIdBrand]: true };
export type CompletionId = string & { readonly [completionIdBrand]: true };
export type FinishReason = "stop" | "length" | "tool_calls" | "content_filter";
export type StreamResetReason =
  | "cursor_expired"
  | "stream_missing"
  | "terminal_stream_missing"
  | "corrupt_event";

export const INITIAL_REDIS_STREAM_ID = "0-0" as RedisStreamId;

export const AGENT_EVENT_TYPES = [
  "agent.loop.started",
  "agent.message.persisted",
  "agent.tool.started",
  "agent.tool.completed",
  "agent.tool.failed",
  "agent.loop.completed",
  "agent.loop.failed",
  "agent.stream.reset",
] as const;

export type AgentEventType = (typeof AGENT_EVENT_TYPES)[number];

export type ChunkToolCall = Readonly<{
  index: number;
  id: string | null;
  type: "function" | null;
  function: Readonly<{
    name: string | null;
    arguments: string | null;
  }> | null;
}>;

export type OpenAIChatCompletionChunk = Readonly<{
  id: CompletionId;
  object: "chat.completion.chunk";
  created: number;
  model: string;
  choices: readonly [
    Readonly<{
      index: 0;
      delta: Readonly<{
        role: "assistant" | null;
        content: string | null;
        tool_calls: readonly ChunkToolCall[] | null;
      }>;
      finish_reason: FinishReason | null;
    }>,
  ];
}>;

export type PublicStreamMessage = Readonly<{
  id: EntityId;
  conversation_id: EntityId;
  sequence_no: string;
  request_message_id: EntityId;
  turn_id: EntityId;
  role: Exclude<MessageRole, "user">;
  content: string | null;
  tool_calls: readonly PublicToolCall[] | null;
  tool_call_id: string | null;
}>;

type AgentEnvelopeBase<Type extends AgentEventType, Data> = Readonly<{
  schema_version: 1;
  conversation_id: EntityId;
  request_message_id: EntityId;
  turn_id: EntityId;
  type: Type;
  created_at: string;
  data: Data;
}>;

export type AgentLoopStarted = AgentEnvelopeBase<
  "agent.loop.started",
  Readonly<{ provider: string; model: string }>
>;

export type MessagePersistedData =
  | Readonly<{
      message_kind: "assistant";
      completion_id: CompletionId;
      tool_call_id: null;
      usage: TurnUsage | null;
      message: PublicStreamMessage & Readonly<{ role: "assistant" }>;
    }>
  | Readonly<{
      message_kind: "tool";
      completion_id: null;
      tool_call_id: string;
      usage: null;
      message: PublicStreamMessage & Readonly<{ role: "tool" }>;
    }>;

export type AgentMessagePersisted = AgentEnvelopeBase<
  "agent.message.persisted",
  MessagePersistedData
>;

export type AgentToolStarted = AgentEnvelopeBase<
  "agent.tool.started",
  Readonly<{ tool_call_id: string; name: string }>
>;

export type AgentToolCompleted = AgentEnvelopeBase<
  "agent.tool.completed",
  Readonly<{ tool_call_id: string; message_id: EntityId }>
>;

export type AgentToolFailed = AgentEnvelopeBase<
  "agent.tool.failed",
  Readonly<{
    tool_call_id: string;
    message_id: EntityId;
    code: string;
    message: string;
  }>
>;

export type LoopCompletedData = Readonly<{
  final_message_id: EntityId;
  usage: TurnUsage | null;
}>;

export type AgentLoopCompleted = AgentEnvelopeBase<
  "agent.loop.completed",
  LoopCompletedData
>;

export type LoopFailedData = Readonly<{
  code: string;
  message: string;
  usage: TurnUsage | null;
}>;

export type AgentLoopFailed = AgentEnvelopeBase<
  "agent.loop.failed",
  LoopFailedData
>;

export type AgentStreamReset = AgentEnvelopeBase<
  "agent.stream.reset",
  Readonly<{ reason: StreamResetReason }>
>;

export type AgentEventEnvelope =
  | AgentLoopStarted
  | AgentMessagePersisted
  | AgentToolStarted
  | AgentToolCompleted
  | AgentToolFailed
  | AgentLoopCompleted
  | AgentLoopFailed
  | AgentStreamReset;

export type IncomingSseEvent = Readonly<{
  eventId: RedisStreamId;
  eventType: "message" | AgentEventType;
  data: string;
}>;

export type ParsedStreamEvent =
  | Readonly<{
      kind: "chunk";
      eventId: RedisStreamId;
      data: OpenAIChatCompletionChunk;
    }>
  | Readonly<{ kind: "done"; eventId: RedisStreamId }>
  | Readonly<{
      kind: "agent";
      eventId: RedisStreamId;
      data: AgentEventEnvelope;
    }>;

const REDIS_STREAM_ID_PATTERN = /^(?:0|[1-9][0-9]*)-(?:0|[1-9][0-9]*)$/u;
const SEQUENCE_PATTERN = /^[1-9][0-9]*$/u;

export function parseRedisStreamId(value: unknown, path: string): RedisStreamId {
  const result = readString(value, path);
  if (!REDIS_STREAM_ID_PATTERN.test(result)) {
    throw new ValidationError(`${path} must be a Redis Stream ID`);
  }
  return result as RedisStreamId;
}

export function parseCompletionId(value: unknown, path: string): CompletionId {
  return readNonEmptyString(value, path) as CompletionId;
}

function readOptionalNullableString(
  record: UnknownRecord,
  key: string,
  path: string,
): string | null {
  const value = record[key];
  return value === undefined || value === null ? null : readString(value, `${path}.${key}`);
}

function parseChunkToolCall(value: unknown, path: string): ChunkToolCall {
  const record = readRecord(value, path);
  assertOnlyKeys(record, ["index", "id", "type", "function"], path);
  const functionValue = record.function;
  let parsedFunction: ChunkToolCall["function"] = null;
  if (functionValue !== undefined && functionValue !== null) {
    const functionRecord = readRecord(functionValue, `${path}.function`);
    assertOnlyKeys(functionRecord, ["name", "arguments"], `${path}.function`);
    parsedFunction = {
      name: readOptionalNullableString(functionRecord, "name", `${path}.function`),
      arguments: readOptionalNullableString(functionRecord, "arguments", `${path}.function`),
    };
  }
  return {
    index: readNonNegativeInteger(record.index, `${path}.index`),
    id: readOptionalNullableString(record, "id", path),
    type:
      record.type === undefined || record.type === null
        ? null
        : readLiteral(record.type, ["function"], `${path}.type`),
    function: parsedFunction,
  };
}

export function parseOpenAIChatCompletionChunk(
  value: unknown,
): OpenAIChatCompletionChunk {
  const record = readRecord(value, "chat completion chunk");
  assertOnlyKeys(record, ["id", "object", "created", "model", "choices"], "chat completion chunk");
  const choices = readArray(record.choices, "chat completion chunk.choices");
  if (choices.length !== 1) {
    throw new ValidationError("chat completion chunk.choices must contain one choice");
  }
  const choice = readRecord(choices[0], "chat completion chunk.choices[0]");
  assertOnlyKeys(choice, ["index", "delta", "finish_reason"], "chat completion chunk.choices[0]");
  if (readNonNegativeInteger(choice.index, "chat completion chunk.choices[0].index") !== 0) {
    throw new ValidationError("chat completion chunk choice index must be zero");
  }
  const delta = readRecord(choice.delta, "chat completion chunk.choices[0].delta");
  assertOnlyKeys(delta, ["role", "content", "tool_calls"], "chat completion chunk.choices[0].delta");
  const toolCalls =
    delta.tool_calls === undefined || delta.tool_calls === null
      ? null
      : readArray(delta.tool_calls, "chat completion chunk.choices[0].delta.tool_calls").map(
          (item, index) =>
            parseChunkToolCall(
              item,
              `chat completion chunk.choices[0].delta.tool_calls[${index}]`,
            ),
        );
  return {
    id: parseCompletionId(record.id, "chat completion chunk.id"),
    object: readLiteral(
      record.object,
      ["chat.completion.chunk"],
      "chat completion chunk.object",
    ),
    created: readNonNegativeInteger(record.created, "chat completion chunk.created"),
    model: readNonEmptyString(record.model, "chat completion chunk.model"),
    choices: [
      {
        index: 0,
        delta: {
          role:
            delta.role === undefined || delta.role === null
              ? null
              : readLiteral(delta.role, ["assistant"], "chat completion chunk.choices[0].delta.role"),
          content: readOptionalNullableString(
            delta,
            "content",
            "chat completion chunk.choices[0].delta",
          ),
          tool_calls: toolCalls,
        },
        finish_reason:
          choice.finish_reason === null
            ? null
            : readLiteral(
                choice.finish_reason,
                ["stop", "length", "tool_calls", "content_filter"],
                "chat completion chunk.choices[0].finish_reason",
              ),
      },
    ],
  };
}

function parseStreamMessage(value: unknown, path: string): PublicStreamMessage {
  const record = readRecord(value, path);
  assertOnlyKeys(
    record,
    [
      "id",
      "conversation_id",
      "sequence_no",
      "request_message_id",
      "turn_id",
      "role",
      "content",
      "tool_calls",
      "tool_call_id",
    ],
    path,
  );
  const role = readLiteral(record.role, ["assistant", "tool"], `${path}.role`);
  const content = readNullableString(record.content, `${path}.content`);
  const toolCallId = readNullableString(record.tool_call_id, `${path}.tool_call_id`);
  const requestMessageId = parseEntityId(
    record.request_message_id,
    `${path}.request_message_id`,
  );
  const turnId = parseEntityId(record.turn_id, `${path}.turn_id`);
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
  const sequenceNo = readString(record.sequence_no, `${path}.sequence_no`);
  if (!SEQUENCE_PATTERN.test(sequenceNo)) {
    throw new ValidationError(`${path}.sequence_no must be a positive decimal string`);
  }
  return {
    id: parseEntityId(record.id, `${path}.id`),
    conversation_id: parseEntityId(record.conversation_id, `${path}.conversation_id`),
    sequence_no: sequenceNo,
    request_message_id: requestMessageId,
    turn_id: turnId,
    role,
    content,
    tool_calls: toolCalls,
    tool_call_id: toolCallId,
  };
}

type CommonEnvelope = Readonly<{
  schema_version: 1;
  conversation_id: EntityId;
  request_message_id: EntityId;
  turn_id: EntityId;
  created_at: string;
}>;

function parseCommonEnvelope(record: UnknownRecord): CommonEnvelope {
  if (record.schema_version !== 1) {
    throw new ValidationError("agent event.schema_version must be 1");
  }
  return {
    schema_version: 1,
    conversation_id: parseEntityId(record.conversation_id, "agent event.conversation_id"),
    request_message_id: parseEntityId(
      record.request_message_id,
      "agent event.request_message_id",
    ),
    turn_id: parseEntityId(record.turn_id, "agent event.turn_id"),
    created_at: readDateTime(record.created_at, "agent event.created_at"),
  };
}

export function parseAgentEventEnvelope(value: unknown): AgentEventEnvelope {
  const record = readRecord(value, "agent event");
  assertOnlyKeys(
    record,
    [
      "schema_version",
      "conversation_id",
      "request_message_id",
      "turn_id",
      "type",
      "created_at",
      "data",
    ],
    "agent event",
  );
  const type = readLiteral(record.type, AGENT_EVENT_TYPES, "agent event.type");
  const common = parseCommonEnvelope(record);
  const data = readRecord(record.data, "agent event.data");

  switch (type) {
    case "agent.loop.started":
      assertOnlyKeys(data, ["provider", "model"], "agent event.data");
      return {
        ...common,
        type,
        data: {
          provider: readNonEmptyString(data.provider, "agent event.data.provider"),
          model: readNonEmptyString(data.model, "agent event.data.model"),
        },
      };
    case "agent.message.persisted":
      return parseMessagePersisted(common, data);
    case "agent.tool.started":
      assertOnlyKeys(data, ["tool_call_id", "name"], "agent event.data");
      return {
        ...common,
        type,
        data: {
          tool_call_id: readNonEmptyString(
            data.tool_call_id,
            "agent event.data.tool_call_id",
          ),
          name: readNonEmptyString(data.name, "agent event.data.name"),
        },
      };
    case "agent.tool.completed":
      assertOnlyKeys(data, ["tool_call_id", "message_id"], "agent event.data");
      return {
        ...common,
        type,
        data: {
          tool_call_id: readNonEmptyString(
            data.tool_call_id,
            "agent event.data.tool_call_id",
          ),
          message_id: parseEntityId(data.message_id, "agent event.data.message_id"),
        },
      };
    case "agent.tool.failed":
      assertOnlyKeys(
        data,
        ["tool_call_id", "message_id", "code", "message"],
        "agent event.data",
      );
      return {
        ...common,
        type,
        data: {
          tool_call_id: readNonEmptyString(
            data.tool_call_id,
            "agent event.data.tool_call_id",
          ),
          message_id: parseEntityId(data.message_id, "agent event.data.message_id"),
          code: readNonEmptyString(data.code, "agent event.data.code"),
          message: readNonEmptyString(data.message, "agent event.data.message"),
        },
      };
    case "agent.loop.completed":
      assertOnlyKeys(data, ["final_message_id", "usage"], "agent event.data");
      return {
        ...common,
        type,
        data: {
          final_message_id: parseEntityId(
            data.final_message_id,
            "agent event.data.final_message_id",
          ),
          usage: parseNullableTurnUsage(data.usage, "agent event.data.usage"),
        },
      };
    case "agent.loop.failed":
      assertOnlyKeys(data, ["code", "message", "usage"], "agent event.data");
      return {
        ...common,
        type,
        data: {
          code: readNonEmptyString(data.code, "agent event.data.code"),
          message: readNonEmptyString(data.message, "agent event.data.message"),
          usage: parseNullableTurnUsage(data.usage, "agent event.data.usage"),
        },
      };
    case "agent.stream.reset":
      assertOnlyKeys(data, ["reason"], "agent event.data");
      return {
        ...common,
        type,
        data: {
          reason: readLiteral(
            data.reason,
            ["cursor_expired", "stream_missing", "terminal_stream_missing", "corrupt_event"],
            "agent event.data.reason",
          ),
        },
      };
  }
}

function parseMessagePersisted(
  common: CommonEnvelope,
  data: UnknownRecord,
): AgentMessagePersisted {
  assertOnlyKeys(
    data,
    ["message_kind", "completion_id", "tool_call_id", "usage", "message"],
    "agent event.data",
  );
  const kind = readLiteral(
    data.message_kind,
    ["assistant", "tool"],
    "agent event.data.message_kind",
  );
  const message = parseStreamMessage(data.message, "agent event.data.message");
  if (kind === "assistant") {
    if (message.role !== "assistant" || data.tool_call_id !== null) {
      throw new ValidationError("assistant persisted event discriminator is inconsistent");
    }
    return {
      ...common,
      type: "agent.message.persisted",
      data: {
        message_kind: kind,
        completion_id: parseCompletionId(
          data.completion_id,
          "agent event.data.completion_id",
        ),
        tool_call_id: null,
        usage: parseNullableTurnUsage(data.usage, "agent event.data.usage"),
        message: { ...message, role: "assistant" },
      },
    };
  }
  if (message.role !== "tool" || data.completion_id !== null) {
    throw new ValidationError("tool persisted event discriminator is inconsistent");
  }
  if (data.usage !== null) {
    throw new ValidationError("tool persisted event usage must be null");
  }
  const toolCallId = readNonEmptyString(
    data.tool_call_id,
    "agent event.data.tool_call_id",
  );
  if (message.tool_call_id !== toolCallId) {
    throw new ValidationError("tool persisted event IDs are inconsistent");
  }
  return {
    ...common,
    type: "agent.message.persisted",
    data: {
      message_kind: kind,
      completion_id: null,
      tool_call_id: toolCallId,
      usage: null,
      message: { ...message, role: "tool" },
    },
  };
}

export function parseIncomingSseEvent(event: IncomingSseEvent): ParsedStreamEvent {
  if (event.eventType === "message" && event.data === "[DONE]") {
    return { kind: "done", eventId: event.eventId };
  }
  let value: unknown;
  try {
    value = JSON.parse(event.data);
  } catch (error: unknown) {
    throw new ValidationError("SSE data is not valid JSON", error);
  }
  if (event.eventType === "message") {
    return {
      kind: "chunk",
      eventId: event.eventId,
      data: parseOpenAIChatCompletionChunk(value),
    };
  }
  const envelope = parseAgentEventEnvelope(value);
  if (envelope.type !== event.eventType) {
    throw new ValidationError("SSE event name does not match agent envelope type");
  }
  return { kind: "agent", eventId: event.eventId, data: envelope };
}
