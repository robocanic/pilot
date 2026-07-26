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
import { goldenDefaultEvent } from "./fixtures";

describe("versioned stream snapshots", () => {
  it("stores the cursor together with complete aggregate state", () => {
    const storage = new MemorySnapshotStorage();
    const repository = new StreamSnapshotRepository(storage);
    const userId = parseEntityId("1", "user");
    const conversationId = parseEntityId("123", "conversation");
    const requestId = parseEntityId("456", "request");
    const state = reduceStreamEvent(
      createConversationStreamState(
        conversationId,
        requestId,
        INITIAL_REDIS_STREAM_ID,
      ),
      parseIncomingSseEvent(goldenDefaultEvent("8-0", "text_chunk")),
    ).state;
    repository.save(userId, state);

    const raw = storage.values.get(streamSnapshotKey(userId, conversationId));
    expect(raw).toContain('"last_event_id":"8-0"');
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
});
