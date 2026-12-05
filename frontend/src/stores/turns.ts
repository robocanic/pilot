import { defineStore } from "pinia";

import { type ApiClient, apiClient } from "@/api";
import type { EntityId, TurnResponse, TurnUsage } from "@/types";

type TurnStoreState = {
  itemsByConversation: Record<EntityId, readonly TurnResponse[]>;
  liveUsageByConversation: Record<EntityId, Record<EntityId, TurnUsage>>;
};

export const useTurnStore = defineStore("turns", {
  state: (): TurnStoreState => ({
    itemsByConversation: {},
    liveUsageByConversation: {},
  }),
  getters: {
    forConversation:
      (state) =>
      (conversationId: EntityId): readonly TurnResponse[] =>
        state.itemsByConversation[conversationId] ?? [],
    latestActiveTurn:
      (state) =>
      (
        conversationId: EntityId,
        requestMessageId?: EntityId,
      ): TurnResponse | null => {
        const items = state.itemsByConversation[conversationId] ?? [];
        const reversed = [...items].reverse();
        if (requestMessageId !== undefined) {
          return (
            reversed.find(
              (turn) =>
                turn.is_active && turn.request_message_id === requestMessageId,
            ) ?? null
          );
        }
        return (
          reversed.find(
            (turn) => turn.is_active && turn.turn_status === "running",
          ) ??
          reversed.find((turn) => turn.is_active) ??
          null
        );
      },
    usageByRequestMessageId:
      (state) =>
      (conversationId: EntityId): Readonly<Record<EntityId, TurnUsage>> =>
        collectUsageByRequestMessageId(
          state.itemsByConversation[conversationId] ?? [],
          state.liveUsageByConversation[conversationId],
        ),
    totalUsageForConversation:
      (state) =>
      (conversationId: EntityId): TurnUsage | null =>
        sumTurnUsages(
          collectUsageByRequestMessageId(
            state.itemsByConversation[conversationId] ?? [],
            state.liveUsageByConversation[conversationId],
          ),
        ),
  },
  actions: {
    async loadForConversation(
      conversationId: EntityId,
      api: ApiClient = apiClient,
    ): Promise<void> {
      const result = await api.listTurns(conversationId);
      this.itemsByConversation[conversationId] = [...result.items].sort(compareTurns);
      delete this.liveUsageByConversation[conversationId];
    },
    upsertTurn(turn: TurnResponse): void {
      const current = this.itemsByConversation[turn.conversation_id] ?? [];
      const updated = current
        .filter((item) => item.id !== turn.id)
        .map((item) =>
          turn.is_active &&
          item.is_active &&
          item.request_message_id === turn.request_message_id
            ? { ...item, is_active: false }
            : item,
        );
      this.itemsByConversation[turn.conversation_id] = [...updated, turn].sort(
        compareTurns,
      );
    },
    updateUsage(
      conversationId: EntityId,
      requestMessageId: EntityId,
      usage: TurnUsage,
    ): void {
      const existing = this.liveUsageByConversation[conversationId] ?? {};
      this.liveUsageByConversation[conversationId] = {
        ...existing,
        [requestMessageId]: usage,
      };
    },
    clearConversation(conversationId: EntityId): void {
      delete this.itemsByConversation[conversationId];
      delete this.liveUsageByConversation[conversationId];
    },
    clearAll(): void {
      this.itemsByConversation = {};
      this.liveUsageByConversation = {};
    },
  },
});

function collectUsageByRequestMessageId(
  items: readonly TurnResponse[],
  live: Readonly<Record<EntityId, TurnUsage>> | undefined,
): Readonly<Record<EntityId, TurnUsage>> {
  const result: Record<EntityId, TurnUsage> = {};
  for (const turn of items) {
    if (turn.is_active && turn.usage !== null) {
      result[turn.request_message_id] = turn.usage;
    }
  }
  if (live !== undefined) {
    for (const [requestMessageId, usage] of Object.entries(live)) {
      result[requestMessageId] = usage;
    }
  }
  return result;
}

function sumTurnUsages(
  usageMap: Readonly<Record<EntityId, TurnUsage>>,
): TurnUsage | null {
  const values = Object.values(usageMap);
  if (values.length === 0) {
    return null;
  }
  let inputTokens = 0;
  let outputTokens = 0;
  let totalTokens = 0;
  for (const usage of values) {
    inputTokens += usage.input_tokens;
    outputTokens += usage.output_tokens;
    totalTokens += usage.total_tokens;
  }
  return {
    input_tokens: inputTokens,
    output_tokens: outputTokens,
    total_tokens: totalTokens,
  };
}

function compareTurns(left: TurnResponse, right: TurnResponse): number {
  const byNo = compareDecimalStrings(left.turn_no, right.turn_no);
  if (byNo !== 0) {
    return byNo;
  }
  return left.attempt_no - right.attempt_no;
}

function compareDecimalStrings(left: string, right: string): number {
  if (left.length !== right.length) {
    return left.length - right.length;
  }
  return left.localeCompare(right);
}
