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
  ValidationError,
} from "@/types";

import { useConversationStore } from "./conversations";
import { useMessageStore } from "./messages";
import {
  type BaseSnapshotStorage,
  SessionSnapshotStorage,
  StreamSnapshotRepository,
  streamSnapshotRepository,
} from "./snapshot";
import {
  type ConversationStreamState,
  createConversationStreamState,
  reduceStreamEvent,
  type StreamEffect,
} from "./stream-reducer";

export type ConnectionState =
  | "disconnected"
  | "connecting"
  | "connected"
  | "reconnecting";

export class ConversationStreamRuntime {
  public readonly api: ApiClient;
  public readonly eventStreams: BaseEventStreamClient;
  public readonly snapshots: StreamSnapshotRepository;

  public constructor(
    api: ApiClient,
    eventStreams: BaseEventStreamClient,
    snapshots: StreamSnapshotRepository,
  ) {
    this.api = api;
    this.eventStreams = eventStreams;
    this.snapshots = snapshots;
  }
}

type ConversationStreamStoreState = {
  stream: ConversationStreamState | null;
  connectionState: ConnectionState;
  transportError: string | null;
  activeUserId: EntityId | null;
  subscription: BaseStreamSubscription | null;
};

export const defaultConversationStreamRuntime = new ConversationStreamRuntime(
  apiClient,
  eventStreamClient,
  streamSnapshotRepository,
);

export const useConversationStreamStore = defineStore("conversationStream", {
  state: (): ConversationStreamStoreState => ({
    stream: null,
    connectionState: "disconnected",
    transportError: null,
    activeUserId: null,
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
    async submitMessage(
      userId: EntityId,
      conversationId: EntityId,
      content: string,
      clientMessageId: string,
      runtime: ConversationStreamRuntime = defaultConversationStreamRuntime,
    ): Promise<void> {
      this.stop();
      runtime.snapshots.clear(userId, conversationId);
      const result = await runtime.api.submitMessage(conversationId, {
        content,
        client_message_id: clientMessageId,
      });
      const messages = useMessageStore();
      const conversations = useConversationStore();
      messages.acceptUserMessage(result.user_message);
      conversations.current = result.conversation;
      conversations.upsert(result.conversation);
      this.start(
        userId,
        conversationId,
        result.user_message.id,
        result.conversation.events_url,
        runtime,
      );
    },
    start(
      userId: EntityId,
      conversationId: EntityId,
      requestMessageId: EntityId,
      eventsUrl: string,
      runtime: ConversationStreamRuntime = defaultConversationStreamRuntime,
    ): void {
      this.stop();
      runtime.snapshots.clear(userId, conversationId);
      this.activeUserId = userId;
      this.stream = createConversationStreamState(
        conversationId,
        requestMessageId,
        INITIAL_REDIS_STREAM_ID,
      );
      runtime.snapshots.save(userId, this.stream);
      this.open(eventsUrl, runtime);
    },
    resume(
      userId: EntityId,
      conversationId: EntityId,
      requestMessageId: EntityId,
      eventsUrl: string,
      runtime: ConversationStreamRuntime = defaultConversationStreamRuntime,
    ): void {
      this.stop();
      this.activeUserId = userId;
      this.stream =
        runtime.snapshots.restore(userId, conversationId, requestMessageId) ??
        createConversationStreamState(
          conversationId,
          requestMessageId,
          INITIAL_REDIS_STREAM_ID,
        );
      this.open(eventsUrl, runtime);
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
      if (this.stream === null || this.activeUserId === null) {
        return;
      }
      try {
        const reduction = reduceStreamEvent(this.stream, parseIncomingSseEvent(incoming));
        if (!reduction.changed) {
          return;
        }
        this.stream = reduction.state;
        const clearsSnapshot = reduction.effects.some(
          (effect) => effect.type === "clear_snapshot",
        );
        if (clearsSnapshot) {
          runtime.snapshots.clear(this.activeUserId, this.stream.conversationId);
        } else {
          runtime.snapshots.save(this.activeUserId, this.stream);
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
      const messages = useMessageStore();
      const conversations = useConversationStore();
      for (const effect of effects) {
        switch (effect.type) {
          case "persist_message":
            messages.acceptPersistedMessage(effect.message);
            break;
          case "reload_messages":
            void messages.loadAll(this.stream.conversationId, runtime.api).catch(
              (error: unknown) => {
                this.transportError =
                  error instanceof Error ? error.message : "Unable to reload messages.";
              },
            );
            break;
          case "close_stream":
            this.closeSubscription();
            break;
          case "clear_snapshot":
            break;
          case "set_agent_status":
            conversations.setAgentStatus(effect.status);
            break;
        }
      }
    },
    handleCorruptEvent(
      error: unknown,
      runtime: ConversationStreamRuntime = defaultConversationStreamRuntime,
    ): void {
      if (this.stream === null || this.activeUserId === null) {
        return;
      }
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
      runtime.snapshots.clear(this.activeUserId, this.stream.conversationId);
      this.closeSubscription();
      void useMessageStore()
        .loadAll(this.stream.conversationId, runtime.api)
        .catch(() => undefined);
    },
    closeSubscription(): void {
      this.subscription?.close();
      this.subscription = null;
      this.connectionState = "disconnected";
    },
    stop(): void {
      this.closeSubscription();
      this.stream = null;
      this.activeUserId = null;
      this.transportError = null;
    },
  },
});

export function createSnapshotRepository(
  storage: BaseSnapshotStorage,
): StreamSnapshotRepository {
  return new StreamSnapshotRepository(storage);
}
