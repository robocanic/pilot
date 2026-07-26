import { describe, expect, it } from "vitest";

import { ApiClient, ApiError } from "@/api";
import {
  parseConversationListResponse,
  parseConversationResponse,
  parseHarnessEventEnvelope,
  parseMessageListResponse,
  parseMessageSubmissionResponse,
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

    expect(conversations.items[0]?.id).toBe("123");
    expect(typeof conversations.items[0]?.id).toBe("string");
    expect(conversation.events_url).toBe("/api/v1/conversations/123/events");
    expect(messages.items[0]?.sequence_no).toBe("1");
    expect(accepted.conversation.agent_status).toBe("running");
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

  it("validates every shared harness golden event", () => {
    const golden = loadSseGolden();
    expect(parseHarnessEventEnvelope(golden.assistant_persisted).type).toBe(
      "harness.message.persisted",
    );
    expect(parseHarnessEventEnvelope(golden.tool_persisted).type).toBe(
      "harness.message.persisted",
    );
    expect(parseHarnessEventEnvelope(golden.stream_reset).type).toBe(
      "harness.stream.reset",
    );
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
});
