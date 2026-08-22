import { describe, expect, it } from "vitest";

import {
  INITIAL_REDIS_STREAM_ID,
  parseEntityId,
  parseIncomingSseEvent,
} from "@/types";
import {
  createConversationStreamState,
  reduceStreamEvent,
} from "@/stores/stream-reducer";

import {
  derivedChunkEvent,
  derivedAgentEvent,
  derivedToolChunkEvent,
  goldenDefaultEvent,
  goldenAgentEvent,
} from "./fixtures";

function initialState() {
  return createConversationStreamState(
    parseEntityId("123", "conversation"),
    parseEntityId("456", "request message"),
    INITIAL_REDIS_STREAM_ID,
  );
}

describe("conversation stream reducer", () => {
  it("aggregates multiple completion IDs without conflating completion IDs and cursors", () => {
    let state = initialState();
    state = reduceStreamEvent(
      state,
      parseIncomingSseEvent(derivedChunkEvent("1-0", "completion-a", "A")),
    ).state;
    state = reduceStreamEvent(
      state,
      parseIncomingSseEvent(derivedChunkEvent("2-0", "completion-b", "B")),
    ).state;
    state = reduceStreamEvent(
      state,
      parseIncomingSseEvent(derivedChunkEvent("3-0", "completion-a", "2")),
    ).state;

    expect(state.streamingMessages).toHaveLength(2);
    expect(
      state.streamingMessages.find((item) => item.completionId === "completion-a")
        ?.content,
    ).toBe("A2");
    expect(state.lastEventId).toBe("3-0");
    expect(state.streamingMessages[0]?.completionId).not.toBe(state.lastEventId);
  });

  it("aggregates fragmented tool names and arguments by tool call index", () => {
    let state = initialState();
    const frames = [
      derivedToolChunkEvent("1-0", "completion-tool", 0, {
        id: "call_slow",
        name: "slow_",
        arguments: "{\"value\":",
      }),
      derivedToolChunkEvent("2-0", "completion-tool", 0, {
        id: "",
        name: "tool",
        arguments: "1}",
      }),
      derivedChunkEvent("3-0", "completion-tool", null, "tool_calls"),
    ];
    for (const frame of frames) {
      state = reduceStreamEvent(state, parseIncomingSseEvent(frame)).state;
    }
    state = reduceStreamEvent(
      state,
      parseIncomingSseEvent(
        derivedAgentEvent("4-0", "agent.tool.started", {
          tool_call_id: "call_slow",
          name: "slow_tool",
        }),
      ),
    ).state;

    const toolCall = state.streamingMessages[0]?.toolCalls[0];
    expect(toolCall).toMatchObject({
      id: "call_slow",
      name: "slow_tool",
      arguments: "{\"value\":1}",
    });
    expect(state.streamingMessages[0]?.finishReason).toBe("tool_calls");
    expect(state.tools).toHaveLength(1);
    expect(state.tools[0]?.toolCallId).toBe("call_slow");
    expect(state.tools[0]?.status).toBe("started");
    expect(state.phase).toBe("running");
  });

  it("deduplicates Redis event IDs before appending text", () => {
    const frame = parseIncomingSseEvent(goldenDefaultEvent("1-0", "text_chunk"));
    const first = reduceStreamEvent(initialState(), frame);
    const duplicate = reduceStreamEvent(first.state, frame);

    expect(duplicate.changed).toBe(false);
    expect(duplicate.state.streamingMessages[0]?.content).toBe("完成");
    expect(duplicate.state.seenEventIds).toEqual(["1-0"]);
  });

  it("merges persisted assistant and tool messages using frozen discriminator fields", () => {
    let state = reduceStreamEvent(
      initialState(),
      parseIncomingSseEvent(goldenDefaultEvent("1-0", "tool_chunk")),
    ).state;
    const assistant = reduceStreamEvent(
      state,
      parseIncomingSseEvent(goldenAgentEvent("2-0", "assistant_persisted")),
    );
    state = assistant.state;
    const tool = reduceStreamEvent(
      state,
      parseIncomingSseEvent(goldenAgentEvent("3-0", "tool_persisted")),
    );

    expect(state.streamingMessages).toHaveLength(0);
    expect(assistant.effects[0]?.type).toBe("persist_message");
    expect(tool.effects[0]?.type).toBe("persist_message");
    expect(tool.state.tools[0]?.messageId).toBe("458");
  });

  it("tracks tool started, completed, and failed states idempotently", () => {
    const started = parseIncomingSseEvent(
      derivedAgentEvent("1-0", "agent.tool.started", {
        tool_call_id: "call_slow",
        name: "slow_tool",
      }),
    );
    const completed = parseIncomingSseEvent(
      derivedAgentEvent("2-0", "agent.tool.completed", {
        tool_call_id: "call_slow",
        message_id: "458",
      }),
    );
    const failed = parseIncomingSseEvent(
      derivedAgentEvent("3-0", "agent.tool.failed", {
        tool_call_id: "call_other",
        message_id: "459",
        code: "tool_timeout",
        message: "Tool timed out.",
      }),
    );
    let state = reduceStreamEvent(initialState(), started).state;
    state = reduceStreamEvent(state, completed).state;
    state = reduceStreamEvent(state, failed).state;

    expect(state.tools.find((tool) => tool.toolCallId === "call_slow")?.status).toBe(
      "completed",
    );
    expect(state.tools.find((tool) => tool.toolCallId === "call_other")).toMatchObject({
      status: "failed",
      error: { code: "tool_timeout" },
    });
  });

  it("only completes after loop.completed followed by the shared [DONE] frame", () => {
    const completed = parseIncomingSseEvent(
      derivedAgentEvent("1-0", "agent.loop.completed", {
        final_message_id: "457",
      }),
    );
    const first = reduceStreamEvent(initialState(), completed);
    expect(first.state.phase).toBe("completing");
    expect(first.effects).toEqual([]);

    const done = reduceStreamEvent(
      first.state,
      parseIncomingSseEvent(goldenDefaultEvent("2-0", "done")),
    );
    expect(done.state.phase).toBe("completed");
    expect(done.effects.filter((effect) => effect.type === "reload_messages")).toHaveLength(
      1,
    );
    expect(done.effects.map((effect) => effect.type)).toContain("clear_snapshot");
  });

  it("resets untrusted temporary state and asks for HTTP recovery", () => {
    let state = reduceStreamEvent(
      initialState(),
      parseIncomingSseEvent(goldenDefaultEvent("1-0", "text_chunk")),
    ).state;
    const reset = reduceStreamEvent(
      state,
      parseIncomingSseEvent(goldenAgentEvent("2-0", "stream_reset")),
    );
    state = reset.state;

    expect(state.phase).toBe("reset");
    expect(state.streamingMessages).toEqual([]);
    expect(reset.effects.map((effect) => effect.type)).toEqual([
      "reload_messages",
      "close_stream",
      "clear_snapshot",
    ]);
  });

  it("ends a fatally failed loop without waiting for [DONE]", () => {
    const failed = reduceStreamEvent(
      initialState(),
      parseIncomingSseEvent(
        derivedAgentEvent("1-0", "agent.loop.failed", {
          code: "provider_unavailable",
          message: "The model provider is unavailable.",
        }),
      ),
    );
    expect(failed.state.phase).toBe("failed");
    expect(failed.state.receivedDone).toBe(false);
    expect(failed.effects.map((effect) => effect.type)).toEqual([
      "reload_messages",
      "set_agent_status",
      "close_stream",
    ]);
  });
});
