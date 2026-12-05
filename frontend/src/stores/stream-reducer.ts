import {
  type AgentEventEnvelope,
  type CompletionId,
  type ConversationError,
  type EntityId,
  type FinishReason,
  INITIAL_REDIS_STREAM_ID,
  type LoopCompletedData,
  type LoopFailedData,
  type ParsedStreamEvent,
  type PublicStreamMessage,
  type RedisStreamId,
  type StreamResetReason,
  type TurnUsage,
  ValidationError,
} from "@/types";

export type ToolDisplayStatus = "pending" | "started" | "completed" | "failed";
export type StreamPhase = "running" | "completing" | "completed" | "failed" | "reset";

export type StreamingToolCall = Readonly<{
  index: number;
  id: string | null;
  name: string;
  arguments: string;
}>;

export type StreamingAssistant = Readonly<{
  completionId: CompletionId;
  model: string;
  content: string;
  toolCalls: readonly StreamingToolCall[];
  finishReason: FinishReason | null;
}>;

export type ToolDisplay = Readonly<{
  toolCallId: string;
  name: string;
  arguments: string;
  status: ToolDisplayStatus;
  messageId: EntityId | null;
  error: Readonly<{ code: string; message: string }> | null;
}>;

export type StreamError = Readonly<{
  code: string;
  message: string;
}>;

export type ConversationStreamState = Readonly<{
  conversationId: EntityId;
  turnId: EntityId;
  lastEventId: RedisStreamId;
  seenEventIds: readonly RedisStreamId[];
  streamingMessages: readonly StreamingAssistant[];
  tools: readonly ToolDisplay[];
  usage: TurnUsage | null;
  phase: StreamPhase;
  error: StreamError | null;
  loopCompleted: boolean;
  pendingCompletion: LoopCompletedData | null;
  receivedDone: boolean;
}>;

export type StreamEffect =
  | Readonly<{ type: "persist_message"; message: PublicStreamMessage }>
  | Readonly<{ type: "complete_turn"; data: LoopCompletedData }>
  | Readonly<{ type: "fail_turn"; data: LoopFailedData }>
  | Readonly<{ type: "reload_turn" }>
  | Readonly<{ type: "reload_conversation" }>
  | Readonly<{ type: "close_stream" }>
  | Readonly<{
      type: "set_agent_status";
      status: "idle" | "failed";
      error?: ConversationError | null;
    }>;

export type StreamReduction = Readonly<{
  state: ConversationStreamState;
  effects: readonly StreamEffect[];
  changed: boolean;
}>;

export function createConversationStreamState(
  conversationId: EntityId,
  turnId: EntityId,
  initialCursor: RedisStreamId = INITIAL_REDIS_STREAM_ID,
): ConversationStreamState {
  return {
    conversationId,
    turnId,
    lastEventId: initialCursor,
    seenEventIds: [],
    streamingMessages: [],
    tools: [],
    usage: null,
    phase: "running",
    error: null,
    loopCompleted: false,
    pendingCompletion: null,
    receivedDone: false,
  };
}

export function reduceStreamEvent(
  current: ConversationStreamState,
  event: ParsedStreamEvent,
): StreamReduction {
  if (current.seenEventIds.includes(event.eventId)) {
    return { state: current, effects: [], changed: false };
  }

  let state = current;
  let effects: readonly StreamEffect[] = [];
  if (event.kind === "chunk") {
    state = applyChunk(state, event.data);
  } else if (event.kind === "done") {
    if (!state.loopCompleted || state.pendingCompletion === null) {
      throw new ValidationError("[DONE] arrived before agent.loop.completed");
    }
    const completion = state.pendingCompletion;
    state = {
      ...state,
      phase: "completed",
      receivedDone: true,
      streamingMessages: [],
      tools: [],
    };
    effects = [
      { type: "complete_turn", data: completion },
      { type: "set_agent_status", status: "idle" },
      { type: "close_stream" },
    ];
  } else {
    assertEnvelopeMatchesState(state, event.data);
    const result = applyAgentEvent(state, event.data);
    state = result.state;
    effects = result.effects;
  }

  return {
    state: {
      ...state,
      lastEventId: event.eventId,
      seenEventIds: [...state.seenEventIds, event.eventId],
    },
    effects,
    changed: true,
  };
}

function applyChunk(
  state: ConversationStreamState,
  chunk: Extract<ParsedStreamEvent, { kind: "chunk" }>["data"],
): ConversationStreamState {
  const choice = chunk.choices[0];
  const existing = state.streamingMessages.find(
    (message) => message.completionId === chunk.id,
  );
  const base: StreamingAssistant =
    existing ??
    ({
      completionId: chunk.id,
      model: chunk.model,
      content: "",
      toolCalls: [],
      finishReason: null,
    } satisfies StreamingAssistant);
  let toolCalls = base.toolCalls;
  for (const delta of choice.delta.tool_calls ?? []) {
    const current = toolCalls.find((toolCall) => toolCall.index === delta.index);
    const incomingId = delta.id === null || delta.id.length === 0 ? null : delta.id;
    const updated: StreamingToolCall = {
      index: delta.index,
      id: incomingId ?? current?.id ?? null,
      name: `${current?.name ?? ""}${delta.function?.name ?? ""}`,
      arguments: `${current?.arguments ?? ""}${delta.function?.arguments ?? ""}`,
    };
    toolCalls = [
      ...toolCalls.filter((toolCall) => toolCall.index !== delta.index),
      updated,
    ].sort((left, right) => left.index - right.index);
  }
  const next: StreamingAssistant = {
    ...base,
    content: `${base.content}${choice.delta.content ?? ""}`,
    toolCalls,
    finishReason: choice.finish_reason ?? base.finishReason,
  };
  const streamingMessages = [
    ...state.streamingMessages.filter((message) => message.completionId !== chunk.id),
    next,
  ];
  let tools = state.tools.filter((tool) => tool.toolCallId.length > 0);
  for (const toolCall of toolCalls) {
    if (toolCall.id === null || toolCall.id.length === 0) {
      continue;
    }
    const existingTool = tools.find((tool) => tool.toolCallId === toolCall.id);
    const nextTool: ToolDisplay = {
      toolCallId: toolCall.id,
      name: toolCall.name,
      arguments: toolCall.arguments,
      status: existingTool?.status ?? "pending",
      messageId: existingTool?.messageId ?? null,
      error: existingTool?.error ?? null,
    };
    tools = [
      ...tools.filter((tool) => tool.toolCallId !== toolCall.id),
      nextTool,
    ];
  }
  return { ...state, streamingMessages, tools };
}

function applyAgentEvent(
  state: ConversationStreamState,
  event: AgentEventEnvelope,
): Readonly<{ state: ConversationStreamState; effects: readonly StreamEffect[] }> {
  switch (event.type) {
    case "agent.loop.started":
      return {
        state: {
          ...state,
          phase: "running",
          error: null,
        },
        effects: [],
      };
    case "agent.message.persisted":
      if (event.data.message_kind === "assistant") {
        return {
          state: {
            ...state,
            usage: event.data.usage ?? state.usage,
            streamingMessages: state.streamingMessages.filter(
              (message) => message.completionId !== event.data.completion_id,
            ),
          },
          effects: [{ type: "persist_message", message: event.data.message }],
        };
      }
      return {
        state: {
          ...state,
          tools: updateTool(state.tools, event.data.tool_call_id, (tool) => ({
            ...tool,
            messageId: event.data.message.id,
          })),
        },
        effects: [{ type: "persist_message", message: event.data.message }],
      };
    case "agent.tool.started":
      return {
        state: {
          ...state,
          tools: upsertTool(state.tools, event.data.tool_call_id, event.data.name, "started"),
        },
        effects: [],
      };
    case "agent.tool.completed":
      return {
        state: {
          ...state,
          tools: updateTool(state.tools, event.data.tool_call_id, (tool) => ({
            ...tool,
            status: "completed",
            messageId: event.data.message_id,
            error: null,
          })),
        },
        effects: [],
      };
    case "agent.tool.failed":
      return {
        state: {
          ...state,
          tools: updateTool(state.tools, event.data.tool_call_id, (tool) => ({
            ...tool,
            status: "failed",
            messageId: event.data.message_id,
            error: { code: event.data.code, message: event.data.message },
          })),
        },
        effects: [],
      };
    case "agent.loop.completed":
      return {
        state: {
          ...state,
          usage: event.data.usage ?? state.usage,
          phase: "completing",
          loopCompleted: true,
          pendingCompletion: event.data,
        },
        effects: [],
      };
    case "agent.loop.failed":
      return {
        state: {
          ...state,
          usage: event.data.usage ?? state.usage,
          phase: "failed",
          error: { code: event.data.code, message: event.data.message },
          streamingMessages: [],
          tools: [],
        },
        effects: [
          { type: "fail_turn", data: event.data },
          {
            type: "set_agent_status",
            status: "failed",
            error: { code: event.data.code, message: event.data.message },
          },
          { type: "close_stream" },
        ],
      };
    case "agent.stream.reset":
      return applyReset(state, event.data.reason);
  }
}

function applyReset(
  state: ConversationStreamState,
  reason: StreamResetReason,
): Readonly<{ state: ConversationStreamState; effects: readonly StreamEffect[] }> {
  return {
    state: {
      ...state,
      phase: "reset",
      error: { code: reason, message: "The live stream was reset; turn state was reloaded." },
      streamingMessages: [],
      tools: [],
    },
    effects: [
      { type: "reload_turn" },
      { type: "reload_conversation" },
      { type: "close_stream" },
    ],
  };
}

function upsertTool(
  tools: readonly ToolDisplay[],
  toolCallId: string,
  name: string,
  status: ToolDisplayStatus,
): readonly ToolDisplay[] {
  const existing = tools.find((tool) => tool.toolCallId === toolCallId);
  const next: ToolDisplay = {
    toolCallId,
    name: existing?.name || name,
    arguments: existing?.arguments ?? "",
    status,
    messageId: existing?.messageId ?? null,
    error: existing?.error ?? null,
  };
  return [...tools.filter((tool) => tool.toolCallId !== toolCallId), next];
}

function updateTool(
  tools: readonly ToolDisplay[],
  toolCallId: string,
  update: (tool: ToolDisplay) => ToolDisplay,
): readonly ToolDisplay[] {
  const existing = tools.find((tool) => tool.toolCallId === toolCallId);
  const base: ToolDisplay =
    existing ??
    ({
      toolCallId,
      name: "",
      arguments: "",
      status: "pending",
      messageId: null,
      error: null,
    } satisfies ToolDisplay);
  return [...tools.filter((tool) => tool.toolCallId !== toolCallId), update(base)];
}

function assertEnvelopeMatchesState(
  state: ConversationStreamState,
  event: AgentEventEnvelope,
): void {
  if (
    event.conversation_id !== state.conversationId ||
    event.turn_id !== state.turnId
  ) {
    throw new ValidationError("agent event does not belong to the active turn");
  }
}
