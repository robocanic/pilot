import { beforeEach, describe, expect, it, vi } from "vitest";

import { ApiClient, EventStreamClient } from "@/api";
import { useConversationStreaming } from "@/composables";
import {
  ConversationStreamRuntime,
  useConversationStore,
  useConversationStreamStore,
  useSessionStore,
  useTurnStore,
} from "@/stores";
import {
  parseConversationResponse,
  parseEntityId,
  parseTurnListResponse,
  parseTurnMessagesResponse,
  parseTurnResponse,
  parseTurnSubmissionResponse,
  type TurnListResponse,
  type TurnMessagesResponse,
  type TurnResponse,
  type TurnStepMessageResponse,
} from "@/types";

import {
  createFakeStoreHarness,
  FakeEventSourceFactory,
  RecordingHttpTransport,
} from "./fakes";
import {
  derivedAgentEvent,
  goldenAgentEvent,
  goldenDefaultEvent,
  loadHttpGolden,
} from "./fixtures";

const userId = parseEntityId("1", "user");
const conversationId = parseEntityId("123", "conversation");
const turnId = parseEntityId("789", "turn");
const eventsUrl = "/api/v1/conversations/123/turns/789/events";

beforeEach(() => {
  createFakeStoreHarness();
});

describe("Turn-First store & stream orchestration", () => {
  it("writes turns immediately on loadLatest and issues 1 batch listTurnMessages; loadOlder prepends and hydrates older IDs only", async () => {
    const golden = loadHttpGolden();
    const baseTurn = parseTurnResponse(
      (golden.turn_list as { items: unknown[] }).items[0],
    );
    const baseFinalMessage = baseTurn.final_message;
    if (baseFinalMessage === null) {
      throw new Error("HTTP golden turn_list.items[0].final_message is missing.");
    }
    const turn2Final = {
      ...baseFinalMessage,
      id: "403",
      turn_id: "702",
      sequence_no: "4",
      content: "Second answer",
    };
    const turn1Final = {
      ...baseFinalMessage,
      id: "401",
      turn_id: "701",
      sequence_no: "2",
      content: "First answer",
    };
    const turn2: TurnResponse = {
      ...baseTurn,
      id: "702",
      turn_no: "2",
      parent_turn_id: "701",
      request_message_id: "402",
      events_url: "/api/v1/conversations/123/turns/702/events",
      user_message: { ...baseTurn.user_message, id: "402", sequence_no: "3", content: "Second" },
      final_message: turn2Final,
      final_message_id: "403",
    };
    const turn1: TurnResponse = {
      ...baseTurn,
      id: "701",
      turn_no: "1",
      parent_turn_id: null,
      request_message_id: "400",
      events_url: "/api/v1/conversations/123/turns/701/events",
      user_message: { ...baseTurn.user_message, id: "400", sequence_no: "1", content: "First" },
      final_message: turn1Final,
      final_message_id: "401",
    };

    const transport = new RecordingHttpTransport([
      {
        status: 200,
        body: JSON.stringify({
          items: [turn2],
          next_cursor: "cursor_before_2",
          active_turn_id: null,
        } satisfies TurnListResponse),
      },
      {
        status: 200,
        body: JSON.stringify({
          items: [turn2Final],
        } satisfies TurnMessagesResponse),
      },
      {
        status: 200,
        body: JSON.stringify({
          items: [turn1],
          next_cursor: null,
          active_turn_id: null,
        } satisfies TurnListResponse),
      },
      {
        status: 200,
        body: JSON.stringify({
          items: [turn1Final],
        } satisfies TurnMessagesResponse),
      },
    ]);
    const api = new ApiClient(transport);
    const turns = useTurnStore();

    await turns.loadLatest(conversationId, api);
    await flushPromises();

    expect(turns.forConversation(conversationId).map((t) => t.id)).toEqual(["702"]);
    expect(turns.forConversation(conversationId)[0]?.messagesLoaded).toBe(true);
    expect(turns.forConversation(conversationId)[0]?.messages.map((m) => m.id)).toEqual([
      "403",
    ]);
    expect(turns.hasMoreForConversation(conversationId)).toBe(true);

    await turns.loadOlder(conversationId, api);
    await flushPromises();

    expect(turns.forConversation(conversationId).map((t) => t.id)).toEqual([
      "701",
      "702",
    ]);
    expect(turns.forConversation(conversationId)[0]?.messagesLoaded).toBe(true);
    expect(turns.hasMoreForConversation(conversationId)).toBe(false);
    expect(transport.requests.map((req) => req.url)).toEqual([
      "/api/v1/conversations/123/turns",
      "/api/v1/conversations/123/messages?turn_id=702",
      "/api/v1/conversations/123/turns?cursor=cursor_before_2",
      "/api/v1/conversations/123/messages?turn_id=701",
    ]);
  });

  it("ignores stale batch listTurnMessages after switching conversations and merges concurrent SSE steps by message.id", async () => {
    const golden = loadHttpGolden();
    const baseTurn = parseTurnResponse(
      (golden.turn_list as { items: unknown[] }).items[0],
    );
    const convA = parseEntityId("123", "conv A");
    const convB = parseEntityId("124", "conv B");
    const turnA: TurnResponse = { ...baseTurn, id: "789", conversation_id: convA };
    const turnB: TurnResponse = {
      ...baseTurn,
      id: "890",
      conversation_id: convB,
      events_url: "/api/v1/conversations/124/turns/890/events",
      final_message: null,
      final_message_id: null,
      turn_status: "running",
    };

    const batchA = deferred<TurnMessagesResponse>();
    const batchB = deferred<TurnMessagesResponse>();
    const api = new ApiClient(new RecordingHttpTransport([]));
    vi.spyOn(api, "listTurns").mockImplementation(async (cid) => ({
      items: [cid === convA ? turnA : turnB],
      next_cursor: null,
      active_turn_id: cid === convB ? turnB.id : null,
    }));
    vi.spyOn(api, "listTurnMessages").mockImplementation((cid) =>
      cid === convA ? batchA.promise : batchB.promise,
    );

    const turns = useTurnStore();

    // Load A (batch A stays in flight), then rapidly switch to B
    await turns.loadLatest(convA, api);
    expect(turns.forConversation(convA)[0]?.messagesLoaded).toBe(false);

    await turns.loadLatest(convB, api);
    expect(turns.forConversation(convB)[0]?.messagesLoaded).toBe(false);

    // While batch B is in flight, SSE persists a newer step message for turn B
    const streamedStep: TurnStepMessageResponse = {
      id: "902",
      turn_id: turnB.id,
      sequence_no: "3",
      role: "assistant",
      content: "streamed reply",
      tool_calls: null,
      tool_call_id: null,
      created_at: "2026-07-25T12:00:05Z",
    };
    turns.appendStepMessage(convB, turnB.id, streamedStep);

    // Stale batch A resolves after switching to B: must be ignored
    batchA.resolve(parseTurnMessagesResponse(golden.turn_messages));
    await flushPromises();
    expect(turns.forConversation(convA)[0]?.messagesLoaded).toBe(false);
    expect(turns.forConversation(convA)[0]?.messages).toEqual([]);

    // Batch B resolves with an earlier step message: must merge with streamedStep without losing it
    const olderStep: TurnStepMessageResponse = {
      id: "901",
      turn_id: turnB.id,
      sequence_no: "2",
      role: "assistant",
      content: "thinking",
      tool_calls: null,
      tool_call_id: null,
      created_at: "2026-07-25T12:00:02Z",
    };
    batchB.resolve({ items: [olderStep] });
    await flushPromises();

    expect(turns.forConversation(convB)[0]?.messagesLoaded).toBe(true);
    expect(turns.forConversation(convB)[0]?.messages.map((m) => m.id)).toEqual([
      "901",
      "902",
    ]);
  });

  it("settles completed and failed turns in-place with ZERO HTTP reloads and zero sessionStorage access", async () => {
    const golden = loadHttpGolden();
    const accepted = parseTurnSubmissionResponse(golden.turn_accepted);
    const fixture = createRuntime([
      { status: 202, body: JSON.stringify(golden.turn_accepted) },
    ]);
    const store = useConversationStreamStore();
    const turns = useTurnStore();
    const conversations = useConversationStore();

    await store.submitTurn(null, "你好", "client-msg-1", fixture.runtime);
    expect(fixture.transport.requests).toHaveLength(1);
    expect(fixture.transport.requests[0]?.method).toBe("POST");
    expect(fixture.transport.requests[0]?.url).toBe("/api/v1/conversations");
    expect(fixture.factory.urls).toEqual([
      "/api/v1/conversations/123/turns/789/events?after=0-0",
    ]);
    expect(store.stream?.turnId).toBe(accepted.turn.id);

    const connection = fixture.factory.latest();
    connection.dispatch(goldenAgentEvent("1-0", "assistant_persisted"));
    connection.dispatch(goldenAgentEvent("2-0", "tool_persisted"));
    connection.dispatch(
      derivedAgentEvent("3-0", "agent.message.persisted", {
        message_kind: "assistant",
        completion_id: "chatcmpl_agent_02",
        tool_call_id: null,
        usage: { input_tokens: 120, output_tokens: 45, total_tokens: 165 },
        message: {
          id: "459",
          turn_id: "789",
          sequence_no: "4",
          role: "assistant",
          content: "完成",
          tool_calls: null,
          tool_call_id: null,
          created_at: "2026-07-25T12:00:03Z",
        },
      }),
    );
    connection.dispatch(goldenAgentEvent("4-0", "loop_completed"));
    connection.dispatch(goldenDefaultEvent("5-0", "done"));
    await flushPromises();

    // ZERO HTTP reload calls after submitTurn!
    expect(fixture.transport.requests).toHaveLength(1);
    expect(connection.closed).toBe(true);
    expect(store.stream?.phase).toBe("completed");
    expect(conversations.current?.agent_status).toBe("idle");
    expect(conversations.current?.active_turn_id).toBeNull();

    const settledTurn = turns.forConversation(conversationId)[0];
    expect(settledTurn?.turn_status).toBe("completed");
    expect(settledTurn?.final_message_id).toBe("459");
    expect(settledTurn?.final_message?.content).toBe("完成");
    expect(settledTurn?.model_calls).toBe(2);
    expect(settledTurn?.tool_calls).toBe(1);
    expect(settledTurn?.first_token_at).toBe("2026-07-25T12:00:01Z");
    expect(settledTurn?.finished_at).toBe("2026-07-25T12:00:03Z");
    expect(settledTurn?.usage).toEqual({
      input_tokens: 120,
      output_tokens: 45,
      total_tokens: 165,
    });

    // Now test agent.loop.failed settles in-place with ZERO HTTP reloads
    const failedFixture = createRuntime([
      { status: 202, body: JSON.stringify(golden.turn_accepted) },
    ]);
    await store.submitTurn(conversationId, "再试一次", "client-msg-2", failedFixture.runtime);
    const failedConnection = failedFixture.factory.latest();
    failedConnection.dispatch(goldenAgentEvent("1-0", "loop_failed"));
    await flushPromises();

    expect(failedFixture.transport.requests).toHaveLength(1);
    expect(failedConnection.closed).toBe(true);
    expect(conversations.current?.agent_status).toBe("failed");
    expect(conversations.current?.last_error).toEqual({
      code: "agent_execution_failed",
      message: "Agent execution failed.",
    });
    const failedTurn = turns.forConversation(conversationId)[0];
    expect(failedTurn?.turn_status).toBe("failed");
    expect(failedTurn?.error).toEqual({
      code: "agent_execution_failed",
      message: "Agent execution failed.",
    });
    expect(failedTurn?.model_calls).toBe(1);
    expect(failedTurn?.finished_at).toBe("2026-07-25T12:00:03Z");
  });

  it("triggers single-turn reloadTurn and conversation refresh on agent.stream.reset and corrupt_event", async () => {
    const golden = loadHttpGolden();
    const firstTurn = (golden.turn_list as { items: unknown[] }).items[0];
    const runningConversation = {
      ...parseConversationResponse(golden.conversation_detail),
      agent_status: "running" as const,
      active_turn_id: turnId,
    };
    const conversations = useConversationStore();
    const turns = useTurnStore();
    conversations.current = runningConversation;
    conversations.items = [runningConversation];
    turns.upsertTurn({
      ...parseTurnResponse(firstTurn),
      turn_status: "running",
      final_message: null,
      final_message_id: null,
    });

    const resetFixture = createRuntime([
      { status: 200, body: JSON.stringify(firstTurn) },
      { status: 200, body: JSON.stringify(golden.turn_messages) },
      { status: 200, body: JSON.stringify(golden.conversation_detail) },
    ]);
    const store = useConversationStreamStore();
    store.startTurn(conversationId, turnId, eventsUrl, resetFixture.runtime);
    expect(store.isRunning).toBe(true);
    expect("subscription" in store.$state).toBe(false);

    resetFixture.factory.latest().dispatch(goldenAgentEvent("2-0", "stream_reset"));
    await flushPromises();

    expect(resetFixture.factory.latest().closed).toBe(true);
    expect(resetFixture.transport.requests.map((req) => req.url).sort()).toEqual([
      "/api/v1/conversations/123",
      "/api/v1/conversations/123/messages?turn_id=789",
      "/api/v1/conversations/123/turns/789",
    ]);
    expect(conversations.current?.agent_status).toBe("idle");
    expect(store.isRunning).toBe(false);
    expect(turns.forConversation(conversationId)[0]?.turn_status).toBe("completed");
    expect(turns.forConversation(conversationId)[0]?.messages).toHaveLength(3);

    // Corrupt event also triggers single-turn reload + conversation refresh
    conversations.current = runningConversation;
    conversations.items = [runningConversation];
    const corruptFixture = createRuntime([
      { status: 200, body: JSON.stringify(firstTurn) },
      { status: 200, body: JSON.stringify(golden.turn_messages) },
      { status: 200, body: JSON.stringify(golden.conversation_detail) },
    ]);
    store.startTurn(conversationId, turnId, eventsUrl, corruptFixture.runtime);
    corruptFixture.factory.latest().dispatch({
      eventId: goldenDefaultEvent("3-0", "text_chunk").eventId,
      eventType: "message",
      data: "{not valid json",
    });
    await flushPromises();

    expect(store.stream?.phase).toBe("reset");
    expect(store.stream?.error?.code).toBe("corrupt_event");
    expect(conversations.current?.agent_status).toBe("idle");
    expect(store.isRunning).toBe(false);
    expect(corruptFixture.transport.requests.map((req) => req.url).sort()).toEqual([
      "/api/v1/conversations/123",
      "/api/v1/conversations/123/messages?turn_id=789",
      "/api/v1/conversations/123/turns/789",
    ]);
  });

  it("resumes running conversation via turn.events_url with after=0-0 and deduplicates replayed steps", async () => {
    const golden = loadHttpGolden();
    const runningTurn = {
      ...parseTurnResponse((golden.turn_list as { items: unknown[] }).items[0]),
      turn_status: "running" as const,
      final_message: null,
      final_message_id: null,
      usage: null,
    };
    const runningConversation = {
      ...parseConversationResponse(golden.conversation_detail),
      agent_status: "running" as const,
      active_turn_id: runningTurn.id,
    };
    const session = useSessionStore();
    session.user = {
      id: userId,
      email: "dev@example.com",
      display_name: "Dev",
      role: "user",
    };
    const conversations = useConversationStore();
    const turns = useTurnStore();
    const stream = useConversationStreamStore();

    vi.spyOn(conversations, "select").mockImplementation(async () => {
      conversations.current = runningConversation;
      return runningConversation;
    });
    vi.spyOn(turns, "loadLatest").mockImplementation(async () => {
      turns.upsertTurn(runningTurn);
      return {
        items: [runningTurn],
        next_cursor: null,
        active_turn_id: runningTurn.id,
      };
    });
    const resumeTurn = vi
      .spyOn(stream, "resumeTurn")
      .mockImplementation(() => undefined);

    const facade = useConversationStreaming();
    await facade.selectConversation(conversationId);

    expect(resumeTurn).toHaveBeenCalledWith(
      conversationId,
      runningTurn.id,
      runningTurn.events_url,
      expect.anything(),
    );

    // Verify duplicate step replay deduplicates cleanly by message.id
    const persistedStep = parseTurnMessagesResponse(golden.turn_messages).items[0];
    if (persistedStep === undefined) {
      throw new Error("HTTP golden turn_messages.items[0] is missing.");
    }
    turns.appendStepMessage(conversationId, runningTurn.id, persistedStep);
    turns.appendStepMessage(conversationId, runningTurn.id, persistedStep);
    expect(turns.forConversation(conversationId)[0]?.messages).toHaveLength(1);
  });

  it("does not overwrite current conversation when switching away while reset refresh is in flight", async () => {
    const golden = loadHttpGolden();
    const firstTurn = (golden.turn_list as { items: unknown[] }).items[0];
    const conversationA = {
      ...parseConversationResponse(golden.conversation_detail),
      agent_status: "running" as const,
      active_turn_id: turnId,
    };
    const conversationAIdle = {
      ...conversationA,
      agent_status: "idle" as const,
      active_turn_id: null,
    };
    const conversationB = {
      ...conversationAIdle,
      id: parseEntityId("124", "conversation B"),
      title: "Conversation B",
    };

    const conversations = useConversationStore();
    conversations.current = conversationA;
    conversations.items = [conversationA, conversationB];

    const pendingRefreshA = deferred<typeof conversationAIdle>();
    const fixture = createRuntime([
      { status: 200, body: JSON.stringify(firstTurn) },
      { status: 200, body: JSON.stringify(golden.turn_messages) },
    ]);
    vi.spyOn(fixture.runtime.api, "getConversation").mockImplementation(
      () => pendingRefreshA.promise,
    );

    const store = useConversationStreamStore();
    store.startTurn(conversationA.id, turnId, eventsUrl, fixture.runtime);
    fixture.factory.latest().dispatch(goldenAgentEvent("2-0", "stream_reset"));

    conversations.current = conversationB;
    pendingRefreshA.resolve(conversationAIdle);
    await flushPromises();

    expect(conversations.current?.id).toBe(conversationB.id);
    expect(
      conversations.items.find((item) => item.id === conversationA.id)?.agent_status,
    ).toBe("idle");
  });

  it("guards against duplicate concurrent loadOlder calls", async () => {
    const golden = loadHttpGolden();
    const baseTurn = parseTurnResponse(
      (golden.turn_list as { items: unknown[] }).items[0],
    );
    const pendingOlder = deferred<TurnListResponse>();
    const api = new ApiClient(new RecordingHttpTransport([]));
    const listTurns = vi.spyOn(api, "listTurns").mockImplementation((_cid, query) => {
      if (query?.cursor !== undefined) {
        return pendingOlder.promise;
      }
      return Promise.resolve(
        parseTurnListResponse({
          items: [baseTurn],
          next_cursor: "cur_older",
          active_turn_id: null,
        }),
      );
    });
    vi.spyOn(api, "listTurnMessages").mockResolvedValue({ items: [] });

    const turns = useTurnStore();
    await turns.loadLatest(conversationId, api);
    await flushPromises();

    const firstOlder = turns.loadOlder(conversationId, api);
    const secondOlder = turns.loadOlder(conversationId, api);
    expect(listTurns).toHaveBeenCalledTimes(2);

    pendingOlder.resolve({
      items: [],
      next_cursor: null,
      active_turn_id: null,
    });
    await Promise.all([firstOlder, secondOlder]);
    expect(listTurns).toHaveBeenCalledTimes(2);
  });

  it("records localized messagesError on batch hydration failure and recovers via retryHydrateTurnMessages", async () => {
    const golden = loadHttpGolden();
    const baseTurn = parseTurnResponse(
      (golden.turn_list as { items: unknown[] }).items[0],
    );
    const api = new ApiClient(new RecordingHttpTransport([]));
    vi.spyOn(api, "listTurns").mockResolvedValue({
      items: [baseTurn],
      next_cursor: null,
      active_turn_id: null,
    });
    const listTurnMessages = vi
      .spyOn(api, "listTurnMessages")
      .mockRejectedValueOnce(new Error("boom"))
      .mockResolvedValueOnce(parseTurnMessagesResponse(golden.turn_messages));

    const turns = useTurnStore();
    await turns.loadLatest(conversationId, api);
    await flushPromises();

    expect(turns.messagesErrorForConversation(conversationId)).toBe(
      "步骤详情加载失败，请点击重试。",
    );
    expect(turns.forConversation(conversationId)[0]?.messagesLoaded).toBe(false);

    await turns.retryHydrateTurnMessages(conversationId, api);
    expect(listTurnMessages).toHaveBeenCalledTimes(2);
    expect(turns.messagesErrorForConversation(conversationId)).toBeNull();
    expect(turns.forConversation(conversationId)[0]?.messagesLoaded).toBe(true);
  });

  it("evicts least-recently-used inactive turn buckets past MAX_CACHED_CONVERSATIONS while preserving running buckets", () => {
    const golden = loadHttpGolden();
    const baseTurn = parseTurnResponse(
      (golden.turn_list as { items: unknown[] }).items[0],
    );
    const turns = useTurnStore();

    // Seed bucket 1 as running (must be protected from eviction)
    turns.upsertTurn({
      ...baseTurn,
      id: "1001",
      conversation_id: "1",
      turn_status: "running",
      final_message: null,
      final_message_id: null,
    });
    // Seed buckets 2..12 as completed (total 12 > 10)
    for (let index = 2; index <= 12; index += 1) {
      turns.upsertTurn({
        ...baseTurn,
        id: String(1000 + index),
        conversation_id: String(index),
        turn_status: "completed",
      });
    }

    expect(turns.forConversation("1")).toHaveLength(1);
    expect(turns.forConversation("2")).toEqual([]);
    expect(turns.forConversation("3")).toEqual([]);
    expect(turns.forConversation("12")).toHaveLength(1);
  });

  it("probes turn status on SSE disconnect and closes instead of reconnecting forever when turn is already terminal or 404", async () => {
    const golden = loadHttpGolden();
    const completedTurn = (golden.turn_list as { items: unknown[] }).items[0];
    const fixture = createRuntime([
      // probeDisconnect -> getTurn returns completed
      { status: 200, body: JSON.stringify(completedTurn) },
      // syncSingleTurnAfterReset -> reloadTurn (getTurn + listTurnMessages) + refresh (getConversation)
      { status: 200, body: JSON.stringify(completedTurn) },
      { status: 200, body: JSON.stringify(golden.turn_messages) },
      { status: 200, body: JSON.stringify(golden.conversation_detail) },
    ]);
    const store = useConversationStreamStore();
    store.startTurn(conversationId, turnId, eventsUrl, fixture.runtime);

    fixture.factory.latest().error();
    await flushPromises();

    expect(fixture.factory.latest().closed).toBe(true);
    expect(store.connectionState).toBe("disconnected");
    expect(store.stream?.phase).toBe("completed");
    expect(store.transportError).toBeNull();

    // Also test 404 turn closes cleanly
    const notFoundFixture = createRuntime([
      {
        status: 404,
        body: JSON.stringify({
          error: {
            code: "turn_not_found",
            message: "Turn not found.",
            request_id: "req-404",
          },
        }),
      },
      { status: 200, body: JSON.stringify(golden.conversation_detail) },
    ]);
    store.startTurn(conversationId, turnId, eventsUrl, notFoundFixture.runtime);
    notFoundFixture.factory.latest().error();
    await flushPromises();

    expect(notFoundFixture.factory.latest().closed).toBe(true);
    expect(store.connectionState).toBe("disconnected");
    expect(store.stream?.phase).toBe("reset");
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
  transport: RecordingHttpTransport;
}> {
  const factory = new FakeEventSourceFactory();
  const transport = new RecordingHttpTransport(responses);
  return {
    runtime: new ConversationStreamRuntime(
      new ApiClient(transport),
      new EventStreamClient(factory),
    ),
    factory,
    transport,
  };
}

async function flushPromises(): Promise<void> {
  await new Promise<void>((resolve) => {
    setTimeout(resolve, 0);
  });
}
