import { describe, expect, it } from "vitest";

import {
  INITIAL_REDIS_STREAM_ID,
  parseEntityId,
  parseIncomingSseEvent,
} from "@/types";
import {
  createConversationStreamState,
  reduceStreamEvent,
} from "@/stores/stream-reducer";
import {
  StreamSnapshotRepository,
  streamSnapshotKey,
} from "@/stores/snapshot";

import { MemorySnapshotStorage } from "./fakes";
import { goldenAgentEvent, goldenDefaultEvent } from "./fixtures";

describe("versioned stream snapshots", () => {
  it("stores the cursor together with complete aggregate state", () => {
    const storage = new MemorySnapshotStorage();
    const repository = new StreamSnapshotRepository(storage);
    const userId = parseEntityId("1", "user");
    const conversationId = parseEntityId("123", "conversation");
    const requestId = parseEntityId("456", "request");
    const turnId = parseEntityId("789", "turn");
    let state = reduceStreamEvent(
      createConversationStreamState(
        conversationId,
        requestId,
        INITIAL_REDIS_STREAM_ID,
        turnId,
      ),
      parseIncomingSseEvent(goldenDefaultEvent("8-0", "text_chunk")),
    ).state;
    state = reduceStreamEvent(
      state,
      parseIncomingSseEvent(goldenAgentEvent("9-0", "assistant_persisted")),
    ).state;
    repository.save(userId, state);

    const raw = storage.values.get(streamSnapshotKey(userId, conversationId));
    expect(raw).toContain('"last_event_id":"9-0"');
    expect(raw).toContain('"turn_id":"789"');
    expect(raw).toContain('"usage":{"input_tokens":120,"output_tokens":45,"total_tokens":165}');
    expect(raw).toContain('"streaming_messages"');
    expect(raw).not.toContain("provider_state");
    expect(repository.restore(userId, conversationId, requestId)).toEqual(state);
  });

  it("discards corrupt, wrong-version, and request-mismatched snapshots", () => {
    const storage = new MemorySnapshotStorage();
    const repository = new StreamSnapshotRepository(storage);
    const userId = parseEntityId("1", "user");
    const conversationId = parseEntityId("123", "conversation");
    const requestId = parseEntityId("456", "request");
    const key = streamSnapshotKey(userId, conversationId);

    storage.values.set(key, '{"schema_version":2}');
    expect(repository.restore(userId, conversationId, requestId)).toBeNull();

    const state = createConversationStreamState(
      conversationId,
      requestId,
      INITIAL_REDIS_STREAM_ID,
    );
    repository.save(userId, state);
    expect(
      repository.restore(
        userId,
        conversationId,
        parseEntityId("999", "different request"),
      ),
    ).toBeNull();
    expect(storage.values.has(key)).toBe(false);
  });

  it("discards legacy sessionStorage snapshots missing turnId/usage cleanly", () => {
    const storage = new MemorySnapshotStorage();
    const repository = new StreamSnapshotRepository(storage);
    const userId = parseEntityId("1", "user");
    const conversationId = parseEntityId("123", "conversation");
    const requestId = parseEntityId("456", "request");
    const key = streamSnapshotKey(userId, conversationId);

    storage.values.set(
      key,
      JSON.stringify({
        schema_version: 1,
        conversation_id: conversationId,
        request_message_id: requestId,
        last_event_id: "1-0",
        seen_event_ids: ["1-0"],
        streaming_messages: [],
        tools: [],
        phase: "running",
        error: null,
        loop_completed: false,
        received_done: false,
      }),
    );

    expect(repository.restore(userId, conversationId, requestId)).toBeNull();
    expect(storage.values.has(key)).toBe(false);

    storage.values.set(
      key,
      JSON.stringify({
        schema_version: 1,
        conversation_id: conversationId,
        request_message_id: requestId,
        turn_id: "789",
        last_event_id: "1-0",
        seen_event_ids: ["1-0"],
        streaming_messages: [],
        tools: [],
        usage: { input_tokens: -1, output_tokens: 0, total_tokens: 0 },
        phase: "running",
        error: null,
        loop_completed: false,
        received_done: false,
      }),
    );

    expect(repository.restore(userId, conversationId, requestId)).toBeNull();
    expect(storage.values.has(key)).toBe(false);
  });
});
