<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";

import type {
  StreamingAssistant,
  ToolDisplay,
  TurnViewModel,
} from "@/stores";
import type { EntityId } from "@/types";

import AppAgentLoop from "./AppAgentLoop.vue";
import AppMessageBubble from "./AppMessageBubble.vue";
import { buildTurnListEntries } from "./message-list-model";
import { shouldFollowLatest } from "./message-list-scroll";

const props = withDefaults(
  defineProps<{
    turns: readonly TurnViewModel[];
    activeTurnId?: EntityId | null;
    streamingMessages: readonly StreamingAssistant[];
    tools: readonly ToolDisplay[];
    loading: boolean;
    hasMore?: boolean;
    loadingOlder?: boolean;
  }>(),
  {
    activeTurnId: null,
    hasMore: false,
    loadingOlder: false,
  },
);

const emit = defineEmits<{
  "load-older": [];
}>();

const scroller = ref<HTMLElement | null>(null);
const topSentinel = ref<HTMLElement | null>(null);
const followsLatest = ref(true);
const BOTTOM_TOLERANCE_PX = 72;
const TOP_LOAD_THRESHOLD_PX = 64;
let suppressNextFollow = false;
let topObserver: IntersectionObserver | null = null;

const entries = computed(() =>
  buildTurnListEntries(
    props.turns,
    props.activeTurnId,
    props.streamingMessages,
    props.tools,
  ),
);

function requestLoadOlder(): void {
  if (!props.hasMore || props.loadingOlder) {
    return;
  }
  emit("load-older");
}

function updateFollowPreference(): void {
  const element = scroller.value;
  if (element === null) {
    return;
  }
  followsLatest.value = shouldFollowLatest(
    element.scrollHeight,
    element.scrollTop,
    element.clientHeight,
    BOTTOM_TOLERANCE_PX,
  );
  if (
    props.hasMore &&
    !props.loadingOlder &&
    props.turns.length > 0 &&
    element.scrollTop <= TOP_LOAD_THRESHOLD_PX
  ) {
    requestLoadOlder();
  }
}

async function scrollToLatestIfFollowing(): Promise<void> {
  if (!followsLatest.value) {
    return;
  }
  await nextTick();
  const element = scroller.value;
  if (element !== null) {
    element.scrollTop = element.scrollHeight;
  }
}

function detachTopObserver(): void {
  topObserver?.disconnect();
  topObserver = null;
}

function attachTopObserver(): void {
  detachTopObserver();
  if (
    typeof IntersectionObserver === "undefined" ||
    scroller.value === null ||
    topSentinel.value === null
  ) {
    return;
  }
  topObserver = new IntersectionObserver(
    (observed) => {
      if (observed.some((entry) => entry.isIntersecting)) {
        requestLoadOlder();
      }
    },
    {
      root: scroller.value,
      rootMargin: `${TOP_LOAD_THRESHOLD_PX}px 0px 0px 0px`,
    },
  );
  topObserver.observe(topSentinel.value);
}

let lastConversationId: EntityId | null = props.turns[0]?.conversation_id ?? null;

watch(
  () => props.turns,
  (nextTurns, previousTurns) => {
    const prevFirst = previousTurns[0];
    const nextFirst = nextTurns[0];
    const nextConversationId = nextFirst?.conversation_id ?? null;
    if (nextConversationId === null) {
      followsLatest.value = true;
      lastConversationId = null;
      return;
    }
    if (nextConversationId !== lastConversationId) {
      followsLatest.value = true;
      lastConversationId = nextConversationId;
      return;
    }
    const element = scroller.value;
    if (element === null) {
      return;
    }
    const isPrepend =
      prevFirst !== undefined &&
      nextFirst !== undefined &&
      nextFirst.id !== prevFirst.id &&
      nextTurns.some((turn) => turn.id === prevFirst.id);
    if (!isPrepend) {
      return;
    }
    const prevScrollHeight = element.scrollHeight;
    const prevScrollTop = element.scrollTop;
    suppressNextFollow = true;
    void nextTick().then(() => {
      const current = scroller.value;
      if (current !== null) {
        const delta = current.scrollHeight - prevScrollHeight;
        if (delta > 0) {
          current.scrollTop = prevScrollTop + delta;
        }
      }
      suppressNextFollow = false;
    });
  },
  { flush: "pre" },
);

watch(
  () => [
    entries.value.length,
    entries.value
      .map((entry) =>
        entry.kind === "user"
          ? `${entry.key}:${entry.content ?? ""}`
          : `${entry.key}:${entry.streaming}:${entry.turnStatus}:${entry.error?.code ?? ""}:${entry.usage?.total_tokens ?? ""}:${entry.items
              .map((item) =>
                item.kind === "assistant"
                  ? `${item.key}:${item.content}`
                  : `${item.key}:${item.status}`,
              )
              .join(",")}`,
      )
      .join("|"),
  ],
  () => {
    if (suppressNextFollow) {
      return;
    }
    void scrollToLatestIfFollowing();
  },
);

watch([scroller, topSentinel], () => {
  attachTopObserver();
});

onMounted(() => {
  void scrollToLatestIfFollowing().then(() => {
    attachTopObserver();
  });
});

onBeforeUnmount(() => {
  detachTopObserver();
});
</script>

<template>
  <section
    ref="scroller"
    class="message-list"
    aria-label="对话消息"
    data-testid="message-list"
    @scroll.passive="updateFollowPreference"
  >
    <div v-if="props.loading" class="message-list__state" role="status">
      正在加载消息…
    </div>
    <div
      v-else-if="
        props.turns.length === 0 &&
        props.streamingMessages.length === 0 &&
        props.tools.length === 0
      "
      class="message-list__empty"
    >
      <p class="message-list__eyebrow">新对话</p>
      <h2>今天想一起完成什么？</h2>
      <p>输入一个问题，或者描述你希望达成的目标。</p>
    </div>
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
      <template v-for="entry in entries" :key="entry.key">
        <AppMessageBubble
          v-if="entry.kind === 'user'"
          :message-id="entry.messageId"
          role="user"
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
</template>
