import { createPinia, setActivePinia, type Pinia } from "pinia";

import {
  BaseEventSourceConnection,
  BaseEventSourceFactory,
  type EventSourceMessage,
} from "@/api";
import { BaseHttpTransport, type HttpRequest, type HttpResponse } from "@/api/http";
import {
  BaseSnapshotStorage,
  useConversationStore,
  useConversationStreamStore,
  useMessageStore,
  useSessionStore,
  useTurnStore,
} from "@/stores";
import type { AgentEventType, IncomingSseEvent } from "@/types";

export class FakeEventSourceConnection extends BaseEventSourceConnection {
  readonly #openListeners = new Set<() => void>();
  readonly #errorListeners = new Set<() => void>();
  readonly #messageListeners = new Map<
    "message" | AgentEventType,
    Set<(event: EventSourceMessage) => void>
  >();
  public closed = false;

  public override onOpen(listener: () => void): () => void {
    this.#openListeners.add(listener);
    return () => this.#openListeners.delete(listener);
  }

  public override onError(listener: () => void): () => void {
    this.#errorListeners.add(listener);
    return () => this.#errorListeners.delete(listener);
  }

  public override onMessage(
    type: "message" | AgentEventType,
    listener: (event: EventSourceMessage) => void,
  ): () => void {
    const listeners = this.#messageListeners.get(type) ?? new Set();
    listeners.add(listener);
    this.#messageListeners.set(type, listeners);
    return () => listeners.delete(listener);
  }

  public override close(): void {
    this.closed = true;
  }

  public open(): void {
    for (const listener of this.#openListeners) {
      listener();
    }
  }

  public error(): void {
    for (const listener of this.#errorListeners) {
      listener();
    }
  }

  public dispatch(event: IncomingSseEvent): void {
    for (const listener of this.#messageListeners.get(event.eventType) ?? []) {
      listener({ lastEventId: event.eventId, data: event.data });
    }
  }
}

export class FakeEventSourceFactory extends BaseEventSourceFactory {
  public readonly urls: string[] = [];
  public readonly connections: FakeEventSourceConnection[] = [];

  public override create(url: string): BaseEventSourceConnection {
    const connection = new FakeEventSourceConnection();
    this.urls.push(url);
    this.connections.push(connection);
    return connection;
  }

  public latest(): FakeEventSourceConnection {
    const connection = this.connections.at(-1);
    if (connection === undefined) {
      throw new Error("No fake EventSource has been created.");
    }
    return connection;
  }
}

export class FixtureReplay {
  readonly #connection: FakeEventSourceConnection;
  readonly #events: readonly IncomingSseEvent[];
  #position = 0;

  public constructor(
    connection: FakeEventSourceConnection,
    events: readonly IncomingSseEvent[],
  ) {
    this.#connection = connection;
    this.#events = events;
  }

  public step(): void {
    const event = this.#events[this.#position];
    if (event === undefined) {
      throw new Error("Fixture replay is already complete.");
    }
    this.#connection.dispatch(event);
    this.#position += 1;
  }

  public dispatchThrough(checkpoint: number): void {
    while (this.#position <= checkpoint && this.#position < this.#events.length) {
      this.step();
    }
  }

  public replay(index: number): void {
    const event = this.#events[index];
    if (event === undefined) {
      throw new Error("Fixture replay index is out of range.");
    }
    this.#connection.dispatch(event);
  }

  public disconnect(): void {
    this.#connection.error();
  }
}

export class MemorySnapshotStorage extends BaseSnapshotStorage {
  public readonly values = new Map<string, string>();
  public readonly removed: string[] = [];

  public override get(key: string): string | null {
    return this.values.get(key) ?? null;
  }

  public override set(key: string, value: string): void {
    this.values.set(key, value);
  }

  public override remove(key: string): void {
    this.values.delete(key);
    this.removed.push(key);
  }

  public override keys(): readonly string[] {
    return [...this.values.keys()];
  }
}

export class RecordingHttpTransport extends BaseHttpTransport {
  public readonly requests: HttpRequest[] = [];
  readonly #responses: HttpResponse[];

  public constructor(responses: readonly HttpResponse[]) {
    super();
    this.#responses = [...responses];
  }

  public override async request(request: HttpRequest): Promise<HttpResponse> {
    this.requests.push(request);
    const response = this.#responses.shift();
    if (response === undefined) {
      throw new Error("No fake HTTP response remains.");
    }
    return response;
  }
}

export function createFakeStoreHarness(): Readonly<{
  pinia: Pinia;
  session: ReturnType<typeof useSessionStore>;
  conversations: ReturnType<typeof useConversationStore>;
  messages: ReturnType<typeof useMessageStore>;
  turns: ReturnType<typeof useTurnStore>;
  stream: ReturnType<typeof useConversationStreamStore>;
}> {
  const pinia = createPinia();
  setActivePinia(pinia);
  return {
    pinia,
    session: useSessionStore(),
    conversations: useConversationStore(),
    messages: useMessageStore(),
    turns: useTurnStore(),
    stream: useConversationStreamStore(),
  };
}
