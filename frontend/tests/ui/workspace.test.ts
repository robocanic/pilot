import { createMemoryHistory } from "vue-router";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { createAppRouter } from "@/router";
import type { DisplayMessage } from "@/stores";
import {
  parseConversationResponse,
  parseEntityId,
  parseMessageSubmissionResponse,
} from "@/types";
import { useConversationWorkspace } from "@/views";

import { createFakeStoreHarness } from "../streaming/fakes";
import { loadHttpGolden } from "../streaming/fixtures";

const userId = parseEntityId("1", "user");

beforeEach(() => {
  createFakeStoreHarness();
});

describe("conversation workspace orchestration", () => {
  it("keeps a new conversation local until the first message is sent", async () => {
    const harness = createFakeStoreHarness();
    const router = createAppRouter(createMemoryHistory());
    await router.push("/");
    const workspace = useConversationWorkspace(router, router.currentRoute.value);
    const conversation = parseConversationResponse(
      loadHttpGolden().conversation_detail,
    );

    vi.spyOn(harness.conversations, "create").mockImplementation(async () => {
      harness.conversations.current = conversation;
      harness.conversations.items = [conversation];
      return conversation;
    });
    harness.session.user = {
      id: userId,
      email: "developer@example.com",
      display_name: "Developer",
      role: "user",
    };
    harness.session.config = {
      max_message_length: 16_000,
    };
    harness.session.csrfToken = "A".repeat(43);
    harness.session.status = "authenticated";
    const submit = vi.spyOn(harness.stream, "submitMessage").mockResolvedValue();

    await workspace.createConversation();
    expect(router.currentRoute.value.fullPath).toBe("/");
    expect(harness.conversations.create).not.toHaveBeenCalled();
    expect(harness.conversations.items).toHaveLength(0);

    await workspace.sendMessage("Hello");
    expect(router.currentRoute.value.fullPath).toBe("/c/123");
    expect(harness.conversations.create).toHaveBeenCalledOnce();
    expect(submit).toHaveBeenCalledWith(
      userId,
      conversation.id,
      "Hello",
      expect.any(String),
    );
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
    const config = {
      max_message_length: 16_000,
    };
    vi.spyOn(harness.session, "load").mockImplementation(async () => {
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
    vi.spyOn(harness.messages, "loadAll").mockResolvedValue();
    harness.conversations.current = null;
    await workspace.openConversation(conversation.id);
    expect(select).toHaveBeenCalledWith(conversation.id);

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
    };
    harness.conversations.current = conversation;
    harness.conversations.items = [conversation];
    vi.spyOn(harness.conversations, "remove").mockRejectedValue(
      new Error("This conversation is still running."),
    );

    await workspace.removeConversation(conversation.id);

    expect(harness.conversations.items).toHaveLength(1);
    expect(workspace.actionError.value).toBe(
      "This conversation is still running.",
    );
  });

  it("shows the accepted user message immediately and blocks a duplicate send", async () => {
    const harness = createFakeStoreHarness();
    const router = createAppRouter(createMemoryHistory());
    await router.push("/c/123");
    const workspace = useConversationWorkspace(router, router.currentRoute.value);
    const accepted = parseMessageSubmissionResponse(
      loadHttpGolden().message_accepted,
    );
    harness.session.user = {
      id: userId,
      email: "developer@example.com",
      display_name: "Developer",
      role: "user",
    };
    harness.session.config = {
      max_message_length: 16_000,
    };
    harness.session.csrfToken = "A".repeat(43);
    harness.session.status = "authenticated";
    harness.conversations.current = {
      ...accepted.conversation,
      agent_status: "idle",
    };
    harness.conversations.items = [harness.conversations.current];
    vi.spyOn(harness.stream, "submitMessage").mockImplementation(async () => {
      harness.messages.acceptUserMessage(accepted.user_message);
      harness.conversations.current = accepted.conversation;
    });

    await workspace.sendMessage("Hello");

    const displayed: readonly DisplayMessage[] =
      harness.messages.forConversation(accepted.conversation.id);
    expect(displayed.at(-1)?.content).toBe(accepted.user_message.content);
    expect(workspace.submitting.value).toBe(false);

    harness.conversations.current = accepted.conversation;
    await expect(workspace.sendMessage("Again")).rejects.toThrow(
      "请等待当前回复完成",
    );
  });

  it("restores input after a failed loop and exposes the failure", async () => {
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
    expect(workspace.status.value).toEqual({
      kind: "failed",
      message: "Response failed safely.",
    });
  });

  it("exposes reconnecting transport state without enabling another send", async () => {
    const harness = createFakeStoreHarness();
    const router = createAppRouter(createMemoryHistory());
    await router.push("/c/123");
    const workspace = useConversationWorkspace(router, router.currentRoute.value);
    const conversation = {
      ...parseConversationResponse(loadHttpGolden().conversation_detail),
      agent_status: "running" as const,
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
      events_url: "/api/v1/conversations/124/events",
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
    vi.spyOn(harness.messages, "loadAll").mockResolvedValue();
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
    expect(harness.conversations.current?.id).toBe(conversationB.id);
    expect(harness.messages.loadAll).toHaveBeenCalledWith(conversationA.id);
    expect(harness.messages.loadAll).toHaveBeenCalledWith(conversationB.id);
    expect(stop.mock.calls.length).toBeGreaterThanOrEqual(3);
    expect(workspace.actionError.value).toBeNull();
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
