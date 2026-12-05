<script setup lang="ts">
import { computed, onBeforeUnmount, ref } from "vue";
import { AlertCircle, Check, Copy, Info } from "@lucide/vue";

import { notifyError, resolveCodeError } from "@/errors";
import type { ConversationError, EntityId, TurnStatus, TurnUsage } from "@/types";

import type {
  MessageListAgentLoopItem,
  MessageListAssistantItem,
  MessageListToolEntry,
} from "./message-list-model";
import AppBrandMark from "./AppBrandMark.vue";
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

const copied = ref(false);
let copyResetTimer: ReturnType<typeof setTimeout> | null = null;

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

const copyableText = computed(() =>
  props.items
    .filter(
      (item): item is MessageListAssistantItem =>
        item.kind === "assistant" && item.content.trim().length > 0,
    )
    .map((item) => item.content.trim())
    .join("\n\n"),
);

const resolvedErrorMessage = computed(() =>
  props.error === null
    ? null
    : resolveCodeError(props.error.code, "turn_execution").message,
);

async function copyReply(): Promise<void> {
  const text = copyableText.value;
  if (text.length === 0) {
    return;
  }
  if (typeof navigator === "undefined" || !navigator.clipboard) {
    notifyError(new Error("Clipboard unavailable"), "copy");
    return;
  }
  try {
    await navigator.clipboard.writeText(text);
    copied.value = true;
    if (copyResetTimer !== null) {
      clearTimeout(copyResetTimer);
    }
    copyResetTimer = setTimeout(() => {
      copied.value = false;
      copyResetTimer = null;
    }, 1800);
  } catch (error: unknown) {
    copied.value = false;
    notifyError(error, "copy");
  }
}

onBeforeUnmount(() => {
  if (copyResetTimer !== null) {
    clearTimeout(copyResetTimer);
  }
});
</script>

<template>
  <article
    class="agent-loop"
    aria-label="麦芽的本轮回复"
    :data-turn-id="props.turnId || undefined"
    :data-request-message-id="props.requestMessageId"
    :data-turn-status="props.turnStatus"
    data-testid="agent-loop"
  >
    <Bubble placement="start" variant="borderless" max-width="100%" no-style>
      <template #content>
        <div class="agent-loop__content">
          <span class="agent-loop__label">
            <AppBrandMark size="xs" :mood="props.streaming ? 'thinking' : 'static'" />
            <span>麦芽</span>
          </span>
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
            v-if="resolvedErrorMessage !== null"
            class="agent-loop__error"
            role="alert"
            data-testid="turn-error"
          >
            <AlertCircle
              class="agent-loop__error-icon"
              :size="15"
              :stroke-width="1.9"
              aria-hidden="true"
            />
            <span class="agent-loop__error-message">{{ resolvedErrorMessage }}</span>
          </div>
          <div
            v-if="(!props.streaming && copyableText.length > 0) || props.usage !== null"
            class="agent-loop__actions"
          >
            <button
              v-if="!props.streaming && copyableText.length > 0"
              type="button"
              class="agent-loop__icon-action"
              :class="{ 'agent-loop__icon-action--copied': copied }"
              :aria-label="copied ? '已复制回复内容' : '复制本条回复'"
              @click="copyReply"
            >
              <Check
                v-if="copied"
                :size="15"
                :stroke-width="2"
                aria-hidden="true"
              />
              <Copy
                v-else
                :size="15"
                :stroke-width="1.75"
                aria-hidden="true"
              />
              <span class="agent-loop__tooltip" role="tooltip">
                {{ copied ? "已复制" : "复制回复" }}
              </span>
            </button>
            <footer
              v-if="props.usage !== null"
              class="agent-loop__icon-action agent-loop__usage"
              tabindex="0"
              data-testid="turn-token-usage"
              aria-live="off"
              :aria-label="`Token 用量：共 ${props.usage.total_tokens}（输入 ${props.usage.input_tokens}，输出 ${props.usage.output_tokens}）`"
            >
              <Info :size="15" :stroke-width="1.75" aria-hidden="true" />
              <span class="agent-loop__tooltip" role="tooltip">
                {{
                  `${props.usage.total_tokens} tokens · 输入 ${props.usage.input_tokens} / 输出 ${props.usage.output_tokens}`
                }}
              </span>
            </footer>
          </div>
          <span v-if="props.streaming" class="visually-hidden" role="status">
            麦芽正在生成回复
          </span>
        </div>
      </template>
    </Bubble>
  </article>
</template>
