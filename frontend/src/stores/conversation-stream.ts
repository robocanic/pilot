import { defineStore } from "pinia";
import { markRaw } from "vue";

import {
  type ApiClient,
  type BaseEventStreamClient,
  type BaseStreamSubscription,
  apiClient,
  eventStreamClient,
} from "@/api";
import {
  INITIAL_REDIS_STREAM_ID,
  type EntityId,
  type IncomingSseEvent,
  parseIncomingSseEvent,
  type TurnSubmissionResponse,
  ValidationError,
} from "@/types";

import { useConversationStore } from "./conversations";
import {
  type ConversationStreamState,
  createConversationStreamState,
  reduceStreamEvent,
  type StreamEffect,
} from "./stream-reducer";
import { useTurnStore } from "./turns";

export type ConnectionState =
  | "disconnected"
  | "connecting"
  | "connected"
  | "reconnecting";

export class ConversationStreamRuntime {
  public readonly api: ApiClient;
  public readonly eventStreams: BaseEventStreamClient;

  public constructor(
    api: ApiClient,
    eventStreams: BaseEventStreamClient,
  ) {
    this.api = api;
    this.eventStreams = eventStreams;
  }
}

type ConversationStreamStoreState = {
  stream: ConversationStreamState | null;
  connectionState: ConnectionState;
  transportError: string | null;
  subscription: BaseStreamSubscription | null;
};

export const defaultConversationStreamRuntime = new ConversationStreamRuntime(
  apiClient,
  eventStreamClient,
);

export const useConversationStreamStore = defineStore("conversationStream", {
  state: (): ConversationStreamStoreState => ({
    stream: null,
    connectionState: "disconnected",
    transportError: null,
    subscription: null,
  }),
  getters: {
    isRunning: (state): boolean =>
      state.stream?.phase === "running" || state.stream?.phase === "completing",
    inputEnabled: (state): boolean =>
      state.stream === null ||
      state.stream.phase === "completed" ||
      state.stream.phase === "failed" ||
      state.stream.phase === "reset",
  },
  actions: {
    async submitTurn(
      conversationId: EntityId | null,
      content: string,
      clientMessageId: string,
      runtime: ConversationStreamRuntime = defaultConversationStreamRuntime,
    ): Promise<TurnSubmissionResponse> {
      this.stop();
      const result = await runtime.api.submitConversationTurn({
        conversation_id: conversationId,
        content,
        client_message_id: clientMessageId,
      });
      const conversations = useConversationStore();
      const turns = useTurnStore();
      turns.upsertTurn(result.turn);
      conversations.current = result.conversation;
      conversations.upsert(result.conversation);
      if (result.turn.turn_status === "running") {
        this.startTurn(
          result.conversation.id,
          result.turn.id,
          result.turn.events_url,
          runtime,
        );
      }
      return result;
    },
    startTurn(
      conversationId: EntityId,
      turnId: EntityId,
      eventsUrl: string,
      runtime: ConversationStreamRuntime = defaultConversationStreamRuntime,
    ): void {
      this.stop();
      this.stream = createConversationStreamState(
        conversationId,
        turnId,
        INITIAL_REDIS_STREAM_ID,
      );
      this.open(eventsUrl, runtime);
    },
    resumeTurn(
      conversationId: EntityId,
      turnId: EntityId,
      eventsUrl: string,
      runtime: ConversationStreamRuntime = defaultConversationStreamRuntime,
    ): void {
      this.startTurn(conversationId, turnId, eventsUrl, runtime);
    },
    open(
      eventsUrl: string,
      runtime: ConversationStreamRuntime = defaultConversationStreamRuntime,
    ): void {
      if (this.stream === null) {
        throw new Error("Cannot open an event stream without active stream state.");
      }
      this.closeSubscription();
      this.connectionState = "connecting";
      this.transportError = null;
      const subscription = runtime.eventStreams.connect(
        eventsUrl,
        this.stream.lastEventId,
        {
          onOpen: () => {
            this.connectionState = "connected";
            this.transportError = null;
          },
          onError: (error) => {
            if (error instanceof ValidationError) {
              this.handleCorruptEvent(error, runtime);
              return;
            }
            this.connectionState = "reconnecting";
            this.transportError = error.message;
          },
          onEvent: (event) => this.consume(event, runtime),
        },
      );
      this.subscription = markRaw(subscription);
    },
    consume(
      incoming: IncomingSseEvent,
      runtime: ConversationStreamRuntime = defaultConversationStreamRuntime,
    ): void {
      if (this.stream === null) {
        return;
      }
      try {
        const previousUsage = this.stream.usage;
        const reduction = reduceStreamEvent(this.stream, parseIncomingSseEvent(incoming));
        if (!reduction.changed) {
          return;
        }
        this.stream = reduction.state;
        if (this.stream.usage !== null && this.stream.usage !== previousUsage) {
          useTurnStore().applyTurnUsage(
            this.stream.conversationId,
            this.stream.turnId,
            this.stream.usage,
          );
        }
        this.applyEffects(reduction.effects, runtime);
      } catch (error: unknown) {
        this.handleCorruptEvent(error, runtime);
      }
    },
    applyEffects(
      effects: readonly StreamEffect[],
      runtime: ConversationStreamRuntime,
    ): void {
      if (this.stream === null) {
        return;
      }
      const conversationId = this.stream.conversationId;
      const turnId = this.stream.turnId;
      const conversations = useConversationStore();
      const turns = useTurnStore();
      let shouldReloadTurn = false;
      let shouldReloadConversation = false;
      for (const effect of effects) {
        switch (effect.type) {
          case "persist_message":
            turns.appendStepMessage(conversationId, turnId, effect.message);
            break;
          case "complete_turn":
            turns.markTurnCompleted(conversationId, turnId, effect.data);
            break;
          case "fail_turn":
            turns.markTurnFailed(conversationId, turnId, effect.data);
            break;
          case "reload_turn":
            shouldReloadTurn = true;
            break;
          case "reload_conversation":
            shouldReloadConversation = true;
            break;
          case "close_stream":
            this.closeSubscription();
            break;
          case "set_agent_status":
            conversations.setAgentStatus(
              effect.status,
              effect.error ?? null,
              conversationId,
            );
            break;
        }
      }
      if (shouldReloadTurn || shouldReloadConversation) {
        this.syncSingleTurnAfterReset(conversationId, turnId, runtime, {
          turn: shouldReloadTurn,
          conversation: shouldReloadConversation,
        });
      }
    },
    handleCorruptEvent(
      error: unknown,
      runtime: ConversationStreamRuntime = defaultConversationStreamRuntime,
    ): void {
      if (this.stream === null) {
        return;
      }
      const conversationId = this.stream.conversationId;
      const turnId = this.stream.turnId;
      const message =
        error instanceof ValidationError
          ? error.message
          : "The event stream emitted an invalid event.";
      this.stream = {
        ...this.stream,
        phase: "reset",
        error: { code: "corrupt_event", message },
        streamingMessages: [],
        tools: [],
      };
      this.transportError = message;
      this.closeSubscription();
      this.syncSingleTurnAfterReset(conversationId, turnId, runtime, {
        turn: true,
        conversation: true,
      });
    },
    syncSingleTurnAfterReset(
      conversationId: EntityId,
      turnId: EntityId,
      runtime: ConversationStreamRuntime,
      options: Readonly<{
        turn: boolean;
        conversation: boolean;
      }>,
    ): void {
      if (options.turn) {
        void useTurnStore()
          .reloadTurn(conversationId, turnId, runtime.api)
          .catch((error: unknown) => {
            this.transportError =
              error instanceof Error ? error.message : "Unable to reload turn.";
          });
      }
      if (options.conversation) {
        void useConversationStore()
          .refresh(conversationId, runtime.api)
          .catch((error: unknown) => {
            this.transportError =
              error instanceof Error
                ? error.message
                : "Unable to reload conversation.";
          });
      }
    },
    closeSubscription(): void {
      this.subscription?.close();
      this.subscription = null;
      this.connectionState = "disconnected";
    },
    stop(): void {
      this.closeSubscription();
      this.stream = null;
      this.transportError = null;
    },
  },
});
