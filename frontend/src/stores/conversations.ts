import { defineStore } from "pinia";

import { type ApiClient, ApiError, apiClient } from "@/api";
import type {
  AgentStatus,
  ConversationError,
  ConversationResponse,
  ConversationSummary,
  ConversationUpdate,
  EntityId,
  OpaqueCursor,
} from "@/types";

type ConversationState = {
  items: ConversationSummary[];
  current: ConversationResponse | null;
  nextCursor: OpaqueCursor | null;
  loading: boolean;
  error: string | null;
};

export const useConversationStore = defineStore("conversations", {
  state: (): ConversationState => ({
    items: [],
    current: null,
    nextCursor: null,
    loading: false,
    error: null,
  }),
  getters: {
    currentId: (state): EntityId | null => state.current?.id ?? null,
    inputEnabled: (state): boolean => state.current?.agent_status !== "running",
  },
  actions: {
    async loadInitial(client: ApiClient = apiClient): Promise<void> {
      this.loading = true;
      this.error = null;
      try {
        const result = await client.listConversations();
        this.items = [...result.items];
        this.nextCursor = result.next_cursor;
      } catch (error: unknown) {
        this.error = mapStoreError(error, "Unable to load conversations.");
        throw error;
      } finally {
        this.loading = false;
      }
    },
    async loadMore(client: ApiClient = apiClient): Promise<void> {
      if (this.nextCursor === null || this.loading) {
        return;
      }
      this.loading = true;
      this.error = null;
      try {
        const result = await client.listConversations({ cursor: this.nextCursor });
        const known = new Set(this.items.map((item) => item.id));
        this.items.push(...result.items.filter((item) => !known.has(item.id)));
        this.nextCursor = result.next_cursor;
      } catch (error: unknown) {
        this.error = mapStoreError(error, "Unable to load more conversations.");
        throw error;
      } finally {
        this.loading = false;
      }
    },
    async select(
      conversationId: EntityId,
      client: ApiClient = apiClient,
    ): Promise<ConversationResponse> {
      const conversation = await client.getConversation(conversationId);
      this.current = conversation;
      this.updateInPlace(conversation);
      return conversation;
    },
    async refresh(
      conversationId: EntityId,
      api: ApiClient = apiClient,
    ): Promise<ConversationResponse | null> {
      const conversation = await api.getConversation(conversationId);
      this.upsert(conversation);
      if (this.current?.id === conversationId) {
        this.current = conversation;
      }
      return conversation;
    },
    async rename(
      conversationId: EntityId,
      input: ConversationUpdate,
      client: ApiClient = apiClient,
    ): Promise<ConversationResponse> {
      const conversation = await client.updateConversation(conversationId, input);
      this.updateInPlace(conversation);
      if (this.current?.id === conversationId) {
        this.current = conversation;
      }
      return conversation;
    },
    async remove(conversationId: EntityId, client: ApiClient = apiClient): Promise<void> {
      await client.deleteConversation(conversationId);
      this.items = this.items.filter((item) => item.id !== conversationId);
      if (this.current?.id === conversationId) {
        this.current = null;
      }
    },
    upsert(conversation: ConversationSummary): void {
      this.items = [
        conversation,
        ...this.items.filter((item) => item.id !== conversation.id),
      ];
    },
    updateInPlace(conversation: ConversationSummary): void {
      const existingIndex = this.items.findIndex(
        (item) => item.id === conversation.id,
      );
      if (existingIndex === -1) {
        this.items = [conversation, ...this.items];
        return;
      }
      this.items = this.items.map((item, index) =>
        index === existingIndex ? conversation : item,
      );
    },
    clearCurrent(): void {
      this.current = null;
    },
    setAgentStatus(
      status: AgentStatus,
      lastError: ConversationError | null = null,
      conversationId?: EntityId,
    ): void {
      const targetId = conversationId ?? this.current?.id ?? null;
      if (targetId === null) {
        return;
      }
      if (this.current !== null && this.current.id === targetId) {
        this.current = {
          ...this.current,
          agent_status: status,
          active_turn_id: status === "running" ? this.current.active_turn_id : null,
          last_error: status === "failed" ? lastError : null,
        };
      }
      this.items = this.items.map((item) =>
        item.id === targetId ? { ...item, agent_status: status } : item,
      );
    },
    reset(): void {
      this.items = [];
      this.current = null;
      this.nextCursor = null;
      this.loading = false;
      this.error = null;
    },
  },
});

function mapStoreError(error: unknown, fallback: string): string {
  return error instanceof ApiError ? error.message : fallback;
}
