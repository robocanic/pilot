import { beforeEach, describe, expect, it, vi } from "vitest";

import { ApiClient, EventStreamClient } from "@/api";
import { useConversationStreaming } from "@/composables";
import {
  ConversationStreamRuntime,
  useConversationStore,
  useConversationStreamStore,
  useMessageStore,
  useSessionStore,
  useTurnStore,
} from "@/stores";
import {
  StreamSnapshotRepository,
  streamSnapshotKey,
} from "@/stores/snapshot";
import {
  parseConversationResponse,
  parseEntityId,
  parseTurnResponse,
} from "@/types";

import {
  FakeEventSourceFactory,
  MemorySnapshotStorage,
  RecordingHttpTransport,
  createFakeStoreHarness,
} from "./fakes";
import {
  derivedAgentEvent,
  goldenDefaultEvent,
  goldenAgentEvent,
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
      parseEntityId("789", "turn"),
    );
    fixture.factory.latest().dispatch(goldenDefaultEvent("7-0", "text_chunk"));
    fixture.factory.latest().dispatch(goldenAgentEvent("8-0", "assistant_persisted"));
    firstStore.stop();

    const resumedHarness = createFakeStoreHarness();
    resumedHarness.stream.resume(
      userId,
      conversationId,
      requestMessageId,
      eventsUrl,
      fixture.runtime,
      parseEntityId("789", "turn"),
    );

    expect(fixture.factory.urls.at(-1)).toBe(`${eventsUrl}?after=8-0`);
    expect(resumedHarness.stream.stream?.turnId).toBe("789");
    expect(resumedHarness.stream.stream?.usage).toEqual({
      input_tokens: 120,
      output_tokens: 45,
      total_tokens: 165,
    });
    expect(resumedHarness.turns.totalUsageForConversation(conversationId)).toEqual({
      input_tokens: 120,
      output_tokens: 45,
      total_tokens: 165,
    });
  });

  it("closes and HTTP-reloads on reset without re-saving the cleared snapshot", async () => {
    const golden = loadHttpGolden();
    const fixture = createRuntime([
      { status: 200, body: JSON.stringify(golden.message_list) },
      { status: 200, body: JSON.stringify(golden.conversation_detail) },
      { status: 200, body: JSON.stringify(golden.turn_list) },
    ]);
    const store = useConversationStreamStore();
    store.start(userId, conversationId, requestMessageId, eventsUrl, fixture.runtime);
    const connection = fixture.factory.latest();
    connection.dispatch(goldenDefaultEvent("1-0", "text_chunk"));
    connection.dispatch(goldenAgentEvent("2-0", "stream_reset"));
    await flushPromises();

    expect(connection.closed).toBe(true);
    expect(
      fixture.storage.values.has(streamSnapshotKey(userId, conversationId)),
    ).toBe(false);
    expect(fixture.transport.requests.map((req) => req.url)).toEqual([
      "/api/v1/conversations/123/messages?limit=100",
      "/api/v1/conversations/123",
      "/api/v1/conversations/123/turns",
    ]);
  });

  it("refreshes conversation state on STREAM_RESET and corrupt_event so composer unlocks", async () => {
    const golden = loadHttpGolden();
    const runningConversation = {
      ...parseConversationResponse(golden.conversation_detail),
      agent_status: "running" as const,
    };
    const conversations = useConversationStore();
    const turns = useTurnStore();
    conversations.current = runningConversation;
    conversations.items = [runningConversation];

    const resetFixture = createRuntime([
      { status: 200, body: JSON.stringify(golden.message_list) },
      { status: 200, body: JSON.stringify(golden.conversation_detail) },
      { status: 200, body: JSON.stringify(golden.turn_list) },
    ]);
    const store = useConversationStreamStore();
    store.start(
      userId,
      conversationId,
      requestMessageId,
      eventsUrl,
      resetFixture.runtime,
      parseEntityId("789", "turn"),
    );
    expect(conversations.inputEnabled && store.inputEnabled).toBe(false);

    resetFixture.factory.latest().dispatch(goldenAgentEvent("2-0", "stream_reset"));
    await flushPromises();

    expect(conversations.current?.agent_status).toBe("idle");
    expect(conversations.inputEnabled && store.inputEnabled).toBe(true);
    expect(turns.totalUsageForConversation(conversationId)).toEqual({
      input_tokens: 120,
      output_tokens: 45,
      total_tokens: 165,
    });

    // Now verify corrupt_event also refreshes conversation & turns to unlock composer
    conversations.current = runningConversation;
    conversations.items = [runningConversation];
    turns.clearAll();
    const corruptFixture = createRuntime([
      { status: 200, body: JSON.stringify(golden.message_list) },
      { status: 200, body: JSON.stringify(golden.conversation_detail) },
      { status: 200, body: JSON.stringify(golden.turn_list) },
    ]);
    store.start(
      userId,
      conversationId,
      requestMessageId,
      eventsUrl,
      corruptFixture.runtime,
      parseEntityId("789", "turn"),
    );
    expect(conversations.inputEnabled && store.inputEnabled).toBe(false);

    corruptFixture.factory.latest().dispatch({
      eventId: goldenDefaultEvent("3-0", "text_chunk").eventId,
      eventType: "message",
      data: "{not valid json",
    });
    await flushPromises();

    expect(store.stream?.phase).toBe("reset");
    expect(store.stream?.error?.code).toBe("corrupt_event");
    expect(conversations.current?.agent_status).toBe("idle");
    expect(conversations.inputEnabled && store.inputEnabled).toBe(true);
    expect(turns.totalUsageForConversation(conversationId)).toEqual({
      input_tokens: 120,
      output_tokens: 45,
      total_tokens: 165,
    });
  });

  it("reloads exactly once after loop.completed and [DONE], then clears snapshot", async () => {
    const golden = loadHttpGolden();
    const fixture = createRuntime([
      { status: 200, body: JSON.stringify(golden.message_list) },
      { status: 200, body: JSON.stringify(golden.turn_list) },
    ]);
    const store = useConversationStreamStore();
    store.start(userId, conversationId, requestMessageId, eventsUrl, fixture.runtime);
    const connection = fixture.factory.latest();

    connection.dispatch(
      derivedAgentEvent("1-0", "agent.loop.completed", {
        final_message_id: "457",
        usage: null,
      }),
    );
    expect(fixture.transport.requests).toHaveLength(0);
    connection.dispatch(goldenDefaultEvent("2-0", "done"));
    await flushPromises();

    expect(fixture.transport.requests.map((req) => req.url)).toEqual([
      "/api/v1/conversations/123/messages?limit=100",
      "/api/v1/conversations/123/turns",
    ]);
    expect(connection.closed).toBe(true);
    expect(
      fixture.storage.values.has(streamSnapshotKey(userId, conversationId)),
    ).toBe(false);
    expect(store.stream?.phase).toBe("completed");
  });

  it("tracks live turn usage on submitMessage and streaming, then syncs DB totals", async () => {
    const golden = loadHttpGolden();
    const fixture = createRuntime([
      { status: 202, body: JSON.stringify(golden.message_accepted) },
      { status: 200, body: JSON.stringify(golden.message_list) },
      { status: 200, body: JSON.stringify(golden.turn_list) },
    ]);
    const store = useConversationStreamStore();
    const turns = useTurnStore();

    await store.submitMessage(
      userId,
      conversationId,
      "你好",
      "client-msg-1",
      fixture.runtime,
    );

    expect(store.stream?.turnId).toBe("789");
    expect(turns.totalUsageForConversation(conversationId)).toBeNull();
    expect(turns.usageByRequestMessageId(conversationId)).toEqual({});

    const connection = fixture.factory.latest();
    connection.dispatch(goldenAgentEvent("1-0", "assistant_persisted"));
    expect(turns.usageByRequestMessageId(conversationId)).toEqual({
      "456": { input_tokens: 120, output_tokens: 45, total_tokens: 165 },
    });
    expect(turns.totalUsageForConversation(conversationId)).toEqual({
      input_tokens: 120,
      output_tokens: 45,
      total_tokens: 165,
    });

    connection.dispatch(
      derivedAgentEvent("2-0", "agent.loop.completed", {
        final_message_id: "459",
        usage: { input_tokens: 150, output_tokens: 60, total_tokens: 210 },
      }),
    );
    expect(turns.totalUsageForConversation(conversationId)).toEqual({
      input_tokens: 150,
      output_tokens: 60,
      total_tokens: 210,
    });

    connection.dispatch(goldenDefaultEvent("3-0", "done"));
    await flushPromises();

    // Synced back to authoritative DB turn_list usage
    expect(turns.totalUsageForConversation(conversationId)).toEqual({
      input_tokens: 120,
      output_tokens: 45,
      total_tokens: 165,
    });
  });

  it("aggregates active turn usage without fabricating zeros or counting inactive turns", () => {
    const golden = loadHttpGolden();
    const baseTurn = parseTurnResponse(
      (golden.turn_list as { items: unknown[] }).items[0],
    );
    const turns = useTurnStore();

    expect(turns.totalUsageForConversation(conversationId)).toBeNull();

    turns.upsertTurn({ ...baseTurn, id: "700", usage: null });
    expect(turns.usageByRequestMessageId(conversationId)).toEqual({});
    expect(turns.totalUsageForConversation(conversationId)).toBeNull();

    turns.upsertTurn({
      ...baseTurn,
      id: "701",
      request_message_id: "400",
      is_active: false,
      usage: { input_tokens: 999, output_tokens: 999, total_tokens: 1998 },
    });
    expect(turns.totalUsageForConversation(conversationId)).toBeNull();

    turns.upsertTurn({
      ...baseTurn,
      id: "702",
      turn_no: "1",
      request_message_id: "401",
      is_active: true,
      usage: { input_tokens: 100, output_tokens: 40, total_tokens: 140 },
    });
    turns.upsertTurn({
      ...baseTurn,
      id: "703",
      turn_no: "2",
      request_message_id: "402",
      is_active: true,
      usage: null,
    });
    turns.updateUsage(conversationId, "402", {
      input_tokens: 20,
      output_tokens: 10,
      total_tokens: 30,
    });

    expect(turns.usageByRequestMessageId(conversationId)).toEqual({
      "401": { input_tokens: 100, output_tokens: 40, total_tokens: 140 },
      "402": { input_tokens: 20, output_tokens: 10, total_tokens: 30 },
    });
    expect(turns.totalUsageForConversation(conversationId)).toEqual({
      input_tokens: 120,
      output_tokens: 50,
      total_tokens: 170,
    });

    turns.clearConversation(conversationId);
    expect(turns.totalUsageForConversation(conversationId)).toBeNull();
  });

  it("loads messages and turns in selectConversation and passes active turnId to resume", async () => {
    const golden = loadHttpGolden();
    const runningConversation = {
      ...parseConversationResponse(golden.conversation_detail),
      agent_status: "running" as const,
    };
    const runningTurn = {
      ...parseTurnResponse((golden.turn_list as { items: unknown[] }).items[0]),
      turn_status: "running" as const,
      usage: null,
    };
    const session = useSessionStore();
    session.user = {
      id: userId,
      email: "dev@example.com",
      display_name: "Dev",
      role: "user",
    };
    const conversations = useConversationStore();
    const messages = useMessageStore();
    const turns = useTurnStore();
    const stream = useConversationStreamStore();

    vi.spyOn(conversations, "select").mockResolvedValue(runningConversation);
    vi.spyOn(messages, "loadAll").mockImplementation(async () => {
      messages.byConversation[conversationId] = [
        {
          id: requestMessageId,
          conversation_id: conversationId,
          sequence_no: "1",
          role: "user",
          content: "你好",
          tool_calls: null,
          tool_call_id: null,
          request_message_id: null,
          created_at: "2026-07-25T12:00:00Z",
        },
      ];
    });
    const loadTurns = vi
      .spyOn(turns, "loadForConversation")
      .mockImplementation(async () => {
        turns.upsertTurn(runningTurn);
      });
    const resume = vi.spyOn(stream, "resume").mockImplementation(() => undefined);

    const facade = useConversationStreaming();
    await facade.selectConversation(conversationId);

    expect(loadTurns).toHaveBeenCalledWith(conversationId);
    expect(resume).toHaveBeenCalledWith(
      userId,
      conversationId,
      requestMessageId,
      runningConversation.events_url,
      expect.anything(),
      "789",
    );
  });

  it("does not overwrite current conversation when switching away while reset refresh is in flight", async () => {
    const golden = loadHttpGolden();
    const conversationA = {
      ...parseConversationResponse(golden.conversation_detail),
      agent_status: "running" as const,
    };
    const conversationAIdle = {
      ...conversationA,
      agent_status: "idle" as const,
    };
    const conversationB = {
      ...conversationAIdle,
      id: parseEntityId("124", "conversation B"),
      title: "Conversation B",
      events_url: "/api/v1/conversations/124/events",
    };

    const conversations = useConversationStore();
    conversations.current = conversationA;
    conversations.items = [conversationA, conversationB];

    const pendingRefreshA = deferred<typeof conversationAIdle>();
    const fixture = createRuntime([
      { status: 200, body: JSON.stringify(golden.message_list) },
      { status: 200, body: JSON.stringify(golden.turn_list) },
    ]);
    vi.spyOn(fixture.runtime.api, "getConversation").mockImplementation(
      () => pendingRefreshA.promise,
    );

    const store = useConversationStreamStore();
    store.start(
      userId,
      conversationA.id,
      requestMessageId,
      eventsUrl,
      fixture.runtime,
      parseEntityId("789", "turn"),
    );
    fixture.factory.latest().dispatch(goldenAgentEvent("2-0", "stream_reset"));

    // User switches to Conversation B before A's refresh resolves.
    conversations.current = conversationB;
    pendingRefreshA.resolve(conversationAIdle);
    await flushPromises();

    expect(conversations.current?.id).toBe(conversationB.id);
    expect(
      conversations.items.find((item) => item.id === conversationA.id)?.agent_status,
    ).toBe("idle");

    // User switches to a new draft (current === null) while A's refresh is in flight.
    conversations.current = conversationA;
    const pendingDraftRefresh = deferred<typeof conversationAIdle>();
    vi.spyOn(fixture.runtime.api, "getConversation").mockImplementation(
      () => pendingDraftRefresh.promise,
    );
    const refreshPromise = conversations.refresh(
      conversationA.id,
      fixture.runtime.api,
    );
    conversations.clearCurrent();
    pendingDraftRefresh.resolve(conversationAIdle);
    await refreshPromise;

    expect(conversations.current).toBeNull();
    expect(
      conversations.items.find((item) => item.id === conversationA.id)?.agent_status,
    ).toBe("idle");
  });
});

function deferred<Value>(): Readonly<{
  promise: Promise<Value>;
  resolve: (value: Value) => void;
}> {
  let resolveValue: (value: Value) => void = () => {
    throw new Error("Deferred promise was resolved before initialization.");
  };
  const promise = new Promise<Value>((resolve) => {
    resolveValue = resolve;
  });
  return {
    promise,
    resolve: resolveValue,
  };
}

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
  await new Promise<void>((resolve) => {
    setTimeout(resolve, 0);
  });
}
