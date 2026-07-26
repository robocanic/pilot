import {
  HARNESS_EVENT_TYPES,
  type HarnessEventType,
  type IncomingSseEvent,
  type RedisStreamId,
  parseRedisStreamId,
  ValidationError,
} from "@/types";

export type EventSourceMessage = Readonly<{
  lastEventId: string;
  data: string;
}>;

export abstract class BaseEventSourceConnection {
  public abstract onOpen(listener: () => void): () => void;
  public abstract onError(listener: () => void): () => void;
  public abstract onMessage(
    type: "message" | HarnessEventType,
    listener: (event: EventSourceMessage) => void,
  ): () => void;
  public abstract close(): void;
}

export abstract class BaseEventSourceFactory {
  public abstract create(url: string): BaseEventSourceConnection;
}

class BrowserEventSourceConnection extends BaseEventSourceConnection {
  readonly #source: EventSource;

  public constructor(url: string) {
    super();
    this.#source = new EventSource(url, { withCredentials: true });
  }

  public override onOpen(listener: () => void): () => void {
    const handler = (): void => listener();
    this.#source.addEventListener("open", handler);
    return () => this.#source.removeEventListener("open", handler);
  }

  public override onError(listener: () => void): () => void {
    const handler = (): void => listener();
    this.#source.addEventListener("error", handler);
    return () => this.#source.removeEventListener("error", handler);
  }

  public override onMessage(
    type: "message" | HarnessEventType,
    listener: (event: EventSourceMessage) => void,
  ): () => void {
    const handler = (event: Event): void => {
      if (!(event instanceof MessageEvent)) {
        return;
      }
      const data: unknown = event.data;
      if (typeof data !== "string") {
        return;
      }
      listener({ lastEventId: event.lastEventId, data });
    };
    this.#source.addEventListener(type, handler);
    return () => this.#source.removeEventListener(type, handler);
  }

  public override close(): void {
    this.#source.close();
  }
}

export class BrowserEventSourceFactory extends BaseEventSourceFactory {
  public override create(url: string): BaseEventSourceConnection {
    return new BrowserEventSourceConnection(url);
  }
}

export type EventStreamCallbacks = Readonly<{
  onEvent: (event: IncomingSseEvent) => void;
  onOpen: () => void;
  onError: (error: Error) => void;
}>;

export abstract class BaseStreamSubscription {
  public abstract close(): void;
}

export abstract class BaseEventStreamClient {
  public abstract connect(
    eventsUrl: string,
    after: RedisStreamId,
    callbacks: EventStreamCallbacks,
  ): BaseStreamSubscription;
}

class EventStreamSubscription extends BaseStreamSubscription {
  readonly #connection: BaseEventSourceConnection;
  readonly #removeListeners: readonly (() => void)[];
  #closed = false;

  public constructor(
    connection: BaseEventSourceConnection,
    removeListeners: readonly (() => void)[],
  ) {
    super();
    this.#connection = connection;
    this.#removeListeners = removeListeners;
  }

  public override close(): void {
    if (this.#closed) {
      return;
    }
    this.#closed = true;
    for (const removeListener of this.#removeListeners) {
      removeListener();
    }
    this.#connection.close();
  }
}

export class EventStreamClient extends BaseEventStreamClient {
  readonly #factory: BaseEventSourceFactory;

  public constructor(factory: BaseEventSourceFactory) {
    super();
    this.#factory = factory;
  }

  public override connect(
    eventsUrl: string,
    after: RedisStreamId,
    callbacks: EventStreamCallbacks,
  ): BaseStreamSubscription {
    if (!eventsUrl.startsWith("/api/")) {
      throw new ValidationError("events URL must stay under /api");
    }
    const connection = this.#factory.create(appendCursor(eventsUrl, after));
    const removeListeners: (() => void)[] = [
      connection.onOpen(callbacks.onOpen),
      connection.onError(() =>
        callbacks.onError(new Error("The event stream connection was interrupted.")),
      ),
      connection.onMessage("message", (event) =>
        dispatchIncomingEvent("message", event, callbacks),
      ),
    ];
    for (const type of HARNESS_EVENT_TYPES) {
      removeListeners.push(
        connection.onMessage(type, (event) => dispatchIncomingEvent(type, event, callbacks)),
      );
    }
    return new EventStreamSubscription(connection, removeListeners);
  }
}

function appendCursor(eventsUrl: string, after: RedisStreamId): string {
  const separator = eventsUrl.includes("?") ? "&" : "?";
  return `${eventsUrl}${separator}after=${encodeURIComponent(after)}`;
}

function dispatchIncomingEvent(
  eventType: "message" | HarnessEventType,
  event: EventSourceMessage,
  callbacks: EventStreamCallbacks,
): void {
  try {
    callbacks.onEvent({
      eventId: parseRedisStreamId(event.lastEventId, "SSE lastEventId"),
      eventType,
      data: event.data,
    });
  } catch (error: unknown) {
    callbacks.onError(
      error instanceof Error ? error : new Error("The event stream emitted an invalid event."),
    );
  }
}

export const eventStreamClient = new EventStreamClient(new BrowserEventSourceFactory());
