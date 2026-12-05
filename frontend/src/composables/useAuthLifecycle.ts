import type { Router } from "vue-router";

import { configureBrowserApiAuthentication } from "@/api";
import {
  type StreamSnapshotRepository,
  configureSessionEndedHandler,
  streamSnapshotRepository,
  useConversationStore,
  useConversationStreamStore,
  useMessageStore,
  useSessionStore,
  useTurnStore,
} from "@/stores";

export type AuthLifecycleRuntime = Readonly<{
  snapshots: StreamSnapshotRepository;
}>;

export type AuthLifecycle = Readonly<{
  endSession: (redirectPath?: string) => Promise<void>;
  handleUnauthorized: () => Promise<void>;
}>;

const CONTROL_CHARACTER_PATTERN = /[\u0000-\u001f\u007f]/u;

export function sanitizeRedirect(value: unknown): string {
  if (
    typeof value !== "string" ||
    !value.startsWith("/") ||
    value.startsWith("//") ||
    value.includes("\\") ||
    CONTROL_CHARACTER_PATTERN.test(value)
  ) {
    return "/";
  }
  return value;
}

export function createAuthLifecycle(
  router: Router,
  runtime: AuthLifecycleRuntime = { snapshots: streamSnapshotRepository },
): AuthLifecycle {
  let ending: Promise<void> | null = null;

  async function performEnd(redirectPath?: string): Promise<void> {
    const session = useSessionStore();
    const previousUserId = session.user?.id ?? null;
    useConversationStreamStore().stop();
    useConversationStore().reset();
    useMessageStore().reset();
    useTurnStore().clearAll();
    if (previousUserId !== null) {
      runtime.snapshots.clearUser(previousUserId);
    }
    session.markAnonymous();
    const redirect = sanitizeRedirect(
      redirectPath ?? router.currentRoute.value.fullPath,
    );
    await router.replace({
      name: "login",
      query: redirect === "/" ? {} : { redirect },
    });
  }

  function endSession(redirectPath?: string): Promise<void> {
    if (ending !== null) {
      return ending;
    }
    const operation = performEnd(redirectPath).finally(() => {
      if (ending === operation) {
        ending = null;
      }
    });
    ending = operation;
    return operation;
  }

  return {
    endSession,
    handleUnauthorized: () => endSession(),
  };
}

export function installAuthLifecycle(router: Router): AuthLifecycle {
  const lifecycle = createAuthLifecycle(router);
  configureBrowserApiAuthentication({
    getCsrfToken: () => useSessionStore().csrfToken,
    onUnauthorized: lifecycle.handleUnauthorized,
  });
  configureSessionEndedHandler(() => lifecycle.endSession("/"));
  return lifecycle;
}
