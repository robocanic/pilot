import { createMemoryHistory, createRouter } from "vue-router";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { createAuthLifecycle, sanitizeRedirect } from "@/composables";
import {
  createSnapshotRepository,
  useConversationStore,
  useConversationStreamStore,
  useMessageStore,
  useSessionStore,
  useTurnStore,
} from "@/stores";

import { createFakeStoreHarness, MemorySnapshotStorage } from "../streaming/fakes";
import { AUTHENTICATED } from "./fixtures";

beforeEach(() => {
  createFakeStoreHarness();
});

describe("global authentication lifecycle", () => {
  it.each([
    ["/conversations/42?view=latest", "/conversations/42?view=latest"],
    ["/", "/"],
    ["https://evil.example", "/"],
    ["//evil.example/path", "/"],
    ["/\\evil.example", "/"],
    ["javascript:alert(1)", "/"],
  ])("sanitizes redirect %s", (input, expected) => {
    expect(sanitizeRedirect(input)).toBe(expected);
  });

  it("single-flights 401 cleanup and removes only the previous user's snapshots", async () => {
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: "/", name: "home", component: { template: "<div />" } },
        { path: "/login", name: "login", component: { template: "<div />" } },
        { path: "/c/:id", name: "conversation", component: { template: "<div />" } },
      ],
    });
    await router.push("/c/42");
    const storage = new MemorySnapshotStorage();
    const snapshots = createSnapshotRepository(storage);
    storage.values.set("pilot:stream:v1:42:1", "first");
    storage.values.set("pilot:stream:v1:42:2", "second");
    storage.values.set("pilot:stream:v1:99:1", "other user");
    storage.values.set("unrelated", "keep");
    const session = useSessionStore();
    session.acceptAuthenticated(AUTHENTICATED);
    useConversationStore().items = [
      {
        id: "1",
        title: "Private",
        status: "normal",
        agent_status: "idle",
        created_at: "2026-08-09T00:00:00Z",
        updated_at: "2026-08-09T00:00:00Z",
      },
    ];
    useMessageStore().byConversation = { "1": [] };
    useTurnStore().updateUsage("1", "10", {
      input_tokens: 10,
      output_tokens: 5,
      total_tokens: 15,
    });
    const stop = vi.spyOn(useConversationStreamStore(), "stop");
    const replace = vi.spyOn(router, "replace");
    const lifecycle = createAuthLifecycle(router, { snapshots });

    await Promise.all([
      lifecycle.handleUnauthorized(),
      lifecycle.handleUnauthorized(),
    ]);

    expect(stop).toHaveBeenCalledOnce();
    expect(replace).toHaveBeenCalledOnce();
    expect(session.status).toBe("anonymous");
    expect(useConversationStore().items).toEqual([]);
    expect(useMessageStore().byConversation).toEqual({});
    expect(useTurnStore().totalUsageForConversation("1")).toBeNull();
    expect(storage.values.has("pilot:stream:v1:42:1")).toBe(false);
    expect(storage.values.has("pilot:stream:v1:42:2")).toBe(false);
    expect(storage.values.get("pilot:stream:v1:99:1")).toBe("other user");
    expect(storage.values.get("unrelated")).toBe("keep");
    expect(router.currentRoute.value.fullPath).toBe("/login?redirect=/c/42");
  });
});
