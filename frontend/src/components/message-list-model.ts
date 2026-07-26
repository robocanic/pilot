import type {
  DisplayMessage,
  StreamingAssistant,
  ToolDisplay,
  ToolDisplayStatus,
} from "@/stores";
import type { PublicToolCall } from "@/types";

export type MessageListBubbleEntry = Readonly<{
  kind: "message";
  key: string;
  messageId: string;
  role: "user" | "assistant";
  content: string | null;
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

export type MessageListEntry = MessageListBubbleEntry | MessageListToolEntry;

export type PersistedToolError = Readonly<{
  code: string;
  message: string;
}>;

export function buildMessageListEntries(
  messages: readonly DisplayMessage[],
  streamingMessages: readonly StreamingAssistant[],
  liveTools: readonly ToolDisplay[],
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

  for (const message of messages) {
    if (message.role === "tool") {
      const toolCallId = message.tool_call_id;
      if (toolCallId !== null && !displayedToolIds.has(toolCallId)) {
        entries.push(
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

    const isToolCallOnlyAssistant =
      message.role === "assistant" &&
      message.content === null &&
      message.tool_calls !== null &&
      message.tool_calls.length > 0;
    if (!isToolCallOnlyAssistant) {
      entries.push({
        kind: "message",
        key: `message:${message.id}`,
        messageId: message.id,
        role: message.role,
        content: message.content,
        streaming: false,
      });
    }
    for (const toolCall of message.tool_calls ?? []) {
      if (displayedToolIds.has(toolCall.id)) {
        continue;
      }
      entries.push(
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

  for (const message of streamingMessages) {
    entries.push({
      kind: "message",
      key: `completion:${message.completionId}`,
      messageId: message.completionId,
      role: "assistant",
      content: message.content,
      streaming: true,
    });
    for (const toolCall of message.toolCalls) {
      if (toolCall.id !== null && displayedToolIds.has(toolCall.id)) {
        continue;
      }
      const toolCallId =
        toolCall.id ?? `pending:${message.completionId}:${toolCall.index}`;
      entries.push(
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
    entries.push(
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
