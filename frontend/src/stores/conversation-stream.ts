import { defineStore } from "pinia";

import {
  type ApiClient,
  ApiError,
  type BaseEventStreamClient,
  type BaseStreamSubscription,
  apiClient,
  eventStreamClient,
} from "@/api";
import { resolveCodeError, resolveUserError } from "@/errors";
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
};

export const defaultConversationStreamRuntime = new ConversationStreamRuntime(
  apiClient,
  eventStreamClient,
);

// Non-reactive runtime connection handles kept outside Pinia state.
const activeSubscriptions = new WeakMap<object, BaseStreamSubscription>();
const activeDisconnectProbes = new WeakMap<object, Promise<void>>();

export const useConversationStreamStore = defineStore("conversationStream", {
  state: (): ConversationStreamStoreState => ({
    stream: null,
    connectionState: "disconnected",
    transportError: null,
  }),
  getters: {
    isRunning: (state): boolean =>
      state.stream?.phase === "running" || state.stream?.phase === "completing",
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
      conversations.acceptSubmitted(result.conversation);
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
      const conversationId = this.stream.conversationId;
      const turnId = this.stream.turnId;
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
            this.transportError = resolveCodeError(
              "stream_interrupted",
              "stream",
            ).message;
            void this.probeDisconnect(conversationId, turnId, runtime);
          },
          onEvent: (event) => this.consume(event, runtime),
        },
      );
      activeSubscriptions.set(this, subscription);
    },
    async probeDisconnect(
      conversationId: EntityId,
      turnId: EntityId,
      runtime: ConversationStreamRuntime,
    ): Promise<void> {
      if (activeDisconnectProbes.has(this)) {
        return activeDisconnectProbes.get(this);
      }
      const probe = (async (): Promise<void> => {
        try {
          const turn = await runtime.api.getTurn(conversationId, turnId);
          if (
            this.stream === null ||
            this.stream.conversationId !== conversationId ||
            this.stream.turnId !== turnId
          ) {
            return;
          }
          if (turn.turn_status !== "running") {
            this.closeSubscription();
            this.transportError = null;
            this.stream = {
              ...this.stream,
              phase: turn.turn_status === "completed" ? "completed" : "failed",
              error: turn.error,
              streamingMessages: [],
              tools: [],
            };
            this.syncSingleTurnAfterReset(conversationId, turnId, runtime, {
              turn: true,
              conversation: true,
            });
          }
        } catch (error: unknown) {
          if (
            this.stream === null ||
            this.stream.conversationId !== conversationId ||
            this.stream.turnId !== turnId
          ) {
            return;
          }
          if (error instanceof ApiError && error.status === 401) {
            this.stop();
            return;
          }
          if (error instanceof ApiError && error.status === 404) {
            this.closeSubscription();
            this.transportError = null;
            this.stream = {
              ...this.stream,
              phase: "reset",
              error: {
                code: error.code,
                message: resolveUserError(error, "stream").message,
              },
              streamingMessages: [],
              tools: [],
            };
            void useConversationStore()
              .refresh(conversationId, runtime.api)
              .catch(() => undefined);
          }
        }
      })().finally(() => {
        if (activeDisconnectProbes.get(this) === probe) {
          activeDisconnectProbes.delete(this);
        }
      });
      activeDisconnectProbes.set(this, probe);
      return probe;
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
        const reduction = reduceStreamEvent(
          this.stream,
          parseIncomingSseEvent(incoming),
        );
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
      _error: unknown,
      runtime: ConversationStreamRuntime = defaultConversationStreamRuntime,
    ): void {
      if (this.stream === null) {
        return;
      }
      const conversationId = this.stream.conversationId;
      const turnId = this.stream.turnId;
      const message = resolveCodeError("corrupt_event", "stream").message;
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
            this.transportError = resolveUserError(error, "turn_load").message;
          });
      }
      if (options.conversation) {
        void useConversationStore()
          .refresh(conversationId, runtime.api)
          .catch((error: unknown) => {
            this.transportError = resolveUserError(
              error,
              "conversation_open",
            ).message;
          });
      }
    },
    closeSubscription(): void {
      activeSubscriptions.get(this)?.close();
      activeSubscriptions.delete(this);
      this.connectionState = "disconnected";
    },
    stop(): void {
      this.closeSubscription();
      this.stream = null;
      this.transportError = null;
    },
  },
});
