import { createMemoryHistory } from "vue-router";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { createAppRouter } from "@/router";
import { useSessionStore } from "@/stores";

import { createFakeStoreHarness } from "../streaming/fakes";
import { AUTHENTICATED } from "../auth/fixtures";

beforeEach(() => {
  createFakeStoreHarness();
});

describe("application router", () => {
  it("resolves protected routes after an authenticated bootstrap", async () => {
    useSessionStore().acceptAuthenticated(AUTHENTICATED);
    const router = createAppRouter(createMemoryHistory());

    await router.push("/");
    expect(router.currentRoute.value.name).toBe("home");

    await router.push("/c/123");
    expect(router.currentRoute.value.name).toBe("conversation");
    expect(router.currentRoute.value.params.conversationId).toBe("123");
  });

  it("waits for unknown bootstrap and redirects anonymous users safely", async () => {
    const session = useSessionStore();
    vi.spyOn(session, "bootstrap").mockImplementation(async () => {
      session.markAnonymous();
      throw new Error("authentication required");
    });
    const router = createAppRouter(createMemoryHistory());

    await router.push("/c/123?view=latest");

    expect(session.bootstrap).toHaveBeenCalledOnce();
    expect(router.currentRoute.value.fullPath).toBe(
      "/login?redirect=/c/123?view=latest",
    );
  });

  it("keeps unknown retryable failures off anonymous redirects", async () => {
    const session = useSessionStore();
    vi.spyOn(session, "bootstrap").mockRejectedValue(new Error("unavailable"));
    const router = createAppRouter(createMemoryHistory());

    await router.push("/c/123");

    expect(session.status).toBe("unknown");
    expect(router.currentRoute.value.name).toBe("conversation");
  });

  it("redirects authenticated users away from auth pages", async () => {
    useSessionStore().acceptAuthenticated(AUTHENTICATED);
    const router = createAppRouter(createMemoryHistory());

    await router.push({ name: "login", query: { redirect: "/c/123" } });
    expect(router.currentRoute.value.fullPath).toBe("/c/123");

    await router.push({ name: "register", query: { redirect: "//evil.example" } });
    expect(router.currentRoute.value.fullPath).toBe("/");
  });

  it("routes invalid conversation IDs and unknown paths to not-found for authenticated users and login for anonymous users", async () => {
    useSessionStore().acceptAuthenticated(AUTHENTICATED);
    const authedRouter = createAppRouter(createMemoryHistory());

    await authedRouter.push("/c/abc");
    expect(authedRouter.currentRoute.value.name).toBe("not-found");

    await authedRouter.push("/does/not/exist");
    expect(authedRouter.currentRoute.value.name).toBe("not-found");

    createFakeStoreHarness();
    const anonSession = useSessionStore();
    anonSession.markAnonymous();
    const anonRouter = createAppRouter(createMemoryHistory());

    await anonRouter.push("/does/not/exist");
    expect(anonRouter.currentRoute.value.name).toBe("login");
  });
});
