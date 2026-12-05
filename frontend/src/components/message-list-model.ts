import type {
  StreamingAssistant,
  ToolDisplay,
  ToolDisplayStatus,
  TurnViewModel,
} from "@/stores";
import type {
  ConversationError,
  EntityId,
  PublicToolCall,
  TurnStatus,
  TurnStepMessageResponse,
  TurnUsage,
} from "@/types";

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
  errorCode: string | null;
  errorMessage: string | null;
}>;

export type MessageListAgentLoopItem =
  | MessageListAssistantItem
  | MessageListToolEntry;

export type MessageListAgentLoopEntry = Readonly<{
  kind: "agent-loop";
  key: string;
  turnId: EntityId;
  requestMessageId: EntityId;
  items: readonly MessageListAgentLoopItem[];
  streaming: boolean;
  turnStatus: TurnStatus;
  error: ConversationError | null;
  usage: TurnUsage | null;
}>;

export type MessageListEntry =
  | MessageListUserEntry
  | MessageListAgentLoopEntry;

export type PersistedToolError = Readonly<{
  code: string;
  message: string;
}>;

export function buildTurnListEntries(
  turns: readonly TurnViewModel[],
  activeTurnId: EntityId | null,
  streamingMessages: readonly StreamingAssistant[],
  liveTools: readonly ToolDisplay[],
): readonly MessageListEntry[] {
  const entries: MessageListEntry[] = [];

  for (const turn of turns) {
    entries.push({
      kind: "user",
      key: `message:${turn.user_message.id}`,
      messageId: turn.user_message.id,
      content: turn.user_message.content,
    });

    const isActiveTurn = activeTurnId !== null && turn.id === activeTurnId;
    const turnStreamingMessages = isActiveTurn ? streamingMessages : [];
    const turnLiveTools = isActiveTurn ? liveTools : [];
    const stepMessages: readonly TurnStepMessageResponse[] =
      turn.messages.length > 0
        ? turn.messages
        : turn.final_message !== null
          ? [turn.final_message]
          : [];

    const persistedResults = new Map<string, TurnStepMessageResponse>();
    for (const message of stepMessages) {
      if (message.role === "tool" && message.tool_call_id !== null) {
        persistedResults.set(message.tool_call_id, message);
      }
    }
    const liveById = new Map(turnLiveTools.map((tool) => [tool.toolCallId, tool]));
    const displayedToolIds = new Set<string>();
    const items: MessageListAgentLoopItem[] = [];
    let streaming = turn.turn_status === "running";

    for (const message of stepMessages) {
      if (message.role === "tool") {
        const toolCallId = message.tool_call_id;
        if (toolCallId !== null && !displayedToolIds.has(toolCallId)) {
          items.push(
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
        items.push({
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
        items.push(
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

    for (const message of turnStreamingMessages) {
      streaming = true;
      items.push({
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
        items.push(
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

    for (const liveTool of turnLiveTools) {
      if (displayedToolIds.has(liveTool.toolCallId)) {
        continue;
      }
      streaming =
        streaming ||
        liveTool.status === "pending" ||
        liveTool.status === "started";
      items.push(
        createToolEntry(
          liveTool.toolCallId,
          null,
          persistedResults.get(liveTool.toolCallId),
          liveTool,
        ),
      );
      displayedToolIds.add(liveTool.toolCallId);
    }

    entries.push({
      kind: "agent-loop",
      key: `turn:${turn.id}`,
      turnId: turn.id,
      requestMessageId: turn.request_message_id,
      items,
      streaming,
      turnStatus: turn.turn_status,
      error: turn.error,
      usage: turn.usage,
    });
  }

  return entries;
}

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
  persistedResult: TurnStepMessageResponse | undefined,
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
    errorCode:
      liveTool?.error?.code ??
      (status === "failed" ? persistedError?.code ?? null : null),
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
