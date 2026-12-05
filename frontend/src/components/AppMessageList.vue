<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from "vue";

import type {
  DisplayMessage,
  StreamingAssistant,
  ToolDisplay,
} from "@/stores";
import type { EntityId, TurnUsage } from "@/types";

import AppAgentLoop from "./AppAgentLoop.vue";
import AppMessageBubble from "./AppMessageBubble.vue";
import { buildMessageListEntries } from "./message-list-model";
import { shouldFollowLatest } from "./message-list-scroll";

const props = withDefaults(
  defineProps<{
    messages: readonly DisplayMessage[];
    streamingMessages: readonly StreamingAssistant[];
    tools: readonly ToolDisplay[];
    activeRequestMessageId?: EntityId | null;
    turnUsageByRequestId?: Readonly<Record<EntityId, TurnUsage>>;
    loading: boolean;
  }>(),
  {
    activeRequestMessageId: null,
    turnUsageByRequestId: () => ({}),
  },
);

const scroller = ref<HTMLElement | null>(null);
const followsLatest = ref(true);
const BOTTOM_TOLERANCE_PX = 72;
const entries = computed(() =>
  buildMessageListEntries(
    props.messages,
    props.streamingMessages,
    props.tools,
    props.activeRequestMessageId,
    props.turnUsageByRequestId,
  ),
);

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

watch(
  () => [
    entries.value.length,
    entries.value
      .map((entry) =>
        entry.kind === "user"
          ? `${entry.key}:${entry.content ?? ""}`
          : `${entry.key}:${entry.streaming}:${entry.usage?.total_tokens ?? ""}:${entry.items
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
    void scrollToLatestIfFollowing();
  },
);

onMounted(() => {
  void scrollToLatestIfFollowing();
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
        props.messages.length === 0 &&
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
      <template v-for="entry in entries" :key="entry.key">
        <AppMessageBubble
          v-if="entry.kind === 'user'"
          :message-id="entry.messageId"
          role="user"
          :content="entry.content"
        />
        <AppAgentLoop
          v-else
          :request-message-id="entry.requestMessageId"
          :items="entry.items"
          :streaming="entry.streaming"
          :usage="entry.usage"
        />
      </template>
    </div>
  </section>
</template>
