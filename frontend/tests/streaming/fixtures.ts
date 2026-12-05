import { readFileSync } from "node:fs";
import { fileURLToPath, URL } from "node:url";

import {
  type AgentEventType,
  AGENT_EVENT_TYPES,
  type IncomingSseEvent,
  parseCompletionId,
  parseRedisStreamId,
  readLiteral,
  readRecord,
} from "@/types";

const contractsDirectory = new URL("../../../docs/contracts/phase1/", import.meta.url);

export function loadHttpGolden(): Record<string, unknown> {
  return loadJsonObject(new URL("http-golden.json", contractsDirectory));
}

export function loadSseGolden(): Record<string, unknown> {
  return loadJsonObject(new URL("sse-golden.json", contractsDirectory));
}

export function goldenDefaultEvent(
  eventId: string,
  key: "text_chunk" | "tool_chunk" | "done",
): IncomingSseEvent {
  const value = loadSseGolden()[key];
  return {
    eventId: parseRedisStreamId(eventId, "test event ID"),
    eventType: "message",
    data: key === "done" ? "[DONE]" : JSON.stringify(value),
  };
}

export function goldenAgentEvent(
  eventId: string,
  key:
    | "assistant_persisted"
    | "tool_persisted"
    | "loop_completed"
    | "loop_failed"
    | "stream_reset",
): IncomingSseEvent {
  const value = loadSseGolden()[key];
  const record = readRecord(value, `SSE golden.${key}`);
  const type = readLiteral(record.type, AGENT_EVENT_TYPES, `SSE golden.${key}.type`);
  return {
    eventId: parseRedisStreamId(eventId, "test event ID"),
    eventType: type,
    data: JSON.stringify(value),
  };
}

export function derivedChunkEvent(
  eventId: string,
  completionId: string,
  content: string | null,
  finishReason: "stop" | "tool_calls" | null = null,
): IncomingSseEvent {
  const base = readRecord(loadSseGolden().text_chunk, "SSE golden.text_chunk");
  return {
    eventId: parseRedisStreamId(eventId, "test event ID"),
    eventType: "message",
    data: JSON.stringify({
      ...base,
      id: parseCompletionId(completionId, "test completion ID"),
      choices: [
        {
          index: 0,
          delta: content === null ? {} : { role: "assistant", content },
          finish_reason: finishReason,
        },
      ],
    }),
  };
}

export function derivedToolChunkEvent(
  eventId: string,
  completionId: string,
  index: number,
  fragment: Readonly<{ id?: string; name?: string; arguments?: string }>,
): IncomingSseEvent {
  const base = readRecord(loadSseGolden().tool_chunk, "SSE golden.tool_chunk");
  return {
    eventId: parseRedisStreamId(eventId, "test event ID"),
    eventType: "message",
    data: JSON.stringify({
      ...base,
      id: parseCompletionId(completionId, "test completion ID"),
      choices: [
        {
          index: 0,
          delta: {
            tool_calls: [
              {
                index,
                ...(fragment.id === undefined ? {} : { id: fragment.id }),
                type: "function",
                function: {
                  ...(fragment.name === undefined ? {} : { name: fragment.name }),
                  ...(fragment.arguments === undefined
                    ? {}
                    : { arguments: fragment.arguments }),
                },
              },
            ],
          },
          finish_reason: null,
        },
      ],
    }),
  };
}

export function derivedAgentEvent(
  eventId: string,
  type: AgentEventType,
  data: object,
  overrides: Readonly<{ conversationId?: string; turnId?: string }> = {},
): IncomingSseEvent {
  const base = readRecord(
    loadSseGolden().assistant_persisted,
    "SSE golden.assistant_persisted",
  );
  return {
    eventId: parseRedisStreamId(eventId, "test event ID"),
    eventType: type,
    data: JSON.stringify({
      schema_version: base.schema_version,
      conversation_id: overrides.conversationId ?? base.conversation_id,
      turn_id: overrides.turnId ?? base.turn_id,
      type,
      created_at: base.created_at,
      data,
    }),
  };
}

function loadJsonObject(url: URL): Record<string, unknown> {
  const value: unknown = JSON.parse(readFileSync(fileURLToPath(url), "utf8"));
  return readRecord(value, url.pathname);
}
