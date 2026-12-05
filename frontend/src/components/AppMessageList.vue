<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { ArrowDown, Globe, Mic, Sparkles, TrendingDown } from "@lucide/vue";

import type {
  StreamingAssistant,
  ToolDisplay,
  TurnViewModel,
} from "@/stores";
import type { EntityId } from "@/types";

import AppAgentLoop from "./AppAgentLoop.vue";
import AppBrandMark from "./AppBrandMark.vue";
import AppMessageBubble from "./AppMessageBubble.vue";
import { buildTurnListEntries } from "./message-list-model";
import { shouldFollowLatest } from "./message-list-scroll";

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
  }>(),
  {
    activeTurnId: null,
    displayName: null,
    hasMore: false,
    loadingOlder: false,
  },
);

const emit = defineEmits<{
  "load-older": [];
  quickPrompt: [prompt: string];
}>();

interface StarterPrompt {
  readonly id: string;
  readonly title: string;
  readonly prompt: string;
  readonly icon: "trend" | "copy" | "live" | "research";
}

const starterPrompts: readonly StarterPrompt[] = [
  {
    id: "conversion",
    title: "复盘转化率下滑",
    prompt: "帮我拆解主力商品昨日转化率下滑的可能原因，并给出今天可立刻执行的 3 条优化动作。",
    icon: "trend",
  },
  {
    id: "sku-copy",
    title: "优化商品卖点",
    prompt: "帮我提炼一款秋冬针织衫的核心差异化卖点，输出主图角标文案和详情页首屏三段话。",
    icon: "copy",
  },
  {
    id: "live-script",
    title: "写直播间三段话术",
    prompt: "帮我写一段 45 秒内能念完的直播间促单三段式话术：开场抛痛点、中段讲实测、尾段催下单。",
    icon: "live",
  },
  {
    id: "competitor",
    title: "拆解竞品与评价",
    prompt: "帮我梳理同类头部竞品常见的价格带策略与中差评痛点，列出我们能打差异化的切入点。",
    icon: "research",
  },
];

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
const showScrollToBottom = computed(
  () => !followsLatest.value && entries.value.length > 0 && !props.loading,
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

function jumpToLatest(): void {
  followsLatest.value = true;
  const element = scroller.value;
  if (element !== null) {
    element.scrollTo({ top: element.scrollHeight, behavior: "smooth" });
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
          <span class="pilot-skeleton pilot-skeleton--bubble" style="width: 58%"></span>
        </div>
        <div class="message-list__skeleton-assistant">
          <span class="pilot-skeleton pilot-skeleton--line" style="width: 30%"></span>
          <span class="pilot-skeleton pilot-skeleton--line" style="width: 92%"></span>
          <span class="pilot-skeleton pilot-skeleton--line" style="width: 78%"></span>
          <span class="pilot-skeleton pilot-skeleton--line" style="width: 64%"></span>
        </div>
      </div>
      <div
        v-else-if="
          props.turns.length === 0 &&
          props.streamingMessages.length === 0 &&
          props.tools.length === 0
        "
        class="message-list__empty"
      >
        <div class="message-list__hero">
          <AppBrandMark size="lg" mood="idle" interactive show-shadow />
          <div class="message-list__greeting">
            <p class="message-list__hi">
              {{ props.displayName ? `Hi, ${props.displayName}` : "Hi, 欢迎回来" }}
            </p>
            <h2>今天想一起处理什么？</h2>
          </div>
        </div>
        <div class="message-list__starters" role="group" aria-label="电商高频快捷提问">
          <button
            v-for="starter in starterPrompts"
            :key="starter.id"
            type="button"
            class="starter-chip"
            @click="emit('quickPrompt', starter.prompt)"
          >
            <TrendingDown
              v-if="starter.icon === 'trend'"
              class="starter-chip__icon"
              :size="15"
              :stroke-width="1.75"
              aria-hidden="true"
            />
            <Sparkles
              v-else-if="starter.icon === 'copy'"
              class="starter-chip__icon"
              :size="15"
              :stroke-width="1.75"
              aria-hidden="true"
            />
            <Mic
              v-else-if="starter.icon === 'live'"
              class="starter-chip__icon"
              :size="15"
              :stroke-width="1.75"
              aria-hidden="true"
            />
            <Globe
              v-else
              class="starter-chip__icon"
              :size="15"
              :stroke-width="1.75"
              aria-hidden="true"
            />
            <span>{{ starter.title }}</span>
          </button>
        </div>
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
    <Transition name="pilot-pop">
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
