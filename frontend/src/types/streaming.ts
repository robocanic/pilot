import {
  type EntityId,
  type MessageRole,
  parseEntityId,
  parsePublicToolCall,
  type PublicToolCall,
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

export const HARNESS_EVENT_TYPES = [
  "harness.loop.started",
  "harness.message.persisted",
  "harness.tool.started",
  "harness.tool.completed",
  "harness.tool.failed",
  "harness.loop.completed",
  "harness.loop.failed",
  "harness.stream.reset",
] as const;

export type HarnessEventType = (typeof HARNESS_EVENT_TYPES)[number];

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
  role: Exclude<MessageRole, "user">;
  content: string | null;
  tool_calls: readonly PublicToolCall[] | null;
  tool_call_id: string | null;
}>;

type HarnessEnvelopeBase<Type extends HarnessEventType, Data> = Readonly<{
  schema_version: 1;
  conversation_id: EntityId;
  request_message_id: EntityId;
  type: Type;
  created_at: string;
  data: Data;
}>;

export type HarnessLoopStarted = HarnessEnvelopeBase<
  "harness.loop.started",
  Readonly<{ provider: string; model: string }>
>;

export type HarnessMessagePersisted = HarnessEnvelopeBase<
  "harness.message.persisted",
  | Readonly<{
      message_kind: "assistant";
      completion_id: CompletionId;
      tool_call_id: null;
      message: PublicStreamMessage & Readonly<{ role: "assistant" }>;
    }>
  | Readonly<{
      message_kind: "tool";
      completion_id: null;
      tool_call_id: string;
      message: PublicStreamMessage & Readonly<{ role: "tool" }>;
    }>
>;

export type HarnessToolStarted = HarnessEnvelopeBase<
  "harness.tool.started",
  Readonly<{ tool_call_id: string; name: string }>
>;

export type HarnessToolCompleted = HarnessEnvelopeBase<
  "harness.tool.completed",
  Readonly<{ tool_call_id: string; message_id: EntityId }>
>;

export type HarnessToolFailed = HarnessEnvelopeBase<
  "harness.tool.failed",
  Readonly<{
    tool_call_id: string;
    message_id: EntityId;
    code: string;
    message: string;
  }>
>;

export type HarnessLoopCompleted = HarnessEnvelopeBase<
  "harness.loop.completed",
  Readonly<{ final_message_id: EntityId }>
>;

export type HarnessLoopFailed = HarnessEnvelopeBase<
  "harness.loop.failed",
  Readonly<{ code: string; message: string }>
>;

export type HarnessStreamReset = HarnessEnvelopeBase<
  "harness.stream.reset",
  Readonly<{ reason: StreamResetReason }>
>;

export type HarnessEventEnvelope =
  | HarnessLoopStarted
  | HarnessMessagePersisted
  | HarnessToolStarted
  | HarnessToolCompleted
  | HarnessToolFailed
  | HarnessLoopCompleted
  | HarnessLoopFailed
  | HarnessStreamReset;

export type IncomingSseEvent = Readonly<{
  eventId: RedisStreamId;
  eventType: "message" | HarnessEventType;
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
      kind: "harness";
      eventId: RedisStreamId;
      data: HarnessEventEnvelope;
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
  const toolCalls =
    record.tool_calls === null
      ? null
      : readArray(record.tool_calls, `${path}.tool_calls`).map((item, index) =>
          parsePublicToolCall(item, `${path}.tool_calls[${index}]`),
        );
  validateMessageRole(role, content, toolCalls, toolCallId, requestMessageId, path);
  const sequenceNo = readString(record.sequence_no, `${path}.sequence_no`);
  if (!SEQUENCE_PATTERN.test(sequenceNo)) {
    throw new ValidationError(`${path}.sequence_no must be a positive decimal string`);
  }
  return {
    id: parseEntityId(record.id, `${path}.id`),
    conversation_id: parseEntityId(record.conversation_id, `${path}.conversation_id`),
    sequence_no: sequenceNo,
    request_message_id: requestMessageId,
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
  created_at: string;
}>;

function parseCommonEnvelope(record: UnknownRecord): CommonEnvelope {
  if (record.schema_version !== 1) {
    throw new ValidationError("harness event.schema_version must be 1");
  }
  return {
    schema_version: 1,
    conversation_id: parseEntityId(record.conversation_id, "harness event.conversation_id"),
    request_message_id: parseEntityId(
      record.request_message_id,
      "harness event.request_message_id",
    ),
    created_at: readDateTime(record.created_at, "harness event.created_at"),
  };
}

export function parseHarnessEventEnvelope(value: unknown): HarnessEventEnvelope {
  const record = readRecord(value, "harness event");
  assertOnlyKeys(
    record,
    ["schema_version", "conversation_id", "request_message_id", "type", "created_at", "data"],
    "harness event",
  );
  const type = readLiteral(record.type, HARNESS_EVENT_TYPES, "harness event.type");
  const common = parseCommonEnvelope(record);
  const data = readRecord(record.data, "harness event.data");

  switch (type) {
    case "harness.loop.started":
      assertOnlyKeys(data, ["provider", "model"], "harness event.data");
      return {
        ...common,
        type,
        data: {
          provider: readNonEmptyString(data.provider, "harness event.data.provider"),
          model: readNonEmptyString(data.model, "harness event.data.model"),
        },
      };
    case "harness.message.persisted":
      return parseMessagePersisted(common, data);
    case "harness.tool.started":
      assertOnlyKeys(data, ["tool_call_id", "name"], "harness event.data");
      return {
        ...common,
        type,
        data: {
          tool_call_id: readNonEmptyString(
            data.tool_call_id,
            "harness event.data.tool_call_id",
          ),
          name: readNonEmptyString(data.name, "harness event.data.name"),
        },
      };
    case "harness.tool.completed":
      assertOnlyKeys(data, ["tool_call_id", "message_id"], "harness event.data");
      return {
        ...common,
        type,
        data: {
          tool_call_id: readNonEmptyString(
            data.tool_call_id,
            "harness event.data.tool_call_id",
          ),
          message_id: parseEntityId(data.message_id, "harness event.data.message_id"),
        },
      };
    case "harness.tool.failed":
      assertOnlyKeys(
        data,
        ["tool_call_id", "message_id", "code", "message"],
        "harness event.data",
      );
      return {
        ...common,
        type,
        data: {
          tool_call_id: readNonEmptyString(
            data.tool_call_id,
            "harness event.data.tool_call_id",
          ),
          message_id: parseEntityId(data.message_id, "harness event.data.message_id"),
          code: readNonEmptyString(data.code, "harness event.data.code"),
          message: readNonEmptyString(data.message, "harness event.data.message"),
        },
      };
    case "harness.loop.completed":
      assertOnlyKeys(data, ["final_message_id"], "harness event.data");
      return {
        ...common,
        type,
        data: {
          final_message_id: parseEntityId(
            data.final_message_id,
            "harness event.data.final_message_id",
          ),
        },
      };
    case "harness.loop.failed":
      assertOnlyKeys(data, ["code", "message"], "harness event.data");
      return {
        ...common,
        type,
        data: {
          code: readNonEmptyString(data.code, "harness event.data.code"),
          message: readNonEmptyString(data.message, "harness event.data.message"),
        },
      };
    case "harness.stream.reset":
      assertOnlyKeys(data, ["reason"], "harness event.data");
      return {
        ...common,
        type,
        data: {
          reason: readLiteral(
            data.reason,
            ["cursor_expired", "stream_missing", "terminal_stream_missing", "corrupt_event"],
            "harness event.data.reason",
          ),
        },
      };
  }
}

function parseMessagePersisted(
  common: CommonEnvelope,
  data: UnknownRecord,
): HarnessMessagePersisted {
  assertOnlyKeys(
    data,
    ["message_kind", "completion_id", "tool_call_id", "message"],
    "harness event.data",
  );
  const kind = readLiteral(
    data.message_kind,
    ["assistant", "tool"],
    "harness event.data.message_kind",
  );
  const message = parseStreamMessage(data.message, "harness event.data.message");
  if (kind === "assistant") {
    if (message.role !== "assistant" || data.tool_call_id !== null) {
      throw new ValidationError("assistant persisted event discriminator is inconsistent");
    }
    return {
      ...common,
      type: "harness.message.persisted",
      data: {
        message_kind: kind,
        completion_id: parseCompletionId(
          data.completion_id,
          "harness event.data.completion_id",
        ),
        tool_call_id: null,
        message: { ...message, role: "assistant" },
      },
    };
  }
  if (message.role !== "tool" || data.completion_id !== null) {
    throw new ValidationError("tool persisted event discriminator is inconsistent");
  }
  const toolCallId = readNonEmptyString(
    data.tool_call_id,
    "harness event.data.tool_call_id",
  );
  if (message.tool_call_id !== toolCallId) {
    throw new ValidationError("tool persisted event IDs are inconsistent");
  }
  return {
    ...common,
    type: "harness.message.persisted",
    data: {
      message_kind: kind,
      completion_id: null,
      tool_call_id: toolCallId,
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
  const envelope = parseHarnessEventEnvelope(value);
  if (envelope.type !== event.eventType) {
    throw new ValidationError("SSE event name does not match harness envelope type");
  }
  return { kind: "harness", eventId: event.eventId, data: envelope };
}
