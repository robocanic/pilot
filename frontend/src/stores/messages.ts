import { defineStore } from "pinia";

import { type ApiClient, ApiError, apiClient } from "@/api";
import type {
  EntityId,
  MessageResponse,
  PublicStreamMessage,
  PublicToolCall,
} from "@/types";

export type DisplayMessage = Readonly<{
  id: EntityId;
  conversation_id: EntityId;
  sequence_no: string;
  role: "user" | "assistant" | "tool";
  content: string | null;
  tool_calls: readonly PublicToolCall[] | null;
  tool_call_id: string | null;
  request_message_id: EntityId | null;
  created_at: string | null;
}>;

type MessageState = {
  byConversation: Record<string, DisplayMessage[]>;
  loadingConversationIds: EntityId[];
  errors: Record<string, string>;
};

export const useMessageStore = defineStore("messages", {
  state: (): MessageState => ({
    byConversation: {},
    loadingConversationIds: [],
    errors: {},
  }),
  getters: {
    forConversation:
      (state) =>
      (conversationId: EntityId): readonly DisplayMessage[] =>
        state.byConversation[conversationId] ?? [],
    latestUserMessageId:
      (state) =>
      (conversationId: EntityId): EntityId | null => {
        const messages = state.byConversation[conversationId] ?? [];
        return [...messages].reverse().find((message) => message.role === "user")?.id ?? null;
      },
  },
  actions: {
    async loadAll(conversationId: EntityId, client: ApiClient = apiClient): Promise<void> {
      if (this.loadingConversationIds.includes(conversationId)) {
        return;
      }
      this.loadingConversationIds.push(conversationId);
      delete this.errors[conversationId];
      try {
        const messages: MessageResponse[] = [];
        let cursor: string | null = null;
        const seenCursors = new Set<string>();
        do {
          const result = await client.listMessages(
            conversationId,
            cursor === null ? { limit: 100 } : { cursor, limit: 100 },
          );
          messages.push(...result.items);
          cursor = result.next_cursor;
          if (cursor !== null) {
            if (seenCursors.has(cursor)) {
              throw new Error("The message pagination cursor repeated.");
            }
            seenCursors.add(cursor);
          }
        } while (cursor !== null);
        this.byConversation[conversationId] = messages.map(toDisplayMessage);
      } catch (error: unknown) {
        this.errors[conversationId] =
          error instanceof ApiError ? error.message : "Unable to load messages.";
        throw error;
      } finally {
        this.loadingConversationIds = this.loadingConversationIds.filter(
          (id) => id !== conversationId,
        );
      }
    },
    acceptUserMessage(message: MessageResponse): void {
      this.upsert(toDisplayMessage(message));
    },
    acceptPersistedMessage(message: PublicStreamMessage): void {
      this.upsert({ ...message, created_at: null });
    },
    upsert(message: DisplayMessage): void {
      const current = this.byConversation[message.conversation_id] ?? [];
      this.byConversation[message.conversation_id] = [
        ...current.filter((item) => item.id !== message.id),
        message,
      ].sort((left, right) => compareDecimalStrings(left.sequence_no, right.sequence_no));
    },
    clear(conversationId: EntityId): void {
      delete this.byConversation[conversationId];
      delete this.errors[conversationId];
    },
    reset(): void {
      this.byConversation = {};
      this.loadingConversationIds = [];
      this.errors = {};
    },
  },
});

function toDisplayMessage(message: MessageResponse): DisplayMessage {
  return message;
}

function compareDecimalStrings(left: string, right: string): number {
  if (left.length !== right.length) {
    return left.length - right.length;
  }
  return left.localeCompare(right);
}
