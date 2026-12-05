<script setup lang="ts">
import { computed } from "vue";
import { AlertCircle, ArrowDown } from "@lucide/vue";

import { useMessageListScroll } from "@/composables";
import type {
  StreamingAssistant,
  ToolDisplay,
  TurnViewModel,
} from "@/stores";
import type { EntityId } from "@/types";

import AppAgentLoop from "./AppAgentLoop.vue";
import AppEmptyStage from "./AppEmptyStage.vue";
import AppMessageBubble from "./AppMessageBubble.vue";
import { buildTurnListEntries } from "./message-list-model";

const props = withDefaults(
  defineProps<{
    turns: readonly TurnViewModel[];
    activeTurnId?: EntityId | null;
    streamingMessages: readonly StreamingAssistant[];
    tools: readonly ToolDisplay[];
    displayName?: string | null;
    loading: boolean;
    hasMore?: boolean;
    loadingOlder?: boolean;
    messagesError?: string | null;
  }>(),
  {
    activeTurnId: null,
    displayName: null,
    hasMore: false,
    loadingOlder: false,
    messagesError: null,
  },
);

const emit = defineEmits<{
  "load-older": [];
  quickPrompt: [prompt: string];
  retryMessages: [];
}>();

const entries = computed(() =>
  buildTurnListEntries(
    props.turns,
    props.activeTurnId,
    props.streamingMessages,
    props.tools,
  ),
);

const {
  scroller,
  topSentinel,
  showScrollToBottom,
  requestLoadOlder,
  updateFollowPreference,
  scrollToLatestIfFollowing,
  jumpToLatest,
} = useMessageListScroll({
  turns: () => props.turns,
  entries,
  loading: () => props.loading,
  hasMore: () => props.hasMore,
  loadingOlder: () => props.loadingOlder,
  onLoadOlder: () => emit("load-older"),
});
</script>

<template>
  <div class="message-list-wrapper">
    <section
      ref="scroller"
      class="message-list"
      aria-label="对话消息"
      data-testid="message-list"
      @scroll.passive="updateFollowPreference"
    >
      <div
        v-if="props.loading"
        class="message-list__skeleton"
        role="status"
        aria-label="正在加载消息"
      >
        <span class="visually-hidden">正在加载消息…</span>
        <div class="message-list__skeleton-user">
          <span class="mera-skeleton mera-skeleton--bubble" style="width: 58%"></span>
        </div>
        <div class="message-list__skeleton-assistant">
          <span class="mera-skeleton mera-skeleton--line" style="width: 30%"></span>
          <span class="mera-skeleton mera-skeleton--line" style="width: 92%"></span>
          <span class="mera-skeleton mera-skeleton--line" style="width: 78%"></span>
          <span class="mera-skeleton mera-skeleton--line" style="width: 64%"></span>
        </div>
      </div>
      <AppEmptyStage
        v-else-if="
          props.turns.length === 0 &&
          props.streamingMessages.length === 0 &&
          props.tools.length === 0
        "
        :display-name="props.displayName"
        @quick-prompt="emit('quickPrompt', $event)"
      />
      <div v-else class="message-list__content">
        <div
          v-if="props.hasMore"
          ref="topSentinel"
          class="message-list__older"
          data-testid="load-older-turns"
        >
          <button
            type="button"
            class="secondary-button message-list__older-button"
            :disabled="props.loadingOlder"
            @click="requestLoadOlder"
          >
            {{ props.loadingOlder ? "正在加载更早对话…" : "加载更早对话" }}
          </button>
        </div>
        <div
          v-if="props.messagesError"
          class="message-list__messages-error"
          role="alert"
          data-testid="turn-messages-error"
        >
          <AlertCircle :size="15" :stroke-width="1.9" aria-hidden="true" />
          <span>{{ props.messagesError }}</span>
          <button
            type="button"
            class="secondary-button message-list__retry-button"
            @click="emit('retryMessages')"
          >
            重试加载
          </button>
        </div>
        <template v-for="entry in entries" :key="entry.key">
          <AppMessageBubble
            v-if="entry.kind === 'user'"
            :message-id="entry.messageId"
            :content="entry.content"
          />
          <AppAgentLoop
            v-else
            :turn-id="entry.turnId"
            :request-message-id="entry.requestMessageId"
            :items="entry.items"
            :streaming="entry.streaming"
            :turn-status="entry.turnStatus"
            :error="entry.error"
            :usage="entry.usage"
          />
        </template>
      </div>
    </section>
    <Transition name="mera-pop">
      <button
        v-if="showScrollToBottom"
        type="button"
        class="message-list__jump-bottom"
        aria-label="回到底部最新消息"
        title="回到底部"
        @click="jumpToLatest"
      >
        <ArrowDown :size="16" :stroke-width="1.85" aria-hidden="true" />
      </button>
    </Transition>
  </div>
</template>
