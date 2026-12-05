import { describe, expect, it } from "vitest";

import { ApiClient, ApiError } from "@/api";
import {
  parseAgentEventEnvelope,
  parseConversationListResponse,
  parseConversationResponse,
  parseIncomingSseEvent,
  parseRedisStreamId,
  parseTurnListResponse,
  parseTurnMessagesResponse,
  parseTurnResponse,
  parseTurnStepMessageResponse,
  parseTurnSubmissionResponse,
  parseTurnUsage,
  ValidationError,
} from "@/types";

import { RecordingHttpTransport } from "./fakes";
import { loadHttpGolden, loadSseGolden } from "./fixtures";

describe("frozen F8 HTTP and SSE contracts", () => {
  it("validates shared HTTP golden responses and preserves decimal IDs as strings", () => {
    const golden = loadHttpGolden();
    const conversations = parseConversationListResponse(golden.conversation_list);
    const conversation = parseConversationResponse(golden.conversation_detail);
    const accepted = parseTurnSubmissionResponse(golden.turn_accepted);
    const turns = parseTurnListResponse(golden.turn_list);
    const turnMessages = parseTurnMessagesResponse(golden.turn_messages);

    expect(conversations.items[0]?.id).toBe("123");
    expect(typeof conversations.items[0]?.id).toBe("string");
    expect(conversation.active_turn_id).toBeNull();
    expect(accepted.conversation.agent_status).toBe("running");
    expect(accepted.conversation.active_turn_id).toBe("789");
    expect(accepted.turn.id).toBe("789");
    expect(accepted.turn.turn_status).toBe("running");
    expect(accepted.turn.events_url).toBe("/api/v1/conversations/123/turns/789/events");
    expect(accepted.turn.user_message.id).toBe("456");
    expect(accepted.turn.final_message).toBeNull();
    expect(turns.items[0]?.id).toBe("789");
    expect(turns.items[0]?.final_message?.id).toBe("459");
    expect(turns.next_cursor).toBeNull();
    expect(turns.active_turn_id).toBeNull();
    expect(turnMessages.items).toHaveLength(3);
    expect(turnMessages.items[0]?.sequence_no).toBe("2");
    expect(turnMessages.items[0]?.turn_id).toBe("789");
  });

  it("rejects legacy F7 shapes and unknown private fields", () => {
    const golden = loadHttpGolden();

    // ConversationResponse must reject legacy events_url
    const legacyConversation = {
      ...(golden.conversation_detail as Record<string, unknown>),
      events_url: "/api/v1/conversations/123/events",
    };
    expect(() => parseConversationResponse(legacyConversation)).toThrow(ValidationError);

    // TurnListResponse must reject legacy total_usage and redundant has_more
    const legacyTurnList = {
      ...(golden.turn_list as Record<string, unknown>),
      total_usage: { input_tokens: 120, output_tokens: 45, total_tokens: 165 },
    };
    expect(() => parseTurnListResponse(legacyTurnList)).toThrow(ValidationError);
    expect(() =>
      parseTurnListResponse({
        ...(golden.turn_list as Record<string, unknown>),
        has_more: false,
      }),
    ).toThrow(ValidationError);

    // TurnMessagesResponse must reject private provider_state
    const turnMessages = structuredClone(golden.turn_messages) as {
      items: Record<string, unknown>[];
    };
    turnMessages.items[0] = {
      ...turnMessages.items[0],
      provider_state: { reasoning_content: "secret" },
    };
    expect(() => parseTurnMessagesResponse(turnMessages)).toThrow(ValidationError);

    // AgentEventEnvelope must reject legacy request_message_id
    const sseGolden = loadSseGolden();
    const legacyEnvelope = {
      ...(sseGolden.assistant_persisted as Record<string, unknown>),
      request_message_id: "456",
    };
    expect(() => parseAgentEventEnvelope(legacyEnvelope)).toThrow(ValidationError);
  });

  it("validates every shared F8 agent golden event including terminal metadata", () => {
    const golden = loadSseGolden();
    const assistantPersisted = parseAgentEventEnvelope(golden.assistant_persisted);
    const toolPersisted = parseAgentEventEnvelope(golden.tool_persisted);
    const loopCompleted = parseAgentEventEnvelope(golden.loop_completed);
    const loopFailed = parseAgentEventEnvelope(golden.loop_failed);
    const streamReset = parseAgentEventEnvelope(golden.stream_reset);

    expect(assistantPersisted.type).toBe("agent.message.persisted");
    expect(assistantPersisted.turn_id).toBe("789");
    expect(toolPersisted.type).toBe("agent.message.persisted");
    expect(toolPersisted.turn_id).toBe("789");
    expect(loopCompleted.type).toBe("agent.loop.completed");
    if (loopCompleted.type === "agent.loop.completed") {
      expect(loopCompleted.data.model_calls).toBe(2);
      expect(loopCompleted.data.tool_calls).toBe(1);
      expect(loopCompleted.data.first_token_at).toBe("2026-07-25T12:00:01Z");
      expect(loopCompleted.data.finished_at).toBe("2026-07-25T12:00:03Z");
    }
    expect(loopFailed.type).toBe("agent.loop.failed");
    if (loopFailed.type === "agent.loop.failed") {
      expect(loopFailed.data.model_calls).toBe(1);
      expect(loopFailed.data.tool_calls).toBe(0);
      expect(loopFailed.data.first_token_at).toBeNull();
      expect(loopFailed.data.finished_at).toBe("2026-07-25T12:00:03Z");
    }
    expect(streamReset.type).toBe("agent.stream.reset");
    expect(streamReset.turn_id).toBe("789");
  });

  it("parses TurnListResponse, TurnResponse, and TurnStepMessageResponse strictly", () => {
    const golden = loadHttpGolden();
    const turns = parseTurnListResponse(golden.turn_list);
    expect(turns.items[0]?.usage).toEqual({
      input_tokens: 120,
      output_tokens: 45,
      total_tokens: 165,
    });
    expect(turns.items[0]?.turn_no).toBe("1");
    expect(turns.items[0]?.is_active).toBe(true);
    expect(turns.items[0]?.model_calls).toBe(2);
    expect(turns.items[0]?.tool_calls).toBe(1);

    const emptyTurns = parseTurnListResponse({
      items: [],
      next_cursor: null,
      active_turn_id: null,
    });
    expect(emptyTurns).toEqual({
      items: [],
      next_cursor: null,
      active_turn_id: null,
    });

    expect(() =>
      parseTurnUsage({ input_tokens: -1, output_tokens: 0, total_tokens: 0 }, "usage"),
    ).toThrow(ValidationError);
    expect(() =>
      parseTurnUsage({ input_tokens: 1.5, output_tokens: 0, total_tokens: 1 }, "usage"),
    ).toThrow(ValidationError);
    expect(() =>
      parseTurnUsage({ input_tokens: 0, output_tokens: 0 }, "usage"),
    ).toThrow(ValidationError);
    expect(() =>
      parseTurnUsage(
        { input_tokens: 0, output_tokens: 0, total_tokens: 0, cached_tokens: 0 },
        "usage",
      ),
    ).toThrow(ValidationError);

    const accepted = structuredClone(golden.turn_accepted) as {
      conversation: Record<string, unknown>;
      turn: Record<string, unknown>;
    };
    const turnWithZeroAttempt = structuredClone(accepted.turn);
    turnWithZeroAttempt.attempt_no = 0;
    expect(() => parseTurnResponse(turnWithZeroAttempt)).toThrow(ValidationError);

    const turnWithBadEventsUrl = structuredClone(accepted.turn);
    turnWithBadEventsUrl.events_url = "https://evil.example/events";
    expect(() => parseTurnResponse(turnWithBadEventsUrl)).toThrow(ValidationError);

    const firstTurnItem = (golden.turn_list as { items: Record<string, unknown>[] }).items[0];
    if (firstTurnItem === undefined) {
      throw new Error("HTTP golden turn_list.items[0] is missing.");
    }
    const turnWithNonAssistantFinal = structuredClone(firstTurnItem);
    turnWithNonAssistantFinal.final_message = {
      id: "458",
      turn_id: "789",
      sequence_no: "3",
      role: "tool",
      content: '{"ok":true}',
      tool_calls: null,
      tool_call_id: "call_slow",
      created_at: "2026-07-25T12:00:02Z",
    };
    expect(() => parseTurnResponse(turnWithNonAssistantFinal)).toThrow(ValidationError);

    const mismatchedConversation = structuredClone(accepted);
    mismatchedConversation.turn.conversation_id = "999";
    expect(() => parseTurnSubmissionResponse(mismatchedConversation)).toThrow(
      ValidationError,
    );

    const mismatchedRequestMessage = structuredClone(accepted);
    mismatchedRequestMessage.turn.request_message_id = "999";
    expect(() => parseTurnSubmissionResponse(mismatchedRequestMessage)).toThrow(
      ValidationError,
    );

    // TurnStepMessageResponse rejects user role and missing turn_id
    expect(() =>
      parseTurnStepMessageResponse({
        id: "456",
        turn_id: "789",
        sequence_no: "1",
        role: "user",
        content: "hello",
        tool_calls: null,
        tool_call_id: null,
        created_at: "2026-07-25T12:00:00Z",
      }),
    ).toThrow(ValidationError);

    expect(() =>
      parseTurnStepMessageResponse({
        id: "457",
        turn_id: null,
        sequence_no: "2",
        role: "assistant",
        content: "hello",
        tool_calls: null,
        tool_call_id: null,
        created_at: "2026-07-25T12:00:01Z",
      }),
    ).toThrow(ValidationError);

    const validAssistant = parseTurnStepMessageResponse({
      id: "457",
      turn_id: "789",
      sequence_no: "2",
      role: "assistant",
      content: "hello",
      tool_calls: null,
      tool_call_id: null,
      created_at: "2026-07-25T12:00:01Z",
    });
    expect(validAssistant.turn_id).toBe("789");
  });

  it("rejects SSE envelopes with invalid turn_id, missing terminal fields, or non-null tool usage", () => {
    const golden = loadSseGolden();
    const toolPersistedWithUsagePayload = structuredClone(golden.tool_persisted) as {
      data: Record<string, unknown>;
    };
    toolPersistedWithUsagePayload.data.usage = {
      input_tokens: 1,
      output_tokens: 1,
      total_tokens: 2,
    };

    const streamResetWithZeroTurnIdPayload = structuredClone(
      golden.stream_reset,
    ) as Record<string, unknown>;
    streamResetWithZeroTurnIdPayload.turn_id = "0";

    expect(() =>
      parseIncomingSseEvent({
        eventId: parseRedisStreamId("1-0", "event id"),
        eventType: "agent.message.persisted",
        data: JSON.stringify(toolPersistedWithUsagePayload),
      }),
    ).toThrow(ValidationError);

    expect(() =>
      parseIncomingSseEvent({
        eventId: parseRedisStreamId("2-0", "event id"),
        eventType: "agent.stream.reset",
        data: JSON.stringify(streamResetWithZeroTurnIdPayload),
      }),
    ).toThrow(ValidationError);

    const missingFinishedAt = structuredClone(golden.loop_completed) as {
      data: Record<string, unknown>;
    };
    delete missingFinishedAt.data.finished_at;
    expect(() =>
      parseIncomingSseEvent({
        eventId: parseRedisStreamId("3-0", "event id"),
        eventType: "agent.loop.completed",
        data: JSON.stringify(missingFinishedAt),
      }),
    ).toThrow(ValidationError);

    const missingModelCalls = structuredClone(golden.loop_failed) as {
      data: Record<string, unknown>;
    };
    delete missingModelCalls.data.model_calls;
    expect(() =>
      parseIncomingSseEvent({
        eventId: parseRedisStreamId("4-0", "event id"),
        eventType: "agent.loop.failed",
        data: JSON.stringify(missingModelCalls),
      }),
    ).toThrow(ValidationError);
  });

  it("submits draft and follow-up turns via POST /api/v1/conversations requiring 202", async () => {
    const golden = loadHttpGolden();
    const successTransport = new RecordingHttpTransport([
      { status: 202, body: JSON.stringify(golden.turn_accepted) },
    ]);
    const successClient = new ApiClient(successTransport);
    const result = await successClient.submitConversationTurn({
      conversation_id: "123",
      content: "你好",
      client_message_id: "3f06d2de-bb93-41e5-bf1f-f54a8c9dfbc8",
    });
    expect(result.conversation.id).toBe("123");
    expect(result.turn.id).toBe("789");
    expect(result.turn.user_message.id).toBe("456");
    expect(successTransport.requests[0]?.method).toBe("POST");
    expect(successTransport.requests[0]?.url).toBe("/api/v1/conversations");
    expect(JSON.parse(successTransport.requests[0]?.body ?? "{}")).toEqual({
      conversation_id: "123",
      content: "你好",
      client_message_id: "3f06d2de-bb93-41e5-bf1f-f54a8c9dfbc8",
    });

    const errorTransport = new RecordingHttpTransport([
      { status: 409, body: JSON.stringify(golden.error) },
    ]);
    const errorClient = new ApiClient(errorTransport);
    await expect(
      errorClient.submitConversationTurn({
        conversation_id: "123",
        content: "你好",
        client_message_id: "3f06d2de-bb93-41e5-bf1f-f54a8c9dfbc8",
      }),
    ).rejects.toMatchObject({
      status: 409,
      code: "conversation_agent_busy",
      requestId: "req_01",
    } satisfies Partial<ApiError>);
  });

  it("fetches paginated turns, single turn, and batch turn messages with repeated turn_id params", async () => {
    const golden = loadHttpGolden();
    const firstTurn = (golden.turn_list as { items: unknown[] }).items[0];
    const transport = new RecordingHttpTransport([
      { status: 200, body: JSON.stringify(golden.turn_list) },
      { status: 200, body: JSON.stringify(firstTurn) },
      { status: 200, body: JSON.stringify(golden.turn_messages) },
      {
        status: 200,
        body: JSON.stringify({
          items: "invalid",
          next_cursor: null,
          active_turn_id: null,
        }),
      },
    ]);
    const client = new ApiClient(transport);

    const turns = await client.listTurns("123", { cursor: "cur_1", limit: 20 });
    expect(transport.requests[0]?.method).toBe("GET");
    expect(transport.requests[0]?.url).toBe(
      "/api/v1/conversations/123/turns?cursor=cur_1&limit=20",
    );
    expect(turns.items).toHaveLength(1);
    expect(turns.items[0]?.id).toBe("789");

    const singleTurn = await client.getTurn("123", "789");
    expect(transport.requests[1]?.url).toBe("/api/v1/conversations/123/turns/789");
    expect(singleTurn.id).toBe("789");

    const batchMessages = await client.listTurnMessages("123", ["788", "789"]);
    expect(transport.requests[2]?.url).toBe(
      "/api/v1/conversations/123/messages?turn_id=788&turn_id=789",
    );
    expect(batchMessages.items).toHaveLength(3);

    await expect(client.listTurns("123")).rejects.toMatchObject({
      status: 200,
      code: "invalid_server_response",
    } satisfies Partial<ApiError>);
  });
});
