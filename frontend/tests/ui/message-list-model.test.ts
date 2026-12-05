import { describe, expect, it } from "vitest";

import {
  buildTurnListEntries,
  parsePersistedToolError,
} from "@/components/message-list-model";
import type {
  StreamingAssistant,
  ToolDisplay,
  TurnViewModel,
} from "@/stores";
import {
  parseCompletionId,
  parseEntityId,
  type TurnStepMessageResponse,
} from "@/types";

const conversationId = parseEntityId("123", "conversation");
const turnId = parseEntityId("789", "turn");
const requestMessageId = parseEntityId("456", "request message");

describe("Turn-First message list model", () => {
  it("paints immediately from user_message + final_message before messagesLoaded, then renders full steps after hydration", () => {
    const finalMsg = stepMessage("460", "5", "assistant", "Done", null);
    const unhydratedTurn = turnViewModel({
      id: turnId,
      turn_no: "1",
      userContent: "Run tools",
      finalMessage: finalMsg,
      messages: [],
      messagesLoaded: false,
    });

    const firstPaint = buildTurnListEntries([unhydratedTurn], null, [], []);
    expect(firstPaint.map((entry) => entry.key)).toEqual([
      "message:456",
      "turn:789",
    ]);
    const firstLoop = expectAgentLoop(firstPaint[1]);
    expect(firstLoop.items.map((item) => item.key)).toEqual(["message:460"]);

    const hydratedTurn: TurnViewModel = {
      ...unhydratedTurn,
      messagesLoaded: true,
      messages: [
        stepMessage("457", "2", "assistant", null, [
          toolCall("call-first", "first", '{"value":1}'),
        ]),
        stepMessage("458", "3", "tool", '{"ok":true}', null, "call-first"),
        finalMsg,
      ],
    };
    const hydrated = buildTurnListEntries([hydratedTurn], null, [], []);
    const hydratedLoop = expectAgentLoop(hydrated[1]);
    expect(hydratedLoop.items.map((item) => item.key)).toEqual([
      "tool:call-first",
      "message:460",
    ]);
  });

  it("keeps assistant Tool Call order and deduplicates persisted and live tools on replay", () => {
    const turn = turnViewModel({
      id: turnId,
      turn_no: "1",
      turnStatus: "running",
      messagesLoaded: true,
      messages: [
        stepMessage("457", "2", "assistant", null, [
          toolCall("call-first", "first", '{"value":1}'),
          toolCall("call-second", "second", '{"value":2}'),
        ]),
        stepMessage("458", "3", "tool", '{"ok":true}', null, "call-first"),
        stepMessage(
          "459",
          "4",
          "tool",
          '{"error":{"code":"tool_timeout","message":"Tool timed out safely."}}',
          null,
          "call-second",
        ),
        stepMessage("460", "5", "assistant", "Done", null),
      ],
    });
    const liveTools: readonly ToolDisplay[] = [
      liveTool("call-first", "completed"),
      {
        ...liveTool("call-second", "failed"),
        error: { code: "tool_timeout", message: "Live timeout." },
      },
    ];

    const entries = buildTurnListEntries([turn], turnId, [], liveTools);
    const loop = expectAgentLoop(entries[1]);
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

  it("omits null-content Tool Call assistant bubble but keeps one with content", () => {
    const turn = turnViewModel({
      id: turnId,
      turn_no: "1",
      messagesLoaded: true,
      messages: [
        stepMessage("457", "2", "assistant", null, [
          toolCall("call-only", "lookup", "{}"),
        ]),
        stepMessage("458", "3", "tool", "first result", null, "call-only"),
        stepMessage("459", "4", "assistant", "I will also explain.", [
          toolCall("call-with-content", "lookup", "{}"),
        ]),
        stepMessage("460", "5", "tool", "second result", null, "call-with-content"),
      ],
    });

    const entries = buildTurnListEntries([turn], null, [], []);
    const loop = expectAgentLoop(entries[1]);
    expect(loop.items.map((entry) => entry.key)).toEqual([
      "tool:call-only",
      "message:459",
      "tool:call-with-content",
    ]);
  });

  it("recovers persisted Tool failure without metadata and keeps ordinary output completed", () => {
    const failedTurn = turnViewModel({
      id: turnId,
      turn_no: "1",
      messagesLoaded: true,
      messages: [
        stepMessage("457", "2", "assistant", null, [
          toolCall("call-failed", "unstable", "{}"),
        ]),
        stepMessage(
          "458",
          "3",
          "tool",
          '{"error":{"code":"tool_execution_failed","message":"Safe failure."}}',
          null,
          "call-failed",
        ),
      ],
    });
    const ordinaryTurn = turnViewModel({
      id: parseEntityId("790", "turn 2"),
      turn_no: "2",
      requestMessageId: parseEntityId("500", "req 2"),
      messagesLoaded: true,
      messages: [
        stepMessage("459", "4", "assistant", null, [
          toolCall("call-output", "ordinary", "{}"),
        ], null, parseEntityId("790", "turn 2")),
        stepMessage(
          "460",
          "5",
          "tool",
          '{"error":{"code":"business_value","message":"Data"},"extra":true}',
          null,
          "call-output",
          parseEntityId("790", "turn 2"),
        ),
      ],
    });

    const failedEntries = buildTurnListEntries([failedTurn], null, [], []);
    const ordinaryEntries = buildTurnListEntries([ordinaryTurn], null, [], []);

    expect(expectAgentLoop(failedEntries[1]).items[0]).toMatchObject({
      kind: "tool",
      status: "failed",
      errorMessage: "Safe failure.",
      result: null,
    });
    expect(expectAgentLoop(ordinaryEntries[1]).items[0]).toMatchObject({
      kind: "tool",
      status: "completed",
      errorMessage: null,
    });
  });

  it("places unpersisted streaming items only under the matching active turn", () => {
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
    const runningTurn = turnViewModel({
      id: turnId,
      turn_no: "1",
      turnStatus: "running",
      messages: [],
      messagesLoaded: true,
    });

    const entries = buildTurnListEntries(
      [runningTurn],
      turnId,
      streaming,
      [liveTool("call-live", "started")],
    );

    const loop = expectAgentLoop(entries[1]);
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

  it("attaches per-turn usage, turnStatus, and inline error onto each agent loop entry", () => {
    const completedTurn = turnViewModel({
      id: turnId,
      turn_no: "1",
      usage: { input_tokens: 120, output_tokens: 45, total_tokens: 165 },
      messagesLoaded: true,
      messages: [stepMessage("457", "2", "assistant", "First answer", null)],
    });
    const failedTurn = turnViewModel({
      id: parseEntityId("790", "turn 2"),
      turn_no: "2",
      requestMessageId: parseEntityId("500", "req 2"),
      turnStatus: "failed",
      usage: null,
      error: { code: "agent_execution_failed", message: "Provider timed out." },
      messagesLoaded: true,
      messages: [],
    });

    const entries = buildTurnListEntries([completedTurn, failedTurn], null, [], []);
    expect(entries.map((entry) => entry.key)).toEqual([
      "message:456",
      "turn:789",
      "message:500",
      "turn:790",
    ]);
    expect(expectAgentLoop(entries[1])).toMatchObject({
      turnId: "789",
      turnStatus: "completed",
      error: null,
      usage: { input_tokens: 120, output_tokens: 45, total_tokens: 165 },
    });
    expect(expectAgentLoop(entries[3])).toMatchObject({
      turnId: "790",
      turnStatus: "failed",
      error: { code: "agent_execution_failed", message: "Provider timed out." },
      usage: null,
    });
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

function turnViewModel(
  options: Readonly<{
    id: string;
    turn_no: string;
    requestMessageId?: string;
    userContent?: string;
    turnStatus?: TurnViewModel["turn_status"];
    usage?: TurnViewModel["usage"];
    error?: TurnViewModel["error"];
    finalMessage?: TurnStepMessageResponse | null;
    messages?: readonly TurnStepMessageResponse[];
    messagesLoaded?: boolean;
  }>,
): TurnViewModel {
  const reqId = options.requestMessageId ?? requestMessageId;
  return {
    id: parseEntityId(options.id, "turn"),
    conversation_id: conversationId,
    turn_no: options.turn_no,
    parent_turn_id: null,
    request_message_id: reqId,
    attempt_no: 1,
    is_active: true,
    turn_status: options.turnStatus ?? "completed",
    final_message_id: options.finalMessage?.id ?? null,
    provider: "openai",
    model: "gpt-test",
    model_calls: 1,
    tool_calls: 0,
    usage: options.usage ?? null,
    error: options.error ?? null,
    events_url: `/api/v1/conversations/${conversationId}/turns/${options.id}/events`,
    started_at: "2026-07-26T00:00:00Z",
    first_token_at: null,
    finished_at: options.turnStatus === "running" ? null : "2026-07-26T00:00:01Z",
    user_message: {
      id: reqId,
      sequence_no: "1",
      role: "user",
      content: options.userContent ?? "Hello",
      created_at: "2026-07-26T00:00:00Z",
    },
    final_message: options.finalMessage ?? null,
    messages: options.messages ?? [],
    messagesLoaded: options.messagesLoaded ?? true,
  };
}

function stepMessage(
  id: string,
  sequenceNo: string,
  role: TurnStepMessageResponse["role"],
  content: string | null,
  toolCalls: TurnStepMessageResponse["tool_calls"],
  toolCallId: string | null = null,
  msgTurnId = turnId,
): TurnStepMessageResponse {
  return {
    id: parseEntityId(id, "message"),
    turn_id: msgTurnId,
    sequence_no: sequenceNo,
    role,
    content,
    tool_calls: toolCalls,
    tool_call_id: toolCallId,
    created_at: "2026-07-26T00:00:00Z",
  };
}

function expectAgentLoop(
  entry: ReturnType<typeof buildTurnListEntries>[number] | undefined,
): Extract<ReturnType<typeof buildTurnListEntries>[number], { kind: "agent-loop" }> {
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
): NonNullable<TurnStepMessageResponse["tool_calls"]>[number] {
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
