import type { Router } from "vue-router";

import {
  type ApiClient,
  ApiError,
  apiClient,
  configureBrowserApiAuthentication,
} from "@/api";
import {
  configureSessionEndedHandler,
  useConversationStore,
  useConversationStreamStore,
  useSessionStore,
  useTurnStore,
} from "@/stores";

export type AuthLifecycle = Readonly<{
  endSession: (redirectPath?: string) => Promise<void>;
  handleUnauthorized: () => Promise<void>;
  refreshCsrfToken: () => Promise<string | null>;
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
  client: ApiClient = apiClient,
): AuthLifecycle {
  let ending: Promise<void> | null = null;
  let refreshingCsrf: Promise<string | null> | null = null;

  async function performEnd(redirectPath?: string): Promise<void> {
    const session = useSessionStore();
    useConversationStreamStore().stop();
    useConversationStore().reset();
    useTurnStore().clearAll();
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

  function refreshCsrfToken(): Promise<string | null> {
    if (refreshingCsrf !== null) {
      return refreshingCsrf;
    }
    const operation = (async (): Promise<string | null> => {
      try {
        const result = await client.getBootstrap();
        useSessionStore().acceptAuthenticated(result);
        return result.csrf_token;
      } catch (error: unknown) {
        if (error instanceof ApiError && error.status === 401) {
          await endSession();
        }
        return null;
      }
    })().finally(() => {
      if (refreshingCsrf === operation) {
        refreshingCsrf = null;
      }
    });
    refreshingCsrf = operation;
    return operation;
  }

  return {
    endSession,
    handleUnauthorized: () => endSession(),
    refreshCsrfToken,
  };
}

export function installAuthLifecycle(
  router: Router,
  client: ApiClient = apiClient,
): AuthLifecycle {
  const lifecycle = createAuthLifecycle(router, client);
  configureBrowserApiAuthentication({
    getCsrfToken: () => useSessionStore().csrfToken,
    onUnauthorized: lifecycle.handleUnauthorized,
    refreshCsrfToken: lifecycle.refreshCsrfToken,
  });
  configureSessionEndedHandler(() => lifecycle.endSession("/"));
  return lifecycle;
}
