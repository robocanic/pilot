<script setup lang="ts">
import { computed } from "vue";

import type { ConversationError, EntityId, TurnStatus, TurnUsage } from "@/types";

import type {
  MessageListAgentLoopItem,
  MessageListAssistantItem,
  MessageListToolEntry,
} from "./message-list-model";
import AppMarkdown from "./AppMarkdown.vue";
import AppToolStepGroup from "./AppToolStepGroup.vue";

const props = withDefaults(
  defineProps<{
    turnId?: EntityId;
    requestMessageId: string;
    items: readonly MessageListAgentLoopItem[];
    streaming: boolean;
    turnStatus?: TurnStatus;
    error?: ConversationError | null;
    usage?: TurnUsage | null;
  }>(),
  {
    turnId: "",
    turnStatus: "completed",
    error: null,
    usage: null,
  },
);

type AssistantSegment = Readonly<{
  kind: "assistant";
  key: string;
  item: MessageListAssistantItem;
}>;

type ToolSegment = Readonly<{
  kind: "tools";
  key: string;
  tools: readonly MessageListToolEntry[];
}>;

type AgentLoopSegment = AssistantSegment | ToolSegment;

const segments = computed<readonly AgentLoopSegment[]>(() => {
  const result: AgentLoopSegment[] = [];
  let pendingTools: MessageListToolEntry[] = [];

  function flushTools(): void {
    const first = pendingTools[0];
    if (first === undefined) {
      return;
    }
    result.push({
      kind: "tools",
      key: `tool-group:${first.toolCallId}`,
      tools: pendingTools,
    });
    pendingTools = [];
  }

  for (const item of props.items) {
    if (item.kind === "tool") {
      pendingTools.push(item);
      continue;
    }
    flushTools();
    result.push({ kind: "assistant", key: item.key, item });
  }
  flushTools();
  return result;
});
</script>

<template>
  <article
    class="agent-loop"
    aria-label="Pilot 的本轮回复"
    :data-turn-id="props.turnId || undefined"
    :data-request-message-id="props.requestMessageId"
    :data-turn-status="props.turnStatus"
    data-testid="agent-loop"
  >
    <Bubble placement="start" variant="borderless" max-width="100%" no-style>
      <template #content>
        <div class="agent-loop__content">
          <span class="agent-loop__label">Pilot</span>
          <template v-for="segment in segments" :key="segment.key">
            <section
              v-if="segment.kind === 'assistant'"
              class="agent-loop__message"
              :data-message-id="segment.item.messageId"
            >
              <AppMarkdown
                v-if="segment.item.content.length > 0"
                :content="segment.item.content"
                :streaming="segment.item.streaming"
              />
              <p v-else-if="segment.item.streaming" class="agent-loop__pending">
                正在思考<span aria-hidden="true">…</span>
              </p>
            </section>
            <AppToolStepGroup v-else :tools="segment.tools" />
          </template>
          <p
            v-if="props.streaming && props.items.length === 0"
            class="agent-loop__pending"
          >
            正在思考<span aria-hidden="true">…</span>
          </p>
          <div
            v-if="props.error !== null"
            class="agent-loop__error"
            role="alert"
            data-testid="turn-error"
          >
            <svg
              class="agent-loop__error-icon"
              viewBox="0 0 20 20"
              aria-hidden="true"
            >
              <circle cx="10" cy="10" r="8" />
              <line x1="10" y1="6" x2="10" y2="10.5" />
              <circle cx="10" cy="13.75" r="0.75" fill="currentColor" stroke="none" />
            </svg>
            <span class="agent-loop__error-message">{{ props.error.message }}</span>
          </div>
          <footer
            v-if="props.usage !== null"
            class="agent-loop__usage"
            data-testid="turn-token-usage"
            aria-live="off"
          >
            {{
              `Tokens: ${props.usage.total_tokens}（输入 ${props.usage.input_tokens} · 输出 ${props.usage.output_tokens}）`
            }}
          </footer>
          <span v-if="props.streaming" class="visually-hidden" role="status">
            Pilot 正在生成回复
          </span>
        </div>
      </template>
    </Bubble>
  </article>
</template>
