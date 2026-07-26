import { createMemoryHistory } from "vue-router";
import { describe, expect, it } from "vitest";

import { createAppRouter } from "@/router";

describe("application router", () => {
  it("resolves the new-conversation and conversation routes", async () => {
    const router = createAppRouter(createMemoryHistory());

    await router.push("/");
    expect(router.currentRoute.value.name).toBe("home");

    await router.push("/c/123");
    expect(router.currentRoute.value.name).toBe("conversation");
    expect(router.currentRoute.value.params.conversationId).toBe("123");
  });
});
