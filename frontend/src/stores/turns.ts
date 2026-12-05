import { defineStore } from "pinia";

import { type ApiClient, apiClient } from "@/api";
import { resolveUserError } from "@/errors";
import type {
  EntityId,
  LoopCompletedData,
  LoopFailedData,
  OpaqueCursor,
  TurnListResponse,
  TurnResponse,
  TurnStepMessageResponse,
  TurnUsage,
} from "@/types";

export const MAX_CACHED_CONVERSATIONS = 10;

export type TurnViewModel = TurnResponse &
  Readonly<{
    messages: readonly TurnStepMessageResponse[];
    messagesLoaded: boolean;
  }>;

type ConversationTurnsBucket = {
  items: TurnViewModel[];
  nextCursor: OpaqueCursor | null;
  activeTurnId: EntityId | null;
  loadingInitial: boolean;
  loadingOlder: boolean;
  loadingMessages: boolean;
  messagesError: string | null;
  failedMessageTurnIds: EntityId[];
  requestVersion: number;
};

type TurnStoreState = {
  buckets: Record<EntityId, ConversationTurnsBucket>;
  accessOrder: EntityId[];
  activeLoadGeneration: number;
  clearGeneration: number;
};

function createEmptyBucket(): ConversationTurnsBucket {
  return {
    items: [],
    nextCursor: null,
    activeTurnId: null,
    loadingInitial: false,
    loadingOlder: false,
    loadingMessages: false,
    messagesError: null,
    failedMessageTurnIds: [],
    requestVersion: 0,
  };
}

export const useTurnStore = defineStore("turns", {
  state: (): TurnStoreState => ({
    buckets: {},
    accessOrder: [],
    activeLoadGeneration: 0,
    clearGeneration: 0,
  }),
  getters: {
    forConversation:
      (state) =>
      (conversationId: EntityId): readonly TurnViewModel[] =>
        state.buckets[conversationId]?.items ?? [],
    hasMoreForConversation:
      (state) =>
      (conversationId: EntityId): boolean =>
        (state.buckets[conversationId]?.nextCursor ?? null) !== null,
    isLoadingInitial:
      (state) =>
      (conversationId: EntityId): boolean =>
        state.buckets[conversationId]?.loadingInitial ?? false,
    isLoadingOlder:
      (state) =>
      (conversationId: EntityId): boolean =>
        state.buckets[conversationId]?.loadingOlder ?? false,
    activeTurnIdForConversation:
      (state) =>
      (conversationId: EntityId): EntityId | null =>
        state.buckets[conversationId]?.activeTurnId ?? null,
    messagesErrorForConversation:
      (state) =>
      (conversationId: EntityId): string | null =>
        state.buckets[conversationId]?.messagesError ?? null,
  },
  actions: {
    ensureBucket(conversationId: EntityId): ConversationTurnsBucket {
      const existing = this.buckets[conversationId];
      if (existing !== undefined) {
        this.touchBucket(conversationId);
        return existing;
      }
      this.buckets[conversationId] = createEmptyBucket();
      this.touchBucket(conversationId);
      this.evictIfNeeded(conversationId);
      const created = this.buckets[conversationId];
      if (created === undefined) {
        throw new Error("Failed to initialize turn bucket.");
      }
      return created;
    },
    touchBucket(conversationId: EntityId): void {
      this.accessOrder = [
        ...this.accessOrder.filter((id) => id !== conversationId),
        conversationId,
      ];
    },
    evictIfNeeded(protectedConversationId: EntityId): void {
      const cachedIds = Object.keys(this.buckets);
      if (cachedIds.length <= MAX_CACHED_CONVERSATIONS) {
        return;
      }
      let remaining = cachedIds.length;
      const nextOrder: EntityId[] = [];
      for (const id of this.accessOrder) {
        const bucket = this.buckets[id];
        if (bucket === undefined) {
          continue;
        }
        const isProtected =
          id === protectedConversationId ||
          bucket.activeTurnId !== null ||
          bucket.loadingInitial ||
          bucket.loadingOlder ||
          bucket.loadingMessages ||
          bucket.items.some((item) => item.turn_status === "running");
        if (remaining > MAX_CACHED_CONVERSATIONS && !isProtected) {
          bucket.requestVersion += 1;
          delete this.buckets[id];
          remaining -= 1;
          continue;
        }
        nextOrder.push(id);
      }
      this.accessOrder = nextOrder;
    },
    async loadLatest(
      conversationId: EntityId,
      api: ApiClient = apiClient,
    ): Promise<TurnListResponse> {
      const bucket = this.ensureBucket(conversationId);
      const loadGen = ++this.activeLoadGeneration;
      const bucketVersion = ++bucket.requestVersion;
      bucket.loadingInitial = true;
      bucket.messagesError = null;
      bucket.failedMessageTurnIds = [];
      try {
        const result = await api.listTurns(conversationId);
        const currentBucket = this.buckets[conversationId];
        if (
          loadGen !== this.activeLoadGeneration ||
          currentBucket === undefined ||
          currentBucket.requestVersion !== bucketVersion
        ) {
          if (
            currentBucket !== undefined &&
            currentBucket.requestVersion === bucketVersion
          ) {
            currentBucket.loadingInitial = false;
          }
          return result;
        }
        currentBucket.items = result.items
          .map((turn) => toTurnViewModel(turn, [], false))
          .sort(compareTurns);
        currentBucket.nextCursor = result.next_cursor;
        currentBucket.activeTurnId = result.active_turn_id;
        currentBucket.loadingInitial = false;
        if (result.items.length > 0) {
          const turnIds = result.items.map((item) => item.id);
          void this.hydrateTurnMessages(
            conversationId,
            turnIds,
            loadGen,
            bucketVersion,
            api,
          );
        }
        return result;
      } catch (error: unknown) {
        const currentBucket = this.buckets[conversationId];
        if (
          currentBucket !== undefined &&
          currentBucket.requestVersion === bucketVersion
        ) {
          currentBucket.loadingInitial = false;
        }
        throw error;
      }
    },
    async loadOlder(
      conversationId: EntityId,
      api: ApiClient = apiClient,
    ): Promise<void> {
      const bucket = this.buckets[conversationId];
      if (
        bucket === undefined ||
        bucket.loadingOlder ||
        bucket.nextCursor === null
      ) {
        return;
      }
      this.touchBucket(conversationId);
      const cursor = bucket.nextCursor;
      const loadGen = this.activeLoadGeneration;
      const bucketVersion = bucket.requestVersion;
      bucket.loadingOlder = true;
      try {
        const result = await api.listTurns(conversationId, { cursor });
        const currentBucket = this.buckets[conversationId];
        if (
          loadGen !== this.activeLoadGeneration ||
          currentBucket === undefined ||
          currentBucket.requestVersion !== bucketVersion
        ) {
          if (
            currentBucket !== undefined &&
            currentBucket.requestVersion === bucketVersion
          ) {
            currentBucket.loadingOlder = false;
          }
          return;
        }
        const knownIds = new Set(currentBucket.items.map((item) => item.id));
        const olderTurns = result.items
          .filter((item) => !knownIds.has(item.id))
          .map((turn) => toTurnViewModel(turn, [], false));
        currentBucket.items = [...olderTurns, ...currentBucket.items].sort(
          compareTurns,
        );
        currentBucket.nextCursor = result.next_cursor;
        currentBucket.loadingOlder = false;
        if (olderTurns.length > 0) {
          const olderTurnIds = olderTurns.map((item) => item.id);
          void this.hydrateTurnMessages(
            conversationId,
            olderTurnIds,
            loadGen,
            bucketVersion,
            api,
          );
        }
      } catch (error: unknown) {
        const currentBucket = this.buckets[conversationId];
        if (
          currentBucket !== undefined &&
          currentBucket.requestVersion === bucketVersion
        ) {
          currentBucket.loadingOlder = false;
        }
        throw error;
      }
    },
    async hydrateTurnMessages(
      conversationId: EntityId,
      turnIds: readonly EntityId[],
      expectedLoadGen: number,
      expectedBucketVersion: number,
      api: ApiClient = apiClient,
    ): Promise<void> {
      if (turnIds.length === 0) {
        return;
      }
      const bucket = this.buckets[conversationId];
      if (
        bucket === undefined ||
        expectedLoadGen !== this.activeLoadGeneration ||
        bucket.requestVersion !== expectedBucketVersion
      ) {
        return;
      }
      bucket.loadingMessages = true;
      bucket.messagesError = null;
      try {
        const response = await api.listTurnMessages(conversationId, turnIds);
        const currentBucket = this.buckets[conversationId];
        if (
          expectedLoadGen !== this.activeLoadGeneration ||
          currentBucket === undefined ||
          currentBucket.requestVersion !== expectedBucketVersion
        ) {
          return;
        }
        const byTurnId = new Map<EntityId, TurnStepMessageResponse[]>();
        for (const message of response.items) {
          const list = byTurnId.get(message.turn_id) ?? [];
          list.push(message);
          byTurnId.set(message.turn_id, list);
        }
        const requestedIds = new Set(turnIds);
        currentBucket.items = currentBucket.items.map((turn) => {
          if (!requestedIds.has(turn.id)) {
            return turn;
          }
          const incoming = byTurnId.get(turn.id) ?? [];
          return {
            ...turn,
            messages: mergeStepMessages(turn.messages, incoming),
            messagesLoaded: true,
          };
        });
        currentBucket.failedMessageTurnIds =
          currentBucket.failedMessageTurnIds.filter(
            (id) => !requestedIds.has(id),
          );
        if (currentBucket.failedMessageTurnIds.length === 0) {
          currentBucket.messagesError = null;
        }
        currentBucket.loadingMessages = false;
      } catch (error: unknown) {
        const currentBucket = this.buckets[conversationId];
        if (
          expectedLoadGen === this.activeLoadGeneration &&
          currentBucket !== undefined &&
          currentBucket.requestVersion === expectedBucketVersion
        ) {
          currentBucket.loadingMessages = false;
          currentBucket.messagesError = resolveUserError(
            error,
            "turn_messages",
          ).message;
          const mergedIds = new Set([
            ...currentBucket.failedMessageTurnIds,
            ...turnIds,
          ]);
          currentBucket.failedMessageTurnIds = [...mergedIds];
        }
      }
    },
    async retryHydrateTurnMessages(
      conversationId: EntityId,
      api: ApiClient = apiClient,
    ): Promise<void> {
      const bucket = this.buckets[conversationId];
      if (bucket === undefined || bucket.loadingMessages) {
        return;
      }
      const turnIds =
        bucket.failedMessageTurnIds.length > 0
          ? [...bucket.failedMessageTurnIds]
          : bucket.items
              .filter((turn) => !turn.messagesLoaded)
              .map((turn) => turn.id);
      if (turnIds.length === 0) {
        bucket.messagesError = null;
        return;
      }
      await this.hydrateTurnMessages(
        conversationId,
        turnIds,
        this.activeLoadGeneration,
        bucket.requestVersion,
        api,
      );
    },
    async reloadTurn(
      conversationId: EntityId,
      turnId: EntityId,
      api: ApiClient = apiClient,
    ): Promise<TurnViewModel | null> {
      const bucket = this.ensureBucket(conversationId);
      const clearGen = this.clearGeneration;
      const bucketVersion = bucket.requestVersion;
      const [turn, messagesResult] = await Promise.all([
        api.getTurn(conversationId, turnId),
        api.listTurnMessages(conversationId, [turnId]),
      ]);
      const currentBucket = this.buckets[conversationId];
      if (
        clearGen !== this.clearGeneration ||
        currentBucket === undefined ||
        currentBucket.requestVersion !== bucketVersion
      ) {
        return null;
      }
      const turnMessages = messagesResult.items
        .filter((item) => item.turn_id === turnId)
        .sort(compareStepMessages);
      const viewModel = toTurnViewModel(turn, turnMessages, true);
      currentBucket.items = [
        ...currentBucket.items.filter((item) => item.id !== turn.id),
        viewModel,
      ].sort(compareTurns);
      if (turn.turn_status === "running" && turn.is_active) {
        currentBucket.activeTurnId = turn.id;
      } else if (currentBucket.activeTurnId === turn.id) {
        currentBucket.activeTurnId = null;
      }
      return viewModel;
    },
    upsertTurn(turn: TurnResponse): void {
      const bucket = this.ensureBucket(turn.conversation_id);
      const existing = bucket.items.find((item) => item.id === turn.id);
      const messages = existing?.messages ?? [];
      const messagesLoaded =
        existing?.messagesLoaded ??
        (turn.turn_status === "running" &&
          turn.model_calls === 0 &&
          turn.tool_calls === 0);
      const viewModel = toTurnViewModel(turn, messages, messagesLoaded);
      const updated = bucket.items
        .filter((item) => item.id !== turn.id)
        .map((item) =>
          turn.is_active &&
          item.is_active &&
          item.request_message_id === turn.request_message_id
            ? { ...item, is_active: false }
            : item,
        );
      bucket.items = [...updated, viewModel].sort(compareTurns);
      if (turn.turn_status === "running" && turn.is_active) {
        bucket.activeTurnId = turn.id;
      } else if (bucket.activeTurnId === turn.id) {
        bucket.activeTurnId = null;
      }
    },
    appendStepMessage(
      conversationId: EntityId,
      turnId: EntityId,
      message: TurnStepMessageResponse,
    ): void {
      const bucket = this.buckets[conversationId];
      if (bucket === undefined) {
        return;
      }
      bucket.items = bucket.items.map((turn) =>
        turn.id === turnId
          ? {
              ...turn,
              messages: mergeStepMessages(turn.messages, [message]),
            }
          : turn,
      );
    },
    applyTurnUsage(
      conversationId: EntityId,
      turnId: EntityId,
      usage: TurnUsage,
    ): void {
      const bucket = this.buckets[conversationId];
      if (bucket === undefined) {
        return;
      }
      bucket.items = bucket.items.map((turn) =>
        turn.id === turnId ? { ...turn, usage } : turn,
      );
    },
    markTurnCompleted(
      conversationId: EntityId,
      turnId: EntityId,
      data: LoopCompletedData,
    ): void {
      const bucket = this.buckets[conversationId];
      if (bucket === undefined) {
        return;
      }
      bucket.items = bucket.items.map((turn) => {
        if (turn.id !== turnId) {
          return turn;
        }
        const finalMessage =
          turn.messages.find(
            (message) =>
              message.id === data.final_message_id &&
              message.role === "assistant" &&
              message.tool_calls === null,
          ) ?? turn.final_message;
        return {
          ...turn,
          turn_status: "completed",
          final_message_id: data.final_message_id,
          final_message: finalMessage,
          usage: data.usage ?? turn.usage,
          model_calls: data.model_calls,
          tool_calls: data.tool_calls,
          first_token_at: data.first_token_at,
          finished_at: data.finished_at,
          error: null,
          messagesLoaded: true,
        };
      });
      if (bucket.activeTurnId === turnId) {
        bucket.activeTurnId = null;
      }
    },
    markTurnFailed(
      conversationId: EntityId,
      turnId: EntityId,
      data: LoopFailedData,
    ): void {
      const bucket = this.buckets[conversationId];
      if (bucket === undefined) {
        return;
      }
      bucket.items = bucket.items.map((turn) =>
        turn.id === turnId
          ? {
              ...turn,
              turn_status: "failed",
              usage: data.usage ?? turn.usage,
              model_calls: data.model_calls,
              tool_calls: data.tool_calls,
              first_token_at: data.first_token_at,
              finished_at: data.finished_at,
              error: { code: data.code, message: data.message },
            }
          : turn,
      );
      if (bucket.activeTurnId === turnId) {
        bucket.activeTurnId = null;
      }
    },
    clearConversation(conversationId: EntityId): void {
      const existing = this.buckets[conversationId];
      if (existing !== undefined) {
        existing.requestVersion += 1;
      }
      delete this.buckets[conversationId];
      this.accessOrder = this.accessOrder.filter((id) => id !== conversationId);
    },
    clearAll(): void {
      this.clearGeneration += 1;
      this.activeLoadGeneration += 1;
      this.buckets = {};
      this.accessOrder = [];
    },
  },
});

function toTurnViewModel(
  turn: TurnResponse,
  messages: readonly TurnStepMessageResponse[],
  messagesLoaded: boolean,
): TurnViewModel {
  return {
    ...turn,
    messages,
    messagesLoaded,
  };
}

function mergeStepMessages(
  existing: readonly TurnStepMessageResponse[],
  incoming: readonly TurnStepMessageResponse[],
): readonly TurnStepMessageResponse[] {
  const byId = new Map<EntityId, TurnStepMessageResponse>();
  for (const message of existing) {
    byId.set(message.id, message);
  }
  for (const message of incoming) {
    if (!byId.has(message.id)) {
      byId.set(message.id, message);
    }
  }
  return [...byId.values()].sort(compareStepMessages);
}

function compareStepMessages(
  left: TurnStepMessageResponse,
  right: TurnStepMessageResponse,
): number {
  const bySeq = compareDecimalStrings(left.sequence_no, right.sequence_no);
  if (bySeq !== 0) {
    return bySeq;
  }
  return compareDecimalStrings(left.id, right.id);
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
