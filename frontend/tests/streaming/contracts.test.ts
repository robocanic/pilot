import { describe, expect, it } from "vitest";

import { ApiClient, ApiError } from "@/api";
import {
  parseAgentEventEnvelope,
  parseConversationListResponse,
  parseConversationResponse,
  parseIncomingSseEvent,
  parseMessageListResponse,
  parseMessageResponse,
  parseMessageSubmissionResponse,
  parseRedisStreamId,
  parseTurnListResponse,
  parseTurnResponse,
  parseTurnUsage,
  ValidationError,
} from "@/types";

import { RecordingHttpTransport } from "./fakes";
import { loadHttpGolden, loadSseGolden } from "./fixtures";

describe("frozen HTTP and SSE contracts", () => {
  it("validates shared HTTP golden responses and preserves decimal IDs as strings", () => {
    const golden = loadHttpGolden();
    const conversations = parseConversationListResponse(golden.conversation_list);
    const conversation = parseConversationResponse(golden.conversation_detail);
    const messages = parseMessageListResponse(golden.message_list);
    const accepted = parseMessageSubmissionResponse(golden.message_accepted);
    const turns = parseTurnListResponse(golden.turn_list);

    expect(conversations.items[0]?.id).toBe("123");
    expect(typeof conversations.items[0]?.id).toBe("string");
    expect(conversation.events_url).toBe("/api/v1/conversations/123/events");
    expect(messages.items[0]?.sequence_no).toBe("1");
    expect(messages.items[0]?.turn_id).toBeNull();
    expect(accepted.conversation.agent_status).toBe("running");
    expect(accepted.turn.id).toBe("789");
    expect(accepted.turn.turn_status).toBe("running");
    expect(turns.items[0]?.id).toBe("789");
    expect(turns.total_usage?.total_tokens).toBe(165);
  });

  it("rejects unknown private fields instead of admitting provider_state", () => {
    const golden = loadHttpGolden();
    const messageList = structuredClone(golden.message_list);
    const record = messageList as Record<string, unknown>;
    const items = record.items;
    if (!Array.isArray(items) || typeof items[0] !== "object" || items[0] === null) {
      throw new Error("HTTP golden fixture has an unexpected shape.");
    }
    Object.assign(items[0], { provider_state: { reasoning_content: "secret" } });

    expect(() => parseMessageListResponse(record)).toThrow(ValidationError);
  });

  it("validates every shared agent golden event", () => {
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
    expect(loopCompleted.turn_id).toBe("789");
    expect(loopFailed.type).toBe("agent.loop.failed");
    expect(loopFailed.turn_id).toBe("789");
    expect(streamReset.type).toBe("agent.stream.reset");
    expect(streamReset.turn_id).toBe("789");
  });

  it("parses TurnListResponse and MessageSubmissionResponse with turn_id and usage", () => {
    const golden = loadHttpGolden();
    const turns = parseTurnListResponse(golden.turn_list);
    expect(turns.items[0]?.usage).toEqual({
      input_tokens: 120,
      output_tokens: 45,
      total_tokens: 165,
    });
    expect(turns.total_usage?.total_tokens).toBe(165);
    expect(turns.items[0]?.turn_no).toBe("1");
    expect(turns.items[0]?.is_active).toBe(true);
    expect(turns.items[0]?.model_calls).toBe(2);
    expect(turns.items[0]?.tool_calls).toBe(1);

    const nullTotalTurns = parseTurnListResponse({ items: [], total_usage: null });
    expect(nullTotalTurns).toEqual({ items: [], total_usage: null });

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

    const accepted = structuredClone(golden.message_accepted) as Record<string, unknown>;
    const turnWithZeroAttempt = structuredClone(accepted.turn) as Record<string, unknown>;
    turnWithZeroAttempt.attempt_no = 0;
    expect(() => parseTurnResponse(turnWithZeroAttempt)).toThrow(ValidationError);

    const turnWithNegativeCalls = structuredClone(accepted.turn) as Record<string, unknown>;
    turnWithNegativeCalls.model_calls = -1;
    expect(() => parseTurnResponse(turnWithNegativeCalls)).toThrow(ValidationError);

    const turnWithInvalidActive = structuredClone(accepted.turn) as Record<string, unknown>;
    turnWithInvalidActive.is_active = "true";
    expect(() => parseTurnResponse(turnWithInvalidActive)).toThrow(ValidationError);

    const failedTurn = parseTurnResponse({
      id: "790",
      conversation_id: "123",
      turn_no: "2",
      parent_turn_id: "789",
      request_message_id: "456",
      attempt_no: 2,
      is_active: false,
      turn_status: "failed",
      final_message_id: null,
      provider: "openai_chat_completions",
      model: "scripted-test-model",
      model_calls: 1,
      tool_calls: 0,
      usage: null,
      error: { code: "agent_execution_failed", message: "Agent execution failed." },
      started_at: "2026-07-25T12:01:00Z",
      first_token_at: null,
      finished_at: "2026-07-25T12:01:05Z",
    });
    expect(failedTurn.turn_status).toBe("failed");
    expect(failedTurn.parent_turn_id).toBe("789");
    expect(failedTurn.is_active).toBe(false);
    expect(failedTurn.error).toEqual({
      code: "agent_execution_failed",
      message: "Agent execution failed.",
    });

    const mismatchedConversation = structuredClone(golden.message_accepted) as {
      conversation: Record<string, unknown>;
      user_message: Record<string, unknown>;
      turn: Record<string, unknown>;
    };
    mismatchedConversation.turn.conversation_id = "999";
    expect(() => parseMessageSubmissionResponse(mismatchedConversation)).toThrow(
      ValidationError,
    );

    const mismatchedRequestMessage = structuredClone(golden.message_accepted) as {
      conversation: Record<string, unknown>;
      user_message: Record<string, unknown>;
      turn: Record<string, unknown>;
    };
    mismatchedRequestMessage.turn.request_message_id = "999";
    expect(() => parseMessageSubmissionResponse(mismatchedRequestMessage)).toThrow(
      ValidationError,
    );

    const messageListRecord = golden.message_list as { items: unknown[] };
    const firstMessage = messageListRecord.items[0];
    if (typeof firstMessage !== "object" || firstMessage === null) {
      throw new Error("HTTP golden message_list.items[0] is missing.");
    }
    const userWithTurnId = structuredClone(firstMessage) as Record<string, unknown>;
    userWithTurnId.turn_id = "789";
    expect(() => parseMessageResponse(userWithTurnId)).toThrow(ValidationError);

    expect(() =>
      parseMessageResponse({
        id: "457",
        conversation_id: "123",
        sequence_no: "2",
        role: "assistant",
        content: "hello",
        tool_calls: null,
        tool_call_id: null,
        request_message_id: "456",
        turn_id: null,
        created_at: "2026-07-25T12:00:01Z",
      }),
    ).toThrow(ValidationError);

    expect(() =>
      parseMessageResponse({
        id: "458",
        conversation_id: "123",
        sequence_no: "3",
        role: "tool",
        content: '{"ok":true}',
        tool_calls: null,
        tool_call_id: "call_1",
        request_message_id: "456",
        turn_id: null,
        created_at: "2026-07-25T12:00:02Z",
      }),
    ).toThrow(ValidationError);

    const validAssistant = parseMessageResponse({
      id: "457",
      conversation_id: "123",
      sequence_no: "2",
      role: "assistant",
      content: "hello",
      tool_calls: null,
      tool_call_id: null,
      request_message_id: "456",
      turn_id: "789",
      created_at: "2026-07-25T12:00:01Z",
    });
    expect(validAssistant.turn_id).toBe("789");
  });

  it("rejects SSE envelopes with invalid turn_id or non-null tool usage", () => {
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

    const assistantNullUsagePayload = structuredClone(golden.assistant_persisted) as {
      data: Record<string, unknown>;
    };
    assistantNullUsagePayload.data.usage = null;
    const parsedAssistant = parseIncomingSseEvent({
      eventId: parseRedisStreamId("3-0", "event id"),
      eventType: "agent.message.persisted",
      data: JSON.stringify(assistantNullUsagePayload),
    });
    expect(parsedAssistant.kind).toBe("agent");
    if (
      parsedAssistant.kind === "agent" &&
      parsedAssistant.data.type === "agent.message.persisted"
    ) {
      expect(parsedAssistant.data.data.usage).toBeNull();
    }

    const badLoopCompleted = structuredClone(golden.loop_completed) as {
      data: Record<string, unknown>;
    };
    badLoopCompleted.data.usage = {
      input_tokens: -5,
      output_tokens: 1,
      total_tokens: 1,
    };
    expect(() =>
      parseIncomingSseEvent({
        eventId: parseRedisStreamId("4-0", "event id"),
        eventType: "agent.loop.completed",
        data: JSON.stringify(badLoopCompleted),
      }),
    ).toThrow(ValidationError);

    const badLoopFailed = structuredClone(golden.loop_failed) as {
      data: Record<string, unknown>;
    };
    badLoopFailed.data.usage = {
      input_tokens: 1,
      output_tokens: 1,
      total_tokens: 2,
      extra: 0,
    };
    expect(() =>
      parseIncomingSseEvent({
        eventId: parseRedisStreamId("5-0", "event id"),
        eventType: "agent.loop.failed",
        data: JSON.stringify(badLoopFailed),
      }),
    ).toThrow(ValidationError);

    const badMessageTurnId = structuredClone(golden.assistant_persisted) as {
      data: { message: Record<string, unknown> };
    };
    badMessageTurnId.data.message.turn_id = "0";
    expect(() =>
      parseIncomingSseEvent({
        eventId: parseRedisStreamId("6-0", "event id"),
        eventType: "agent.message.persisted",
        data: JSON.stringify(badMessageTurnId),
      }),
    ).toThrow(ValidationError);
  });

  it("maps typed HTTP errors and requires 202 for message submission", async () => {
    const golden = loadHttpGolden();
    const successTransport = new RecordingHttpTransport([
      { status: 202, body: JSON.stringify(golden.message_accepted) },
    ]);
    const successClient = new ApiClient(successTransport);
    const result = await successClient.submitMessage("123", {
      content: "你好",
      client_message_id: "3f06d2de-bb93-41e5-bf1f-f54a8c9dfbc8",
    });
    expect(result.user_message.id).toBe("456");
    expect(result.turn.id).toBe("789");
    expect(successTransport.requests[0]?.url).toBe(
      "/api/v1/conversations/123/messages",
    );

    const errorTransport = new RecordingHttpTransport([
      { status: 409, body: JSON.stringify(golden.error) },
    ]);
    const errorClient = new ApiClient(errorTransport);
    await expect(
      errorClient.submitMessage("123", {
        content: "你好",
        client_message_id: "3f06d2de-bb93-41e5-bf1f-f54a8c9dfbc8",
      }),
    ).rejects.toMatchObject({
      status: 409,
      code: "conversation_agent_busy",
      requestId: "req_01",
    } satisfies Partial<ApiError>);
  });

  it("fetches TurnListResponse via ApiClient.listTurns", async () => {
    const golden = loadHttpGolden();
    const transport = new RecordingHttpTransport([
      { status: 200, body: JSON.stringify(golden.turn_list) },
      { status: 200, body: JSON.stringify({ items: "invalid", total_usage: null }) },
    ]);
    const client = new ApiClient(transport);
    const turns = await client.listTurns("123");

    expect(transport.requests[0]?.method).toBe("GET");
    expect(transport.requests[0]?.url).toBe("/api/v1/conversations/123/turns");
    expect(turns.items).toHaveLength(1);
    expect(turns.items[0]?.id).toBe("789");
    expect(turns.total_usage).toEqual({
      input_tokens: 120,
      output_tokens: 45,
      total_tokens: 165,
    });

    await expect(client.listTurns("123")).rejects.toMatchObject({
      status: 200,
      code: "invalid_server_response",
    } satisfies Partial<ApiError>);
  });
});
