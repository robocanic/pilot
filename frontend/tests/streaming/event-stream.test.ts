import { describe, expect, it, vi } from "vitest";

import { EventStreamClient } from "@/api";
import { INITIAL_REDIS_STREAM_ID, parseRedisStreamId } from "@/types";

import { FakeEventSourceFactory, FixtureReplay } from "./fakes";
import { goldenDefaultEvent } from "./fixtures";

describe("EventStreamClient", () => {
  it("uses the Redis cursor, converts events, and exposes native reconnect errors", () => {
    const factory = new FakeEventSourceFactory();
    const client = new EventStreamClient(factory);
    const onEvent = vi.fn();
    const onOpen = vi.fn();
    const onError = vi.fn();
    const subscription = client.connect(
      "/api/v1/conversations/123/turns/789/events",
      parseRedisStreamId("10-2", "cursor"),
      { onEvent, onOpen, onError },
    );
    const connection = factory.latest();

    expect(factory.urls).toEqual([
      "/api/v1/conversations/123/turns/789/events?after=10-2",
    ]);
    connection.open();
    const replay = new FixtureReplay(connection, [
      goldenDefaultEvent("11-0", "text_chunk"),
    ]);
    replay.dispatchThrough(0);
    replay.replay(0);
    replay.disconnect();
    expect(onOpen).toHaveBeenCalledOnce();
    expect(onEvent).toHaveBeenCalledTimes(2);
    expect(onError).toHaveBeenCalledOnce();

    subscription.close();
    expect(connection.closed).toBe(true);
  });

  it("replays from 0-0 for initial turn subscription", () => {
    const factory = new FakeEventSourceFactory();
    new EventStreamClient(factory).connect(
      "/api/v1/conversations/123/turns/789/events",
      INITIAL_REDIS_STREAM_ID,
      { onEvent: () => undefined, onOpen: () => undefined, onError: () => undefined },
    );
    expect(factory.urls[0]).toBe(
      "/api/v1/conversations/123/turns/789/events?after=0-0",
    );
  });
});
