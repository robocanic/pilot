import { computed, ref, type ComputedRef, type Ref } from "vue";
import {
  type RouteLocationNormalizedLoaded,
  type Router,
  useRoute,
  useRouter,
} from "vue-router";

import { useConversationStreaming } from "@/composables";
import {
  type StreamingAssistant,
  type ToolDisplay,
  type TurnViewModel,
  useConversationStore,
  useConversationStreamStore,
  useSessionStore,
  useTurnStore,
} from "@/stores";
import type {
  ConversationResponse,
  ConversationSummary,
  EntityId,
} from "@/types";

export type WorkspaceStatus = Readonly<{
  kind: "running" | "reconnecting" | "recovery" | "error";
  message: string;
  actionLabel?: string;
}>;

export type ConversationWorkspace = Readonly<{
  conversations: ComputedRef<readonly ConversationSummary[]>;
  current: ComputedRef<ConversationResponse | null>;
  turns: ComputedRef<readonly TurnViewModel[]>;
  activeTurnId: ComputedRef<EntityId | null>;
  streamingMessages: ComputedRef<readonly StreamingAssistant[]>;
  tools: ComputedRef<readonly ToolDisplay[]>;
  loadingConversations: ComputedRef<boolean>;
  loadingTurns: ComputedRef<boolean>;
  loadingOlderTurns: ComputedRef<boolean>;
  hasMoreConversations: ComputedRef<boolean>;
  hasMoreTurns: ComputedRef<boolean>;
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
  loadOlderTurns: () => Promise<void>;
  sendMessage: (content: string) => Promise<void>;
  recoverStream: () => Promise<void>;
  enterDraft: () => void;
  disconnect: () => void;
}>;

export function useConversationWorkspace(
  router: Router = useRouter(),
  route: RouteLocationNormalizedLoaded = useRoute(),
): ConversationWorkspace {
  const session = useSessionStore();
  const conversations = useConversationStore();
  const turns = useTurnStore();
  const stream = useConversationStreamStore();
  const streaming = useConversationStreaming();
  const actionError = ref<string | null>(null);
  const submitting = ref(false);
  let latestNavigationToken = 0;
  let navigationQueue: Promise<void> = Promise.resolve();
  let skipNextOpenConversationId: EntityId | null = null;

  const currentId = computed(() => conversations.current?.id ?? null);
  const activeTurnId = computed<EntityId | null>(() =>
    stream.isRunning && stream.stream !== null
      ? stream.stream.turnId
      : conversations.current?.active_turn_id ?? null,
  );
  const streamingMessages = computed(() =>
    stream.isRunning ? stream.stream?.streamingMessages ?? [] : [],
  );
  const tools = computed(() => (stream.isRunning ? stream.stream?.tools ?? [] : []));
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
    if (skipNextOpenConversationId === conversationId) {
      skipNextOpenConversationId = null;
      return Promise.resolve();
    }
    skipNextOpenConversationId = null;
    const token = ++latestNavigationToken;
    actionError.value = null;
    const operation = navigationQueue.then(async () => {
      if (token !== latestNavigationToken) {
        return;
      }
      if (
        conversations.current?.id === conversationId &&
        (conversations.current.agent_status !== "running" ||
          (stream.stream?.conversationId === conversationId && stream.isRunning))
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
    skipNextOpenConversationId = null;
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
      turns.clearConversation(conversationId);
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

  async function loadOlderTurns(): Promise<void> {
    actionError.value = null;
    try {
      await streaming.loadOlderTurns();
    } catch (error: unknown) {
      actionError.value = describeError(error, "无法加载更早对话。");
    }
  }

  async function sendMessage(content: string): Promise<void> {
    if (!inputEnabled.value) {
      actionError.value = "请等待当前回复完成后再发送消息。";
      throw new Error(actionError.value);
    }
    submitting.value = true;
    actionError.value = null;
    const wasDraft = conversations.current === null;
    try {
      const submission = await streaming.send(content);
      if (wasDraft) {
        skipNextOpenConversationId = submission.conversation.id;
        await router.replace(conversationPath(submission.conversation.id));
      }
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
    skipNextOpenConversationId = null;
    await openConversation(id);
  }

  function invalidateNavigation(): void {
    latestNavigationToken += 1;
    streaming.disconnect();
  }

  function enterDraft(): void {
    invalidateNavigation();
    actionError.value = null;
    conversations.clearCurrent();
  }

  return {
    conversations: computed(() => conversations.items),
    current: computed(() => conversations.current),
    turns: streaming.turns,
    activeTurnId,
    streamingMessages,
    tools,
    loadingConversations: computed(() => conversations.loading),
    loadingTurns: streaming.loadingTurns,
    loadingOlderTurns: streaming.loadingOlderTurns,
    hasMoreConversations: computed(() => conversations.nextCursor !== null),
    hasMoreTurns: streaming.hasMoreTurns,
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
    loadOlderTurns,
    sendMessage,
    recoverStream,
    enterDraft,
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
