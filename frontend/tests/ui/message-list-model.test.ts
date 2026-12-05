import { describe, expect, it } from "vitest";

import {
  buildMessageListEntries,
  parsePersistedToolError,
} from "@/components/message-list-model";
import type {
  DisplayMessage,
  StreamingAssistant,
  ToolDisplay,
} from "@/stores";
import { parseCompletionId, parseEntityId } from "@/types";

const conversationId = parseEntityId("123", "conversation");
const requestMessageId = parseEntityId("456", "request message");

describe("message list tool trace model", () => {
  it("keeps assistant Tool Call order and renders each persisted/live Tool once", () => {
    const messages: readonly DisplayMessage[] = [
      message("457", "2", "assistant", null, [
        toolCall("call-first", "first", '{"value":1}'),
        toolCall("call-second", "second", '{"value":2}'),
      ]),
      message("458", "3", "tool", '{"ok":true}', null, "call-first"),
      message(
        "459",
        "4",
        "tool",
        '{"error":{"code":"tool_timeout","message":"Tool timed out safely."}}',
        null,
        "call-second",
      ),
      message("460", "5", "assistant", "Done", null),
    ];
    const liveTools: readonly ToolDisplay[] = [
      liveTool("call-first", "completed"),
      {
        ...liveTool("call-second", "failed"),
        error: { code: "tool_timeout", message: "Live timeout." },
      },
    ];

    const entries = buildMessageListEntries(messages, [], liveTools);

    expect(entries.map((entry) => entry.key)).toEqual(["loop:456"]);
    const loop = expectAgentLoop(entries[0]);
    expect(loop.items.map((entry) => entry.key)).toEqual([
      "tool:call-first",
      "tool:call-second",
      "message:460",
    ]);
    expect(loop.items.filter((entry) => entry.kind === "tool")).toHaveLength(2);
    expect(loop.items[0]).toMatchObject({
      kind: "tool",
      toolCallId: "call-first",
      name: "first",
      status: "completed",
      result: '{"ok":true}',
    });
    expect(loop.items[1]).toMatchObject({
      kind: "tool",
      toolCallId: "call-second",
      name: "second",
      status: "failed",
      result: null,
      errorMessage: "Live timeout.",
    });
  });

  it("omits a null-content Tool Call assistant bubble but keeps one with content", () => {
    const entries = buildMessageListEntries(
      [
        message("457", "2", "assistant", null, [
          toolCall("call-only", "lookup", "{}"),
        ]),
        message("458", "3", "tool", "first result", null, "call-only"),
        message("459", "4", "assistant", "I will also explain.", [
          toolCall("call-with-content", "lookup", "{}"),
        ]),
        message(
          "460",
          "5",
          "tool",
          "second result",
          null,
          "call-with-content",
        ),
      ],
      [],
      [],
    );

    const loop = expectAgentLoop(entries[0]);
    expect(loop.items.map((entry) => entry.key)).toEqual([
      "tool:call-only",
      "message:459",
      "tool:call-with-content",
    ]);
  });

  it("recovers a persisted Tool failure without metadata and keeps ordinary output completed", () => {
    const failed = buildMessageListEntries(
      [
        message("457", "2", "assistant", null, [
          toolCall("call-failed", "unstable", "{}"),
        ]),
        message(
          "458",
          "3",
          "tool",
          '{"error":{"code":"tool_execution_failed","message":"Safe failure."}}',
          null,
          "call-failed",
        ),
      ],
      [],
      [],
    );
    const ordinary = buildMessageListEntries(
      [
        message("459", "4", "assistant", null, [
          toolCall("call-output", "ordinary", "{}"),
        ]),
        message(
          "460",
          "5",
          "tool",
          '{"error":{"code":"business_value","message":"Data"},"extra":true}',
          null,
          "call-output",
        ),
      ],
      [],
      [],
    );

    expect(expectAgentLoop(failed[0]).items[0]).toMatchObject({
      kind: "tool",
      status: "failed",
      errorMessage: "Safe failure.",
      result: null,
    });
    expect(expectAgentLoop(ordinary[0]).items[0]).toMatchObject({
      kind: "tool",
      status: "completed",
      errorMessage: null,
    });
  });

  it("places an unpersisted streaming Tool directly after its completion", () => {
    const streaming: readonly StreamingAssistant[] = [
      {
        completionId: parseCompletionId("completion-one", "completion"),
        model: "test-model",
        content: "Checking",
        finishReason: "tool_calls",
        toolCalls: [
          {
            index: 0,
            id: "call-live",
            name: "lookup",
            arguments: '{"city":"Hangzhou"}',
          },
        ],
      },
    ];

    const entries = buildMessageListEntries(
      [],
      streaming,
      [liveTool("call-live", "started")],
      requestMessageId,
    );

    expect(entries.map((entry) => entry.key)).toEqual(["loop:456"]);
    const loop = expectAgentLoop(entries[0]);
    expect(loop.streaming).toBe(true);
    expect(loop.items.map((entry) => entry.key)).toEqual([
      "completion:completion-one",
      "tool:call-live",
    ]);
    expect(loop.items[1]).toMatchObject({
      kind: "tool",
      name: "lookup",
      status: "started",
    });
  });

  it("groups every assistant and Tool item by the user message that started its loop", () => {
    const secondRequestId = parseEntityId("500", "second request message");
    const entries = buildMessageListEntries(
      [
        message("456", "1", "user", "First request", null),
        message("457", "2", "assistant", "Checking", [
          toolCall("call-first", "lookup", "{}"),
        ]),
        message("458", "3", "tool", "result", null, "call-first"),
        message("459", "4", "assistant", "First answer", null),
        message("500", "5", "user", "Second request", null),
        message(
          "501",
          "6",
          "assistant",
          "Second answer",
          null,
          null,
          secondRequestId,
        ),
      ],
      [],
      [],
    );

    expect(entries.map((entry) => entry.key)).toEqual([
      "message:456",
      "loop:456",
      "message:500",
      "loop:500",
    ]);
    expect(expectAgentLoop(entries[1]).items.map((item) => item.key)).toEqual([
      "message:457",
      "tool:call-first",
      "message:459",
    ]);
    expect(expectAgentLoop(entries[3]).items.map((item) => item.key)).toEqual([
      "message:501",
    ]);
  });

  it("populates turn usage on each agent loop from turnUsageByRequestId and defaults missing turns to null", () => {
    const secondRequestId = parseEntityId("500", "second request message");
    const entries = buildMessageListEntries(
      [
        message("456", "1", "user", "First request", null),
        message("457", "2", "assistant", "First answer", null),
        message("500", "3", "user", "Second request", null),
        message(
          "501",
          "4",
          "assistant",
          "Second answer",
          null,
          null,
          secondRequestId,
        ),
      ],
      [],
      [],
      null,
      {
        [requestMessageId]: {
          input_tokens: 120,
          output_tokens: 45,
          total_tokens: 165,
        },
      },
    );

    expect(expectAgentLoop(entries[1]).usage).toEqual({
      input_tokens: 120,
      output_tokens: 45,
      total_tokens: 165,
    });
    expect(expectAgentLoop(entries[3]).usage).toBeNull();
  });
});

describe("persisted Tool error parser", () => {
  it("accepts only the exact stable application error shape", () => {
    expect(
      parsePersistedToolError(
        '{"error":{"code":"tool_timeout","message":"Timed out."}}',
      ),
    ).toEqual({ code: "tool_timeout", message: "Timed out." });
    expect(
      parsePersistedToolError(
        '{"error":{"code":"tool_timeout","message":"Timed out.","raw":"secret"}}',
      ),
    ).toBeNull();
    expect(
      parsePersistedToolError(
        '{"error":{"code":"","message":"Timed out."}}',
      ),
    ).toBeNull();
    expect(
      parsePersistedToolError(
        '{"error":{"code":"tool_timeout","message":"   "}}',
      ),
    ).toBeNull();
    expect(parsePersistedToolError("not json")).toBeNull();
  });
});

function message(
  id: string,
  sequenceNo: string,
  role: DisplayMessage["role"],
  content: string | null,
  toolCalls: DisplayMessage["tool_calls"],
  toolCallId: string | null = null,
  messageRequestId = requestMessageId,
): DisplayMessage {
  return {
    id: parseEntityId(id, "message"),
    conversation_id: conversationId,
    sequence_no: sequenceNo,
    role,
    content,
    tool_calls: toolCalls,
    tool_call_id: toolCallId,
    request_message_id: role === "user" ? null : messageRequestId,
    created_at: "2026-07-26T00:00:00Z",
  };
}

function expectAgentLoop(
  entry: ReturnType<typeof buildMessageListEntries>[number] | undefined,
): Extract<ReturnType<typeof buildMessageListEntries>[number], { kind: "agent-loop" }> {
  expect(entry?.kind).toBe("agent-loop");
  if (entry === undefined || entry.kind !== "agent-loop") {
    throw new Error("Expected an Agent Loop entry.");
  }
  return entry;
}

function toolCall(
  id: string,
  name: string,
  argumentsText: string,
): NonNullable<DisplayMessage["tool_calls"]>[number] {
  return {
    id,
    type: "function",
    function: {
      name,
      arguments: argumentsText,
    },
  };
}

function liveTool(
  toolCallId: string,
  status: ToolDisplay["status"],
): ToolDisplay {
  return {
    toolCallId,
    name: "",
    arguments: "",
    status,
    messageId: null,
    error: null,
  };
}
