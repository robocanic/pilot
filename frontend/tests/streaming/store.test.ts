import { beforeEach, describe, expect, it } from "vitest";

import { ApiClient, EventStreamClient } from "@/api";
import {
  ConversationStreamRuntime,
  useConversationStreamStore,
} from "@/stores/conversation-stream";
import {
  StreamSnapshotRepository,
  streamSnapshotKey,
} from "@/stores/snapshot";
import { parseEntityId } from "@/types";

import {
  FakeEventSourceFactory,
  MemorySnapshotStorage,
  RecordingHttpTransport,
  createFakeStoreHarness,
} from "./fakes";
import {
  derivedHarnessEvent,
  goldenDefaultEvent,
  goldenHarnessEvent,
  loadHttpGolden,
} from "./fixtures";

const userId = parseEntityId("1", "user");
const conversationId = parseEntityId("123", "conversation");
const requestMessageId = parseEntityId("456", "request message");
const eventsUrl = "/api/v1/conversations/123/events";

beforeEach(() => {
  createFakeStoreHarness();
});

describe("conversation stream store orchestration", () => {
  it("restores a full snapshot and reconnects after its saved cursor", () => {
    const fixture = createRuntime([]);
    const firstStore = useConversationStreamStore();
    firstStore.start(
      userId,
      conversationId,
      requestMessageId,
      eventsUrl,
      fixture.runtime,
    );
    fixture.factory.latest().dispatch(goldenDefaultEvent("7-0", "text_chunk"));
    firstStore.stop();

    const resumedStore = createFakeStoreHarness().stream;
    resumedStore.resume(
      userId,
      conversationId,
      requestMessageId,
      eventsUrl,
      fixture.runtime,
    );

    expect(fixture.factory.urls.at(-1)).toBe(`${eventsUrl}?after=7-0`);
    expect(resumedStore.stream?.streamingMessages[0]?.content).toBe("完成");
  });

  it("closes and HTTP-reloads on reset without re-saving the cleared snapshot", async () => {
    const golden = loadHttpGolden();
    const fixture = createRuntime([
      { status: 200, body: JSON.stringify(golden.message_list) },
    ]);
    const store = useConversationStreamStore();
    store.start(userId, conversationId, requestMessageId, eventsUrl, fixture.runtime);
    const connection = fixture.factory.latest();
    connection.dispatch(goldenDefaultEvent("1-0", "text_chunk"));
    connection.dispatch(goldenHarnessEvent("2-0", "stream_reset"));
    await flushPromises();

    expect(connection.closed).toBe(true);
    expect(
      fixture.storage.values.has(streamSnapshotKey(userId, conversationId)),
    ).toBe(false);
    expect(fixture.transport.requests).toHaveLength(1);
    expect(fixture.transport.requests[0]?.url).toContain(
      "/api/v1/conversations/123/messages",
    );
  });

  it("reloads exactly once after loop.completed and [DONE], then clears snapshot", async () => {
    const golden = loadHttpGolden();
    const fixture = createRuntime([
      { status: 200, body: JSON.stringify(golden.message_list) },
    ]);
    const store = useConversationStreamStore();
    store.start(userId, conversationId, requestMessageId, eventsUrl, fixture.runtime);
    const connection = fixture.factory.latest();

    connection.dispatch(
      derivedHarnessEvent("1-0", "harness.loop.completed", {
        final_message_id: "457",
      }),
    );
    expect(fixture.transport.requests).toHaveLength(0);
    connection.dispatch(goldenDefaultEvent("2-0", "done"));
    await flushPromises();

    expect(fixture.transport.requests).toHaveLength(1);
    expect(connection.closed).toBe(true);
    expect(
      fixture.storage.values.has(streamSnapshotKey(userId, conversationId)),
    ).toBe(false);
    expect(store.stream?.phase).toBe("completed");
  });
});

function createRuntime(
  responses: readonly Readonly<{ status: number; body: string }>[],
): Readonly<{
  runtime: ConversationStreamRuntime;
  factory: FakeEventSourceFactory;
  storage: MemorySnapshotStorage;
  transport: RecordingHttpTransport;
}> {
  const factory = new FakeEventSourceFactory();
  const storage = new MemorySnapshotStorage();
  const transport = new RecordingHttpTransport(responses);
  return {
    runtime: new ConversationStreamRuntime(
      new ApiClient(transport),
      new EventStreamClient(factory),
      new StreamSnapshotRepository(storage),
    ),
    factory,
    storage,
    transport,
  };
}

async function flushPromises(): Promise<void> {
  await Promise.resolve();
  await Promise.resolve();
}
