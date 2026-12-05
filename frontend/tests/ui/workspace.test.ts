import { createMemoryHistory } from "vue-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "@/api";
import { clearToastHistory, configureToastSink, type ToastOptions } from "@/errors";
import { createAppRouter } from "@/router";
import {
  parseConversationResponse,
  parseEntityId,
  parseRedisStreamId,
  parseTurnSubmissionResponse,
} from "@/types";
import { useConversationWorkspace } from "@/views";

import { createFakeStoreHarness } from "../streaming/fakes";
import { loadHttpGolden } from "../streaming/fixtures";

const userId = parseEntityId("1", "user");
const toasts: ToastOptions[] = [];

beforeEach(() => {
  createFakeStoreHarness();
  toasts.length = 0;
  clearToastHistory();
  configureToastSink((options) => {
    toasts.push(options);
  });
});

afterEach(() => {
  configureToastSink(null);
});

describe("conversation workspace orchestration", () => {
  it("submits draft first turn once via submitTurn, routes to /c/:id, and skips redundant openConversation", async () => {
    const harness = createFakeStoreHarness();
    const router = createAppRouter(createMemoryHistory());
    await router.push("/");
    const workspace = useConversationWorkspace(router, router.currentRoute.value);
    const accepted = parseTurnSubmissionResponse(loadHttpGolden().turn_accepted);

    harness.session.user = {
      id: userId,
      email: "developer@example.com",
      display_name: "Developer",
      role: "user",
    };
    harness.session.config = { max_message_length: 16_000 };
    harness.session.csrfToken = "A".repeat(43);
    harness.session.status = "authenticated";

    const submitTurn = vi
      .spyOn(harness.stream, "submitTurn")
      .mockImplementation(async () => {
        harness.turns.upsertTurn(accepted.turn);
        harness.conversations.current = accepted.conversation;
        harness.conversations.upsert(accepted.conversation);
        harness.stream.stream = {
          conversationId: accepted.conversation.id,
          turnId: accepted.turn.id,
          lastEventId: parseRedisStreamId("0-0", "cursor"),
          seenEventIds: [],
          streamingMessages: [],
          tools: [],
          usage: null,
          phase: "running",
          error: null,
          loopCompleted: false,
          pendingCompletion: null,
          receivedDone: false,
        };
        return accepted;
      });
    const selectSpy = vi.spyOn(harness.conversations, "select");
    const stopSpy = vi.spyOn(harness.stream, "stop");

    await workspace.createConversation();
    expect(router.currentRoute.value.fullPath).toBe("/");
    expect(harness.conversations.items).toHaveLength(0);

    stopSpy.mockClear();
    await workspace.sendMessage("你好");

    expect(submitTurn).toHaveBeenCalledOnce();
    expect(submitTurn).toHaveBeenCalledWith(null, "你好", expect.any(String));
    expect(router.currentRoute.value.fullPath).toBe("/c/123");

    // Simulate route watcher firing openConversation("123") right after draft router.replace
    await workspace.openConversation("123");
    expect(selectSpy).not.toHaveBeenCalled();
    expect(stopSpy).not.toHaveBeenCalled();
    expect(harness.stream.stream?.phase).toBe("running");
  });

  it("opens the root route as an unsaved draft even when history exists", async () => {
    const harness = createFakeStoreHarness();
    const router = createAppRouter(createMemoryHistory());
    await router.push("/");
    const workspace = useConversationWorkspace(router, router.currentRoute.value);
    const conversation = parseConversationResponse(
      loadHttpGolden().conversation_detail,
    );
    const currentUser = {
      id: userId,
      email: "developer@example.com",
      display_name: "Developer",
      role: "user" as const,
    };
    const config = { max_message_length: 16_000 };
    vi.spyOn(harness.session, "bootstrap").mockImplementation(async () => {
      const result = { user: currentUser, csrf_token: "A".repeat(43), config };
      harness.session.acceptAuthenticated(result);
      return result;
    });
    vi.spyOn(harness.conversations, "loadInitial").mockImplementation(async () => {
      harness.conversations.items = [conversation];
      harness.conversations.current = conversation;
    });

    await workspace.initialize();

    expect(router.currentRoute.value.fullPath).toBe("/");
    expect(workspace.current.value).toBeNull();
    expect(workspace.conversations.value).toEqual([conversation]);
    expect(workspace.inputEnabled.value).toBe(true);
  });

  it("selects, renames, and removes conversations through stores", async () => {
    const harness = createFakeStoreHarness();
    const router = createAppRouter(createMemoryHistory());
    await router.push("/");
    const workspace = useConversationWorkspace(router, router.currentRoute.value);
    const conversation = parseConversationResponse(
      loadHttpGolden().conversation_detail,
    );

    const select = vi
      .spyOn(harness.conversations, "select")
      .mockResolvedValue(conversation);
    const loadLatest = vi.spyOn(harness.turns, "loadLatest").mockResolvedValue({
      items: [],
      next_cursor: null,
      active_turn_id: null,
    });
    harness.conversations.current = null;
    await workspace.openConversation(conversation.id);
    expect(select).toHaveBeenCalledWith(conversation.id);
    expect(loadLatest).toHaveBeenCalledWith(conversation.id);

    const rename = vi
      .spyOn(harness.conversations, "rename")
      .mockResolvedValue({ ...conversation, title: "Renamed" });
    await workspace.renameConversation(conversation.id, "  Renamed  ");
    expect(rename).toHaveBeenCalledWith(conversation.id, { title: "Renamed" });

    vi.spyOn(harness.conversations, "remove").mockImplementation(async () => {
      harness.conversations.items = [];
      harness.conversations.current = null;
    });
    harness.conversations.current = conversation;
    await workspace.removeConversation(conversation.id);
    expect(router.currentRoute.value.fullPath).toBe("/");
  });

  it("keeps a running conversation intact when deletion is rejected", async () => {
    const harness = createFakeStoreHarness();
    const router = createAppRouter(createMemoryHistory());
    await router.push("/c/123");
    const workspace = useConversationWorkspace(router, router.currentRoute.value);
    const conversation = {
      ...parseConversationResponse(loadHttpGolden().conversation_detail),
      agent_status: "running" as const,
      active_turn_id: "789",
    };
    harness.conversations.current = conversation;
    harness.conversations.items = [conversation];
    vi.spyOn(harness.conversations, "remove").mockRejectedValue(
      new ApiError(
        409,
        "conversation_agent_busy",
        "This conversation is still running.",
        "req-busy",
      ),
    );

    await workspace.removeConversation(conversation.id);

    expect(harness.conversations.items).toHaveLength(1);
    expect(workspace.status.value).toBeNull();
    expect(toasts.at(-1)?.message).toBe(
      "该对话正在回复中，请等待回复完成后再删除。",
    );
  });

  it("shows the accepted turn immediately and blocks a duplicate send", async () => {
    const harness = createFakeStoreHarness();
    const router = createAppRouter(createMemoryHistory());
    await router.push("/c/123");
    const workspace = useConversationWorkspace(router, router.currentRoute.value);
    const accepted = parseTurnSubmissionResponse(loadHttpGolden().turn_accepted);
    harness.session.user = {
      id: userId,
      email: "developer@example.com",
      display_name: "Developer",
      role: "user",
    };
    harness.session.config = { max_message_length: 16_000 };
    harness.session.csrfToken = "A".repeat(43);
    harness.session.status = "authenticated";
    harness.conversations.current = {
      ...accepted.conversation,
      agent_status: "idle",
      active_turn_id: null,
    };
    harness.conversations.items = [harness.conversations.current];
    vi.spyOn(harness.stream, "submitTurn").mockImplementation(async () => {
      harness.turns.upsertTurn(accepted.turn);
      harness.conversations.current = accepted.conversation;
      return accepted;
    });

    await workspace.sendMessage("你好");

    const displayed = harness.turns.forConversation(accepted.conversation.id);
    expect(displayed.at(-1)?.user_message.content).toBe(
      accepted.turn.user_message.content,
    );
    expect(workspace.submitting.value).toBe(false);

    harness.conversations.current = accepted.conversation;
    await expect(workspace.sendMessage("Again")).rejects.toThrow(
      "请等待当前回复完成",
    );
  });

  it("restores input after a failed loop and does NOT show a global failed status banner", async () => {
    const harness = createFakeStoreHarness();
    const router = createAppRouter(createMemoryHistory());
    await router.push("/c/123");
    const workspace = useConversationWorkspace(router, router.currentRoute.value);
    const conversation = {
      ...parseConversationResponse(loadHttpGolden().conversation_detail),
      agent_status: "failed" as const,
      last_error: { code: "provider_failed", message: "Response failed safely." },
    };
    harness.conversations.current = conversation;
    harness.conversations.items = [conversation];

    expect(workspace.inputEnabled.value).toBe(true);
    expect(workspace.status.value).toBeNull();
  });

  it("exposes reconnecting transport state without enabling another send", async () => {
    const harness = createFakeStoreHarness();
    const router = createAppRouter(createMemoryHistory());
    await router.push("/c/123");
    const workspace = useConversationWorkspace(router, router.currentRoute.value);
    const conversation = {
      ...parseConversationResponse(loadHttpGolden().conversation_detail),
      agent_status: "running" as const,
      active_turn_id: "789",
    };
    harness.conversations.current = conversation;
    harness.conversations.items = [conversation];
    harness.stream.connectionState = "reconnecting";
    harness.stream.transportError = "Network connection interrupted.";

    expect(workspace.inputEnabled.value).toBe(false);
    expect(workspace.status.value).toEqual({
      kind: "reconnecting",
      message: "Network connection interrupted.",
    });
  });

  it("serializes rapid A to B navigation so the stale request cannot overwrite B", async () => {
    const harness = createFakeStoreHarness();
    const router = createAppRouter(createMemoryHistory());
    await router.push("/");
    const workspace = useConversationWorkspace(router, router.currentRoute.value);
    const conversationA = parseConversationResponse(
      loadHttpGolden().conversation_detail,
    );
    const conversationB = {
      ...conversationA,
      id: parseEntityId("124", "conversation B"),
      title: "Conversation B",
    };
    const pendingA = deferred<typeof conversationA>();
    const select = vi
      .spyOn(harness.conversations, "select")
      .mockImplementation(async (conversationId) => {
        const selected =
          conversationId === conversationA.id
            ? await pendingA.promise
            : conversationB;
        harness.conversations.current = selected;
        harness.conversations.upsert(selected);
        return selected;
      });
    const loadLatest = vi.spyOn(harness.turns, "loadLatest").mockResolvedValue({
      items: [],
      next_cursor: null,
      active_turn_id: null,
    });
    const stop = vi.spyOn(harness.stream, "stop");

    const openingA = workspace.openConversation(conversationA.id);
    await Promise.resolve();
    expect(select).toHaveBeenCalledWith(conversationA.id);
    const openingB = workspace.openConversation(conversationB.id);
    pendingA.resolve(conversationA);

    await Promise.all([openingA, openingB]);

    expect(select.mock.calls.map(([id]) => id)).toEqual([
      conversationA.id,
      conversationB.id,
    ]);
    expect(loadLatest.mock.calls.map(([id]) => id)).toEqual([
      conversationA.id,
      conversationB.id,
    ]);
    expect(harness.conversations.current?.id).toBe(conversationB.id);
    expect(stop.mock.calls.length).toBeGreaterThanOrEqual(3);
    expect(toasts).toHaveLength(0);
  });

  it("surfaces explicit recovery status and reconnect action when reset leaves conversation running", async () => {
    const harness = createFakeStoreHarness();
    const router = createAppRouter(createMemoryHistory());
    const conversation = {
      ...parseConversationResponse(loadHttpGolden().conversation_detail),
      agent_status: "running" as const,
      active_turn_id: "789",
    };
    await router.push(`/c/${conversation.id}`);
    const workspace = useConversationWorkspace(router, router.currentRoute.value);
    harness.conversations.current = conversation;
    harness.conversations.items = [conversation];
    const eventId = parseRedisStreamId("2-0", "eventId");
    harness.stream.stream = {
      conversationId: conversation.id,
      turnId: parseEntityId("789", "turn"),
      lastEventId: eventId,
      seenEventIds: [eventId],
      streamingMessages: [],
      tools: [],
      usage: null,
      phase: "reset",
      error: {
        code: "stream_missing",
        message: "The live stream was reset; turn state was reloaded.",
      },
      loopCompleted: false,
      pendingCompletion: null,
      receivedDone: false,
    };

    expect(workspace.status.value).toEqual({
      kind: "recovery",
      message: "实时流已中断，回复可能仍在后台进行。点击重新连接以同步最新状态。",
      actionLabel: "重新连接流",
    });

    const idleConversation = {
      ...conversation,
      agent_status: "idle" as const,
      active_turn_id: null,
    };
    const select = vi
      .spyOn(harness.conversations, "select")
      .mockImplementation(async () => {
        harness.conversations.current = idleConversation;
        return idleConversation;
      });
    vi.spyOn(harness.turns, "loadLatest").mockResolvedValue({
      items: [],
      next_cursor: null,
      active_turn_id: null,
    });

    await workspace.recoverStream();

    expect(select).toHaveBeenCalledWith(conversation.id);
    expect(workspace.status.value).toBeNull();
    expect(workspace.inputEnabled.value).toBe(true);
  });

  it("enterDraft disconnects streaming and clears conversations.current", async () => {
    const harness = createFakeStoreHarness();
    const router = createAppRouter(createMemoryHistory());
    await router.push("/c/123");
    const workspace = useConversationWorkspace(router, router.currentRoute.value);
    const conversation = parseConversationResponse(loadHttpGolden().conversation_detail);
    harness.conversations.current = conversation;

    workspace.enterDraft();

    expect(harness.conversations.current).toBeNull();
    expect(workspace.current.value).toBeNull();
    expect(workspace.activeTurnId.value).toBeNull();
  });

  it("sets conversationNotFound on 404 conversation_not_found instead of emitting raw English banner", async () => {
    const harness = createFakeStoreHarness();
    const router = createAppRouter(createMemoryHistory());
    harness.session.user = {
      id: userId,
      email: "developer@example.com",
      display_name: "Developer",
      role: "user",
    };
    harness.session.config = { max_message_length: 16_000 };
    harness.session.csrfToken = "A".repeat(43);
    harness.session.status = "authenticated";
    await router.push("/c/999");
    const workspace = useConversationWorkspace(router, router.currentRoute.value);
    vi.spyOn(harness.conversations, "select").mockRejectedValue(
      new ApiError(404, "conversation_not_found", "Conversation not found.", "req-404"),
    );
    vi.spyOn(harness.turns, "loadLatest").mockRejectedValue(
      new ApiError(404, "conversation_not_found", "Conversation not found.", "req-404"),
    );

    await workspace.openConversation("999");

    expect(workspace.conversationNotFound.value).toBe(true);
    expect(workspace.current.value).toBeNull();
    expect(workspace.inputEnabled.value).toBe(false);
    expect(workspace.status.value).toBeNull();
    expect(toasts).toHaveLength(0);

    await workspace.createConversation();
    expect(workspace.conversationNotFound.value).toBe(false);
    expect(workspace.inputEnabled.value).toBe(true);
    expect(router.currentRoute.value.fullPath).toBe("/");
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
