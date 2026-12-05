import { computed, type ComputedRef } from "vue";

import {
  defaultConversationStreamRuntime,
  type DisplayMessage,
  useConversationStore,
  useConversationStreamStore,
  useMessageStore,
  useSessionStore,
  useTurnStore,
} from "@/stores";
import type { EntityId } from "@/types";

export type ConversationStreamingFacade = Readonly<{
  messages: ComputedRef<readonly DisplayMessage[]>;
  inputEnabled: ComputedRef<boolean>;
  send: (content: string) => Promise<void>;
  selectConversation: (conversationId: EntityId) => Promise<void>;
  disconnect: () => void;
}>;

export function useConversationStreaming(): ConversationStreamingFacade {
  const session = useSessionStore();
  const conversations = useConversationStore();
  const messages = useMessageStore();
  const turns = useTurnStore();
  const stream = useConversationStreamStore();

  const currentMessages = computed<readonly DisplayMessage[]>(() =>
    conversations.current === null
      ? []
      : messages.forConversation(conversations.current.id),
  );
  const inputEnabled = computed(
    () => conversations.inputEnabled && stream.inputEnabled,
  );

  async function send(content: string): Promise<void> {
    const user = session.user;
    const conversation = conversations.current;
    if (user === null || conversation === null) {
      throw new Error("A session and conversation are required before sending a message.");
    }
    await stream.submitMessage(
      user.id,
      conversation.id,
      content,
      createClientMessageId(),
    );
  }

  async function selectConversation(conversationId: EntityId): Promise<void> {
    stream.stop();
    const conversation = await conversations.select(conversationId);
    await Promise.all([
      messages.loadAll(conversationId),
      turns.loadForConversation(conversationId),
    ]);
    if (conversation.agent_status !== "running") {
      return;
    }
    const user = session.user;
    const requestMessageId = messages.latestUserMessageId(conversationId);
    if (user === null || requestMessageId === null) {
      throw new Error("A running conversation is missing its local session context.");
    }
    const activeTurn = turns.latestActiveTurn(conversationId, requestMessageId);
    stream.resume(
      user.id,
      conversationId,
      requestMessageId,
      conversation.events_url,
      defaultConversationStreamRuntime,
      activeTurn?.id ?? null,
    );
  }

  return {
    messages: currentMessages,
    inputEnabled,
    send,
    selectConversation,
    disconnect: () => stream.stop(),
  };
}

export function createClientMessageId(): string {
  return crypto.randomUUID();
}
