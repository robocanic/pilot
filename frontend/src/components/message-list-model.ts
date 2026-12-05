import type {
  DisplayMessage,
  StreamingAssistant,
  ToolDisplay,
  ToolDisplayStatus,
} from "@/stores";
import type { EntityId, PublicToolCall, TurnUsage } from "@/types";

export type MessageListUserEntry = Readonly<{
  kind: "user";
  key: string;
  messageId: string;
  content: string | null;
}>;

export type MessageListAssistantItem = Readonly<{
  kind: "assistant";
  key: string;
  messageId: string;
  content: string;
  streaming: boolean;
}>;

export type MessageListToolEntry = Readonly<{
  kind: "tool";
  key: string;
  toolCallId: string;
  name: string;
  argumentsText: string;
  result: string | null;
  status: ToolDisplayStatus;
  errorMessage: string | null;
}>;

export type MessageListAgentLoopItem =
  | MessageListAssistantItem
  | MessageListToolEntry;

export type MessageListAgentLoopEntry = Readonly<{
  kind: "agent-loop";
  key: string;
  requestMessageId: string;
  items: readonly MessageListAgentLoopItem[];
  streaming: boolean;
  usage: TurnUsage | null;
}>;

export type MessageListEntry =
  | MessageListUserEntry
  | MessageListAgentLoopEntry;

export type PersistedToolError = Readonly<{
  code: string;
  message: string;
}>;

export function buildMessageListEntries(
  messages: readonly DisplayMessage[],
  streamingMessages: readonly StreamingAssistant[],
  liveTools: readonly ToolDisplay[],
  activeRequestMessageId: EntityId | null = null,
  turnUsageByRequestId: Readonly<Record<EntityId, TurnUsage>> = {},
): readonly MessageListEntry[] {
  const persistedResults = new Map<string, DisplayMessage>();
  for (const message of messages) {
    if (message.role === "tool" && message.tool_call_id !== null) {
      persistedResults.set(message.tool_call_id, message);
    }
  }
  const liveById = new Map(liveTools.map((tool) => [tool.toolCallId, tool]));
  const displayedToolIds = new Set<string>();
  const entries: MessageListEntry[] = [];
  const loopsByRequestId = new Map<string, MutableAgentLoopEntry>();

  function loopFor(requestMessageId: string): MutableAgentLoopEntry {
    const existing = loopsByRequestId.get(requestMessageId);
    if (existing !== undefined) {
      return existing;
    }
    const loop: MutableAgentLoopEntry = {
      kind: "agent-loop",
      key: `loop:${requestMessageId}`,
      requestMessageId,
      items: [],
      streaming: false,
      usage: turnUsageByRequestId[requestMessageId] ?? null,
    };
    loopsByRequestId.set(requestMessageId, loop);
    entries.push(loop);
    return loop;
  }

  for (const message of messages) {
    if (message.role === "user") {
      entries.push({
        kind: "user",
        key: `message:${message.id}`,
        messageId: message.id,
        content: message.content,
      });
      continue;
    }

    const loop = loopFor(message.request_message_id ?? message.id);
    if (message.role === "tool") {
      const toolCallId = message.tool_call_id;
      if (toolCallId !== null && !displayedToolIds.has(toolCallId)) {
        loop.items.push(
          createToolEntry(
            toolCallId,
            null,
            persistedResults.get(toolCallId) ?? message,
            liveById.get(toolCallId),
          ),
        );
        displayedToolIds.add(toolCallId);
      }
      continue;
    }

    if (message.content !== null) {
      loop.items.push({
        kind: "assistant",
        key: `message:${message.id}`,
        messageId: message.id,
        content: message.content,
        streaming: false,
      });
    }
    for (const toolCall of message.tool_calls ?? []) {
      if (displayedToolIds.has(toolCall.id)) {
        continue;
      }
      loop.items.push(
        createToolEntry(
          toolCall.id,
          toolCall,
          persistedResults.get(toolCall.id),
          liveById.get(toolCall.id),
        ),
      );
      displayedToolIds.add(toolCall.id);
    }
  }

  const fallbackRequestMessageId =
    activeRequestMessageId ??
    [...messages].reverse().find((message) => message.role === "user")?.id ??
    null;
  let liveLoop =
    streamingMessages.length > 0
      ? loopFor(fallbackRequestMessageId ?? "active")
      : null;

  for (const message of streamingMessages) {
    if (liveLoop === null) {
      continue;
    }
    liveLoop.streaming = true;
    liveLoop.items.push({
      kind: "assistant",
      key: `completion:${message.completionId}`,
      messageId: message.completionId,
      content: message.content,
      streaming: true,
    });
    for (const toolCall of message.toolCalls) {
      if (toolCall.id !== null && displayedToolIds.has(toolCall.id)) {
        continue;
      }
      const toolCallId =
        toolCall.id ?? `pending:${message.completionId}:${toolCall.index}`;
      liveLoop.items.push(
        createToolEntry(
          toolCallId,
          {
            id: toolCallId,
            type: "function",
            function: {
              name: toolCall.name,
              arguments: toolCall.arguments,
            },
          },
          toolCall.id === null ? undefined : persistedResults.get(toolCall.id),
          toolCall.id === null ? undefined : liveById.get(toolCall.id),
        ),
      );
      if (toolCall.id !== null) {
        displayedToolIds.add(toolCall.id);
      }
    }
  }

  for (const liveTool of liveTools) {
    if (displayedToolIds.has(liveTool.toolCallId)) {
      continue;
    }
    if (liveLoop === null) {
      liveLoop = loopFor(fallbackRequestMessageId ?? "active");
    }
    liveLoop.streaming =
      liveLoop.streaming ||
      liveTool.status === "pending" ||
      liveTool.status === "started";
    liveLoop.items.push(
      createToolEntry(
        liveTool.toolCallId,
        null,
        persistedResults.get(liveTool.toolCallId),
        liveTool,
      ),
    );
    displayedToolIds.add(liveTool.toolCallId);
  }

  return entries;
}

type MutableAgentLoopEntry = {
  kind: "agent-loop";
  key: string;
  requestMessageId: string;
  items: MessageListAgentLoopItem[];
  streaming: boolean;
  usage: TurnUsage | null;
};

export function parsePersistedToolError(
  content: string | null,
): PersistedToolError | null {
  if (content === null) {
    return null;
  }
  let parsed: unknown;
  try {
    parsed = JSON.parse(content);
  } catch {
    return null;
  }
  if (!isRecordWithExactKeys(parsed, ["error"])) {
    return null;
  }
  const error = parsed.error;
  if (!isRecordWithExactKeys(error, ["code", "message"])) {
    return null;
  }
  if (
    typeof error.code !== "string" ||
    error.code.trim().length === 0 ||
    typeof error.message !== "string" ||
    error.message.trim().length === 0
  ) {
    return null;
  }
  return {
    code: error.code,
    message: error.message,
  };
}

function createToolEntry(
  toolCallId: string,
  toolCall: PublicToolCall | null,
  persistedResult: DisplayMessage | undefined,
  liveTool: ToolDisplay | undefined,
): MessageListToolEntry {
  const persistedError = parsePersistedToolError(
    persistedResult?.content ?? null,
  );
  const persistedStatus: ToolDisplayStatus =
    persistedResult === undefined
      ? "pending"
      : persistedError === null
        ? "completed"
        : "failed";
  const status = liveTool?.status ?? persistedStatus;
  return {
    kind: "tool",
    key: `tool:${toolCallId}`,
    toolCallId,
    name: nonEmpty(liveTool?.name) ?? nonEmpty(toolCall?.function.name) ?? "Tool call",
    argumentsText:
      nonEmpty(liveTool?.arguments) ?? toolCall?.function.arguments ?? "",
    result:
      persistedResult !== undefined && persistedError === null
        ? persistedResult.content
        : null,
    status,
    errorMessage:
      liveTool?.error?.message ??
      (status === "failed" ? persistedError?.message ?? null : null),
  };
}

function nonEmpty(value: string | undefined): string | null {
  return value === undefined || value.length === 0 ? null : value;
}

function isRecordWithExactKeys(
  value: unknown,
  keys: readonly string[],
): value is Record<string, unknown> {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    return false;
  }
  const actualKeys = Object.keys(value);
  return (
    actualKeys.length === keys.length &&
    keys.every((key) => Object.prototype.hasOwnProperty.call(value, key))
  );
}
