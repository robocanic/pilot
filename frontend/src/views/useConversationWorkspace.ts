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
  useTurnStore,
} from "@/stores";
import type {
  ConversationResponse,
  ConversationSummary,
  EntityId,
  TurnUsage,
} from "@/types";

export type WorkspaceStatus = Readonly<{
  kind: "running" | "reconnecting" | "recovery" | "failed" | "error";
  message: string;
  actionLabel?: string;
}>;

export type ConversationWorkspace = Readonly<{
  conversations: ComputedRef<readonly ConversationSummary[]>;
  current: ComputedRef<ConversationResponse | null>;
  messages: ComputedRef<readonly DisplayMessage[]>;
  activeRequestMessageId: ComputedRef<EntityId | null>;
  streamingMessages: ComputedRef<readonly StreamingAssistant[]>;
  tools: ComputedRef<readonly ToolDisplay[]>;
  turnUsageByRequestId: ComputedRef<Readonly<Record<EntityId, TurnUsage>>>;
  conversationTokenUsage: ComputedRef<TurnUsage | null>;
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
  recoverStream: () => Promise<void>;
  disconnect: () => void;
}>;

export function useConversationWorkspace(
  router: Router = useRouter(),
  route: RouteLocationNormalizedLoaded = useRoute(),
): ConversationWorkspace {
  const session = useSessionStore();
  const conversations = useConversationStore();
  const messageStore = useMessageStore();
  const turns = useTurnStore();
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
  const turnUsageByRequestId = computed<Readonly<Record<EntityId, TurnUsage>>>(() =>
    currentId.value === null ? {} : turns.usageByRequestMessageId(currentId.value),
  );
  const conversationTokenUsage = computed<TurnUsage | null>(() =>
    currentId.value === null ? null : turns.totalUsageForConversation(currentId.value),
  );
  const loadingMessages = computed(() => {
    const id = currentId.value;
    return id !== null && messageStore.loadingConversationIds.includes(id);
  });
  const isDraftConversation = computed(
    () => currentId.value === null && readConversationId(route) === null,
  );
  const inputEnabled = computed(
    () =>
      ((isDraftConversation.value && session.isReady) ||
        (conversations.current !== null && streaming.inputEnabled.value)) &&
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
        message: stream.transportError ?? "正在重新连接实时回复。",
      };
    }
    if (
      stream.stream?.phase === "failed" ||
      conversations.current?.agent_status === "failed"
    ) {
      const message =
        conversations.current?.agent_status === "failed"
          ? conversations.current.last_error?.message ??
            stream.stream?.error?.message ??
            "上一次回复未能完成，你可以重新发送消息。"
          : stream.stream?.error?.message ??
            conversations.current?.last_error?.message ??
            "上一次回复未能完成，你可以重新发送消息。";
      return {
        kind: "failed",
        message,
      };
    }
    if (
      stream.stream?.phase === "reset" &&
      conversations.current?.agent_status === "running"
    ) {
      return {
        kind: "recovery",
        message: "实时流已中断，回复可能仍在后台进行。点击重新连接以同步最新状态。",
        actionLabel: "重新连接流",
      };
    }
    if (stream.isRunning || conversations.current?.agent_status === "running") {
      return {
        kind: "running",
        message: "Pilot 正在处理，本对话暂时只能等待当前回复完成。",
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
      } else {
        conversations.clearCurrent();
      }
    } catch (error: unknown) {
      actionError.value = describeError(error, "无法打开 Pilot。");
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
            "无法打开这个对话。",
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
    conversations.clearCurrent();
    await router.push("/");
  }

  async function renameConversation(
    conversationId: EntityId,
    title: string,
  ): Promise<void> {
    const normalized = title.trim();
    if (normalized.length === 0) {
      actionError.value = "对话标题不能为空。";
      return;
    }
    actionError.value = null;
    try {
      await conversations.rename(conversationId, { title: normalized });
    } catch (error: unknown) {
      actionError.value = describeError(error, "无法重命名这个对话。");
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
        "无法删除这个对话，请先等待当前回复完成。",
      );
    }
  }

  async function loadMore(): Promise<void> {
    actionError.value = null;
    try {
      await conversations.loadMore();
    } catch (error: unknown) {
      actionError.value = describeError(error, "无法加载更多对话。");
    }
  }

  async function sendMessage(content: string): Promise<void> {
    if (!inputEnabled.value) {
      actionError.value = "请等待当前回复完成后再发送消息。";
      throw new Error(actionError.value);
    }
    submitting.value = true;
    actionError.value = null;
    try {
      if (conversations.current === null) {
        const conversation = await conversations.create();
        await router.replace(conversationPath(conversation.id));
      }
      await streaming.send(content);
    } catch (error: unknown) {
      actionError.value = describeError(
        error,
        "消息发送失败，草稿已保留。",
      );
      throw error;
    } finally {
      submitting.value = false;
    }
  }

  async function recoverStream(): Promise<void> {
    const id = currentId.value;
    if (id === null) {
      return;
    }
    await openConversation(id);
  }

  function invalidateNavigation(): void {
    latestNavigationToken += 1;
    streaming.disconnect();
  }

  return {
    conversations: computed(() => conversations.items),
    current: computed(() => conversations.current),
    messages: streaming.messages,
    activeRequestMessageId: computed(
      () => stream.stream?.requestMessageId ?? null,
    ),
    streamingMessages,
    tools,
    turnUsageByRequestId,
    conversationTokenUsage,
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
    recoverStream,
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
