import { createMemoryHistory, createRouter } from "vue-router";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { createAuthLifecycle, sanitizeRedirect } from "@/composables";
import {
  useConversationStore,
  useConversationStreamStore,
  useSessionStore,
  useTurnStore,
} from "@/stores";
import { parseTurnResponse } from "@/types";

import { createFakeStoreHarness } from "../streaming/fakes";
import { loadHttpGolden } from "../streaming/fixtures";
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

  it("single-flights 401 cleanup and clears all in-memory stores without sessionStorage", async () => {
    const router = createRouter({
      history: createMemoryHistory(),
      routes: [
        { path: "/", name: "home", component: { template: "<div />" } },
        { path: "/login", name: "login", component: { template: "<div />" } },
        { path: "/c/:id", name: "conversation", component: { template: "<div />" } },
      ],
    });
    await router.push("/c/42");
    const session = useSessionStore();
    session.acceptAuthenticated(AUTHENTICATED);
    useConversationStore().items = [
      {
        id: "123",
        title: "Private",
        status: "normal",
        agent_status: "idle",
        created_at: "2026-08-09T00:00:00Z",
        updated_at: "2026-08-09T00:00:00Z",
      },
    ];
    const sampleTurn = parseTurnResponse(
      (loadHttpGolden().turn_list as { items: unknown[] }).items[0],
    );
    useTurnStore().upsertTurn(sampleTurn);

    const stop = vi.spyOn(useConversationStreamStore(), "stop");
    const replace = vi.spyOn(router, "replace");
    const lifecycle = createAuthLifecycle(router);

    await Promise.all([
      lifecycle.handleUnauthorized(),
      lifecycle.handleUnauthorized(),
    ]);

    expect(stop).toHaveBeenCalledOnce();
    expect(replace).toHaveBeenCalledOnce();
    expect(session.status).toBe("anonymous");
    expect(useConversationStore().items).toEqual([]);
    expect(useTurnStore().forConversation("123")).toEqual([]);
    expect(router.currentRoute.value.fullPath).toBe("/login?redirect=/c/42");
  });
});
