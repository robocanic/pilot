import { computed, type ComputedRef } from "vue";

import {
  defaultConversationStreamRuntime,
  type TurnViewModel,
  useConversationStore,
  useConversationStreamStore,
  useSessionStore,
  useTurnStore,
} from "@/stores";
import type { EntityId, TurnSubmissionResponse } from "@/types";

export type ConversationStreamingFacade = Readonly<{
  turns: ComputedRef<readonly TurnViewModel[]>;
  hasMoreTurns: ComputedRef<boolean>;
  loadingTurns: ComputedRef<boolean>;
  loadingOlderTurns: ComputedRef<boolean>;
  inputEnabled: ComputedRef<boolean>;
  send: (content: string) => Promise<TurnSubmissionResponse>;
  selectConversation: (conversationId: EntityId) => Promise<void>;
  loadOlderTurns: () => Promise<void>;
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
  const inputEnabled = computed<boolean>(
    () => conversations.inputEnabled && stream.inputEnabled,
  );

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
    const activeTurnId = turnList.active_turn_id ?? conversation.active_turn_id;
    if (conversation.agent_status !== "running" || activeTurnId === null) {
      return;
    }
    const activeTurn = turnStore
      .forConversation(conversationId)
      .find((turn) => turn.id === activeTurnId);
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

  return {
    turns: currentTurns,
    hasMoreTurns,
    loadingTurns,
    loadingOlderTurns,
    inputEnabled,
    send,
    selectConversation,
    loadOlderTurns,
    disconnect: () => stream.stop(),
  };
}

export function createClientMessageId(): string {
  return crypto.randomUUID();
}
