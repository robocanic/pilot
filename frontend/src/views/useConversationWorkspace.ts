import { computed, ref, type ComputedRef, type Ref } from "vue";
import {
  type RouteLocationNormalizedLoaded,
  type Router,
  useRoute,
  useRouter,
} from "vue-router";

import { useConversationStreaming } from "@/composables";
import {
  type DisplayMessage,
  type StreamingAssistant,
  type ToolDisplay,
  useConversationStore,
  useConversationStreamStore,
  useMessageStore,
  useSessionStore,
} from "@/stores";
import type { ConversationResponse, ConversationSummary, EntityId } from "@/types";

export type WorkspaceStatus = Readonly<{
  kind: "running" | "reconnecting" | "failed" | "error";
  message: string;
}>;

export type ConversationWorkspace = Readonly<{
  conversations: ComputedRef<readonly ConversationSummary[]>;
  current: ComputedRef<ConversationResponse | null>;
  messages: ComputedRef<readonly DisplayMessage[]>;
  streamingMessages: ComputedRef<readonly StreamingAssistant[]>;
  tools: ComputedRef<readonly ToolDisplay[]>;
  loadingConversations: ComputedRef<boolean>;
  loadingMessages: ComputedRef<boolean>;
  hasMoreConversations: ComputedRef<boolean>;
  inputEnabled: ComputedRef<boolean>;
  maxMessageLength: ComputedRef<number>;
  status: ComputedRef<WorkspaceStatus | null>;
  actionError: Ref<string | null>;
  submitting: Ref<boolean>;
  initialize: () => Promise<void>;
  openConversation: (conversationId: EntityId) => Promise<void>;
  navigateToConversation: (conversationId: EntityId) => Promise<void>;
  createConversation: () => Promise<void>;
  renameConversation: (conversationId: EntityId, title: string) => Promise<void>;
  removeConversation: (conversationId: EntityId) => Promise<void>;
  loadMore: () => Promise<void>;
  sendMessage: (content: string) => Promise<void>;
  disconnect: () => void;
}>;

export function useConversationWorkspace(
  router: Router = useRouter(),
  route: RouteLocationNormalizedLoaded = useRoute(),
): ConversationWorkspace {
  const session = useSessionStore();
  const conversations = useConversationStore();
  const messageStore = useMessageStore();
  const stream = useConversationStreamStore();
  const streaming = useConversationStreaming();
  const actionError = ref<string | null>(null);
  const submitting = ref(false);
  let latestNavigationToken = 0;
  let navigationQueue: Promise<void> = Promise.resolve();

  const currentId = computed(() => conversations.current?.id ?? null);
  const streamingMessages = computed(
    () => stream.stream?.streamingMessages ?? [],
  );
  const tools = computed(() => stream.stream?.tools ?? []);
  const loadingMessages = computed(() => {
    const id = currentId.value;
    return id !== null && messageStore.loadingConversationIds.includes(id);
  });
  const inputEnabled = computed(
    () =>
      conversations.current !== null &&
      streaming.inputEnabled.value &&
      !submitting.value,
  );
  const maxMessageLength = computed(
    () => session.config?.max_message_length ?? 16_000,
  );
  const status = computed<WorkspaceStatus | null>(() => {
    if (actionError.value !== null) {
      return { kind: "error", message: actionError.value };
    }
    if (stream.connectionState === "reconnecting") {
      return {
        kind: "reconnecting",
        message: stream.transportError ?? "The live response is reconnecting.",
      };
    }
    if (
      stream.stream?.phase === "failed" ||
      conversations.current?.agent_status === "failed"
    ) {
      return {
        kind: "failed",
        message:
          stream.stream?.error?.message ??
          conversations.current?.last_error?.message ??
          "The last response did not complete. You can send another message.",
      };
    }
    if (stream.isRunning || conversations.current?.agent_status === "running") {
      return {
        kind: "running",
        message: "The assistant is working. This conversation accepts one request at a time.",
      };
    }
    return null;
  });

  async function initialize(): Promise<void> {
    actionError.value = null;
    try {
      await session.load();
      await conversations.loadInitial();
      const routeId = readConversationId(route);
      if (routeId !== null) {
        await openConversation(routeId);
        return;
      }
      const recent = conversations.items[0];
      if (recent !== undefined) {
        await router.replace(conversationPath(recent.id));
      }
    } catch (error: unknown) {
      actionError.value = describeError(error, "Unable to open Cloud Harness.");
    }
  }

  function openConversation(conversationId: EntityId): Promise<void> {
    const token = ++latestNavigationToken;
    actionError.value = null;
    const operation = navigationQueue.then(async () => {
      if (token !== latestNavigationToken) {
        return;
      }
      if (
        conversations.current?.id === conversationId &&
        conversations.current.agent_status !== "running"
      ) {
        return;
      }
      try {
        await streaming.selectConversation(conversationId);
      } catch (error: unknown) {
        if (token === latestNavigationToken) {
          actionError.value = describeError(
            error,
            "Unable to open this conversation.",
          );
        }
      } finally {
        if (token !== latestNavigationToken) {
          streaming.disconnect();
        }
      }
    });
    navigationQueue = operation;
    return operation;
  }

  async function navigateToConversation(conversationId: EntityId): Promise<void> {
    await router.push(conversationPath(conversationId));
  }

  async function createConversation(): Promise<void> {
    invalidateNavigation();
    await navigationQueue;
    actionError.value = null;
    try {
      const conversation = await conversations.create();
      await router.push(conversationPath(conversation.id));
    } catch (error: unknown) {
      actionError.value = describeError(error, "Unable to create a conversation.");
    }
  }

  async function renameConversation(
    conversationId: EntityId,
    title: string,
  ): Promise<void> {
    const normalized = title.trim();
    if (normalized.length === 0) {
      actionError.value = "Conversation title cannot be empty.";
      return;
    }
    actionError.value = null;
    try {
      await conversations.rename(conversationId, { title: normalized });
    } catch (error: unknown) {
      actionError.value = describeError(error, "Unable to rename this conversation.");
    }
  }

  async function removeConversation(conversationId: EntityId): Promise<void> {
    actionError.value = null;
    const removedCurrent = conversations.current?.id === conversationId;
    try {
      await conversations.remove(conversationId);
      if (!removedCurrent) {
        return;
      }
      streaming.disconnect();
      const next = conversations.items[0];
      await router.push(next === undefined ? "/" : conversationPath(next.id));
    } catch (error: unknown) {
      actionError.value = describeError(
        error,
        "Unable to delete this conversation. A running conversation must finish first.",
      );
    }
  }

  async function loadMore(): Promise<void> {
    actionError.value = null;
    try {
      await conversations.loadMore();
    } catch (error: unknown) {
      actionError.value = describeError(error, "Unable to load more conversations.");
    }
  }

  async function sendMessage(content: string): Promise<void> {
    if (!inputEnabled.value) {
      actionError.value = "Wait for the current response before sending another message.";
      throw new Error(actionError.value);
    }
    submitting.value = true;
    actionError.value = null;
    try {
      await streaming.send(content);
    } catch (error: unknown) {
      actionError.value = describeError(
        error,
        "Unable to send this message. Your draft has been kept.",
      );
      throw error;
    } finally {
      submitting.value = false;
    }
  }

  function invalidateNavigation(): void {
    latestNavigationToken += 1;
    streaming.disconnect();
  }

  return {
    conversations: computed(() => conversations.items),
    current: computed(() => conversations.current),
    messages: streaming.messages,
    streamingMessages,
    tools,
    loadingConversations: computed(() => conversations.loading),
    loadingMessages,
    hasMoreConversations: computed(() => conversations.nextCursor !== null),
    inputEnabled,
    maxMessageLength,
    status,
    actionError,
    submitting,
    initialize,
    openConversation,
    navigateToConversation,
    createConversation,
    renameConversation,
    removeConversation,
    loadMore,
    sendMessage,
    disconnect: invalidateNavigation,
  };
}

export function readConversationId(
  route: RouteLocationNormalizedLoaded,
): EntityId | null {
  const value = route.params.conversationId;
  return typeof value === "string" && /^[1-9][0-9]*$/u.test(value)
    ? value
    : null;
}

export function conversationPath(conversationId: EntityId): string {
  return `/c/${encodeURIComponent(conversationId)}`;
}

function describeError(error: unknown, fallback: string): string {
  return error instanceof Error && error.message.length > 0 ? error.message : fallback;
}
