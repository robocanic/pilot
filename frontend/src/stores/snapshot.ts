import {
  type CompletionId,
  type EntityId,
  type FinishReason,
  parseCompletionId,
  parseEntityId,
  parseNullableTurnUsage,
  parseRedisStreamId,
  type RedisStreamId,
  ValidationError,
} from "@/types";
import {
  assertOnlyKeys,
  readArray,
  readLiteral,
  readNonEmptyString,
  readNonNegativeInteger,
  readNullableString,
  readRecord,
} from "@/types/validation";

import type {
  ConversationStreamState,
  StreamError,
  StreamingAssistant,
  StreamingToolCall,
  ToolDisplay,
} from "./stream-reducer";

const SNAPSHOT_SCHEMA_VERSION = 1;
const SNAPSHOT_PREFIX = "pilot:stream:v1";

export abstract class BaseSnapshotStorage {
  public abstract get(key: string): string | null;
  public abstract set(key: string, value: string): void;
  public abstract remove(key: string): void;
  public keys(): readonly string[] {
    return [];
  }
}

export class SessionSnapshotStorage extends BaseSnapshotStorage {
  public override get(key: string): string | null {
    return window.sessionStorage.getItem(key);
  }

  public override set(key: string, value: string): void {
    window.sessionStorage.setItem(key, value);
  }

  public override remove(key: string): void {
    window.sessionStorage.removeItem(key);
  }

  public override keys(): readonly string[] {
    const keys: string[] = [];
    for (let index = 0; index < window.sessionStorage.length; index += 1) {
      const key = window.sessionStorage.key(index);
      if (key !== null) {
        keys.push(key);
      }
    }
    return keys;
  }
}

export class StreamSnapshotRepository {
  readonly #storage: BaseSnapshotStorage;

  public constructor(storage: BaseSnapshotStorage) {
    this.#storage = storage;
  }

  public restore(
    userId: EntityId,
    conversationId: EntityId,
    requestMessageId: EntityId,
    expectedTurnId: EntityId | null = null,
  ): ConversationStreamState | null {
    const key = streamSnapshotKey(userId, conversationId);
    const raw = this.#storage.get(key);
    if (raw === null) {
      return null;
    }
    try {
      const value: unknown = JSON.parse(raw);
      const state = parseStreamSnapshot(value);
      if (
        state.conversationId !== conversationId ||
        state.requestMessageId !== requestMessageId ||
        (expectedTurnId !== null &&
          state.turnId !== null &&
          state.turnId !== expectedTurnId)
      ) {
        this.#storage.remove(key);
        return null;
      }
      if (expectedTurnId !== null && state.turnId === null) {
        return { ...state, turnId: expectedTurnId };
      }
      return state;
    } catch (error: unknown) {
      this.#storage.remove(key);
      return null;
    }
  }

  public save(userId: EntityId, state: ConversationStreamState): void {
    this.#storage.set(
      streamSnapshotKey(userId, state.conversationId),
      JSON.stringify(encodeStreamSnapshot(state)),
    );
  }

  public clear(userId: EntityId, conversationId: EntityId): void {
    this.#storage.remove(streamSnapshotKey(userId, conversationId));
  }

  public clearUser(userId: EntityId): void {
    const prefix = `${SNAPSHOT_PREFIX}:${userId}:`;
    for (const key of this.#storage.keys()) {
      if (key.startsWith(prefix)) {
        this.#storage.remove(key);
      }
    }
  }
}

export function streamSnapshotKey(userId: EntityId, conversationId: EntityId): string {
  return `${SNAPSHOT_PREFIX}:${userId}:${conversationId}`;
}

function encodeStreamSnapshot(state: ConversationStreamState): object {
  return {
    schema_version: SNAPSHOT_SCHEMA_VERSION,
    conversation_id: state.conversationId,
    request_message_id: state.requestMessageId,
    turn_id: state.turnId,
    last_event_id: state.lastEventId,
    seen_event_ids: state.seenEventIds,
    streaming_messages: state.streamingMessages.map((message) => ({
      completion_id: message.completionId,
      model: message.model,
      content: message.content,
      tool_calls: message.toolCalls.map((toolCall) => ({
        index: toolCall.index,
        id: toolCall.id,
        name: toolCall.name,
        arguments: toolCall.arguments,
      })),
      finish_reason: message.finishReason,
    })),
    tools: state.tools.map((tool) => ({
      tool_call_id: tool.toolCallId,
      name: tool.name,
      arguments: tool.arguments,
      status: tool.status,
      message_id: tool.messageId,
      error: tool.error,
    })),
    usage: state.usage,
    phase: state.phase,
    error: state.error,
    loop_completed: state.loopCompleted,
    received_done: state.receivedDone,
  };
}

export function parseStreamSnapshot(value: unknown): ConversationStreamState {
  const record = readRecord(value, "stream snapshot");
  assertOnlyKeys(
    record,
    [
      "schema_version",
      "conversation_id",
      "request_message_id",
      "turn_id",
      "last_event_id",
      "seen_event_ids",
      "streaming_messages",
      "tools",
      "usage",
      "phase",
      "error",
      "loop_completed",
      "received_done",
    ],
    "stream snapshot",
  );
  if (record.schema_version !== SNAPSHOT_SCHEMA_VERSION) {
    throw new ValidationError("stream snapshot has an unsupported schema_version");
  }
  return {
    conversationId: parseEntityId(record.conversation_id, "stream snapshot.conversation_id"),
    requestMessageId: parseEntityId(
      record.request_message_id,
      "stream snapshot.request_message_id",
    ),
    turnId:
      record.turn_id === null
        ? null
        : parseEntityId(record.turn_id, "stream snapshot.turn_id"),
    lastEventId: parseRedisStreamId(record.last_event_id, "stream snapshot.last_event_id"),
    seenEventIds: readArray(record.seen_event_ids, "stream snapshot.seen_event_ids").map(
      (item, index) =>
        parseRedisStreamId(item, `stream snapshot.seen_event_ids[${index}]`),
    ),
    streamingMessages: readArray(
      record.streaming_messages,
      "stream snapshot.streaming_messages",
    ).map((item, index) => parseStreamingAssistant(item, index)),
    tools: readArray(record.tools, "stream snapshot.tools").map((item, index) =>
      parseToolDisplay(item, index),
    ),
    usage: parseNullableTurnUsage(record.usage, "stream snapshot.usage"),
    phase: readLiteral(
      record.phase,
      ["running", "completing", "completed", "failed", "reset"],
      "stream snapshot.phase",
    ),
    error: parseStreamError(record.error, "stream snapshot.error"),
    loopCompleted: readBoolean(record.loop_completed, "stream snapshot.loop_completed"),
    receivedDone: readBoolean(record.received_done, "stream snapshot.received_done"),
  };
}

function parseStreamingAssistant(value: unknown, index: number): StreamingAssistant {
  const path = `stream snapshot.streaming_messages[${index}]`;
  const record = readRecord(value, path);
  assertOnlyKeys(
    record,
    ["completion_id", "model", "content", "tool_calls", "finish_reason"],
    path,
  );
  return {
    completionId: parseCompletionId(record.completion_id, `${path}.completion_id`),
    model: readNonEmptyString(record.model, `${path}.model`),
    content: readNonEmptyOrEmptyString(record.content, `${path}.content`),
    toolCalls: readArray(record.tool_calls, `${path}.tool_calls`).map((item, toolIndex) =>
      parseStreamingToolCall(item, path, toolIndex),
    ),
    finishReason: parseFinishReason(record.finish_reason, `${path}.finish_reason`),
  };
}

function parseStreamingToolCall(
  value: unknown,
  parentPath: string,
  index: number,
): StreamingToolCall {
  const path = `${parentPath}.tool_calls[${index}]`;
  const record = readRecord(value, path);
  assertOnlyKeys(record, ["index", "id", "name", "arguments"], path);
  return {
    index: readNonNegativeInteger(record.index, `${path}.index`),
    id: readNullableString(record.id, `${path}.id`),
    name: readNonEmptyOrEmptyString(record.name, `${path}.name`),
    arguments: readNonEmptyOrEmptyString(record.arguments, `${path}.arguments`),
  };
}

function parseToolDisplay(value: unknown, index: number): ToolDisplay {
  const path = `stream snapshot.tools[${index}]`;
  const record = readRecord(value, path);
  assertOnlyKeys(
    record,
    ["tool_call_id", "name", "arguments", "status", "message_id", "error"],
    path,
  );
  return {
    toolCallId: readNonEmptyString(record.tool_call_id, `${path}.tool_call_id`),
    name: readNonEmptyOrEmptyString(record.name, `${path}.name`),
    arguments: readNonEmptyOrEmptyString(record.arguments, `${path}.arguments`),
    status: readLiteral(
      record.status,
      ["pending", "started", "completed", "failed"],
      `${path}.status`,
    ),
    messageId:
      record.message_id === null
        ? null
        : parseEntityId(record.message_id, `${path}.message_id`),
    error: parseStreamError(record.error, `${path}.error`),
  };
}

function parseStreamError(value: unknown, path: string): StreamError | null {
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

function parseFinishReason(value: unknown, path: string): FinishReason | null {
  return value === null
    ? null
    : readLiteral(value, ["stop", "length", "tool_calls", "content_filter"], path);
}

function readBoolean(value: unknown, path: string): boolean {
  if (typeof value !== "boolean") {
    throw new ValidationError(`${path} must be a boolean`);
  }
  return value;
}

function readNonEmptyOrEmptyString(value: unknown, path: string): string {
  if (typeof value !== "string") {
    throw new ValidationError(`${path} must be a string`);
  }
  return value;
}

export const streamSnapshotRepository = new StreamSnapshotRepository(
  new SessionSnapshotStorage(),
);
