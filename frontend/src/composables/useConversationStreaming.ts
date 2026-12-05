import { computed, type ComputedRef } from "vue";

import {
  type ConnectionState,
  defaultConversationStreamRuntime,
  type StreamingAssistant,
  type ToolDisplay,
  type TurnViewModel,
  useConversationStore,
  useConversationStreamStore,
  useSessionStore,
  useTurnStore,
} from "@/stores";
import type { EntityId, TurnSubmissionResponse } from "@/types";

export type ConversationStreamingFacade = Readonly<{
  turns: ComputedRef<readonly TurnViewModel[]>;
  activeTurnId: ComputedRef<EntityId | null>;
  streamingMessages: ComputedRef<readonly StreamingAssistant[]>;
  tools: ComputedRef<readonly ToolDisplay[]>;
  hasMoreTurns: ComputedRef<boolean>;
  loadingTurns: ComputedRef<boolean>;
  loadingOlderTurns: ComputedRef<boolean>;
  messagesError: ComputedRef<string | null>;
  connectionState: ComputedRef<ConnectionState>;
  transportError: ComputedRef<string | null>;
  isRunning: ComputedRef<boolean>;
  isStreamReset: ComputedRef<boolean>;
  inputEnabled: ComputedRef<boolean>;
  isStreamingConversation: (conversationId: EntityId) => boolean;
  send: (content: string) => Promise<TurnSubmissionResponse>;
  selectConversation: (conversationId: EntityId) => Promise<void>;
  loadOlderTurns: () => Promise<void>;
  retryTurnMessages: () => Promise<void>;
  clearConversationTurns: (conversationId: EntityId) => void;
  disconnect: () => void;
}>;

export function useConversationStreaming(): ConversationStreamingFacade {
  const session = useSessionStore();
  const conversations = useConversationStore();
  const turnStore = useTurnStore();
  const stream = useConversationStreamStore();

  const currentTurns = computed<readonly TurnViewModel[]>(() =>
    conversations.current === null
      ? []
      : turnStore.forConversation(conversations.current.id),
  );
  const activeTurnId = computed<EntityId | null>(() => {
    if (stream.isRunning && stream.stream !== null) {
      return stream.stream.turnId;
    }
    const current = conversations.current;
    if (current === null) {
      return null;
    }
    return (
      turnStore.activeTurnIdForConversation(current.id) ??
      current.active_turn_id
    );
  });
  const streamingMessages = computed<readonly StreamingAssistant[]>(() =>
    stream.isRunning ? stream.stream?.streamingMessages ?? [] : [],
  );
  const tools = computed<readonly ToolDisplay[]>(() =>
    stream.isRunning ? stream.stream?.tools ?? [] : [],
  );
  const hasMoreTurns = computed<boolean>(
    () =>
      conversations.current !== null &&
      turnStore.hasMoreForConversation(conversations.current.id),
  );
  const loadingTurns = computed<boolean>(
    () =>
      conversations.current !== null &&
      turnStore.isLoadingInitial(conversations.current.id),
  );
  const loadingOlderTurns = computed<boolean>(
    () =>
      conversations.current !== null &&
      turnStore.isLoadingOlder(conversations.current.id),
  );
  const messagesError = computed<string | null>(() =>
    conversations.current === null
      ? null
      : turnStore.messagesErrorForConversation(conversations.current.id),
  );
  const connectionState = computed<ConnectionState>(
    () => stream.connectionState,
  );
  const transportError = computed<string | null>(() => stream.transportError);
  const isRunning = computed<boolean>(() => stream.isRunning);
  const isStreamReset = computed<boolean>(
    () => stream.stream?.phase === "reset",
  );
  const inputEnabled = computed<boolean>(
    () => conversations.current?.agent_status !== "running" && !stream.isRunning,
  );

  function isStreamingConversation(conversationId: EntityId): boolean {
    return (
      stream.stream?.conversationId === conversationId && stream.isRunning
    );
  }

  async function send(content: string): Promise<TurnSubmissionResponse> {
    if (session.user === null) {
      throw new Error("A session is required before sending a message.");
    }
    return await stream.submitTurn(
      conversations.current?.id ?? null,
      content,
      createClientMessageId(),
    );
  }

  async function selectConversation(conversationId: EntityId): Promise<void> {
    stream.stop();
    const [conversation, turnList] = await Promise.all([
      conversations.select(conversationId),
      turnStore.loadLatest(conversationId),
    ]);
    const nextActiveTurnId =
      turnList.active_turn_id ?? conversation.active_turn_id;
    if (conversation.agent_status !== "running" || nextActiveTurnId === null) {
      return;
    }
    const activeTurn = turnStore
      .forConversation(conversationId)
      .find((turn) => turn.id === nextActiveTurnId);
    if (activeTurn === undefined) {
      return;
    }
    stream.resumeTurn(
      conversationId,
      activeTurn.id,
      activeTurn.events_url,
      defaultConversationStreamRuntime,
    );
  }

  async function loadOlderTurns(): Promise<void> {
    const conversation = conversations.current;
    if (conversation === null) {
      return;
    }
    await turnStore.loadOlder(conversation.id);
  }

  async function retryTurnMessages(): Promise<void> {
    const conversation = conversations.current;
    if (conversation === null) {
      return;
    }
    await turnStore.retryHydrateTurnMessages(conversation.id);
  }

  function clearConversationTurns(conversationId: EntityId): void {
    turnStore.clearConversation(conversationId);
  }

  return {
    turns: currentTurns,
    activeTurnId,
    streamingMessages,
    tools,
    hasMoreTurns,
    loadingTurns,
    loadingOlderTurns,
    messagesError,
    connectionState,
    transportError,
    isRunning,
    isStreamReset,
    inputEnabled,
    isStreamingConversation,
    send,
    selectConversation,
    loadOlderTurns,
    retryTurnMessages,
    clearConversationTurns,
    disconnect: () => stream.stop(),
  };
}

export function createClientMessageId(): string {
  return crypto.randomUUID();
}
