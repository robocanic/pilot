<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from "vue";

import type {
  DisplayMessage,
  StreamingAssistant,
  ToolDisplay,
} from "@/stores";

import AppMessageBubble from "./AppMessageBubble.vue";
import AppToolCallCard from "./AppToolCallCard.vue";
import { buildMessageListEntries } from "./message-list-model";
import { shouldFollowLatest } from "./message-list-scroll";

const props = defineProps<{
  messages: readonly DisplayMessage[];
  streamingMessages: readonly StreamingAssistant[];
  tools: readonly ToolDisplay[];
  loading: boolean;
}>();

const scroller = ref<HTMLElement | null>(null);
const followsLatest = ref(true);
const BOTTOM_TOLERANCE_PX = 72;
const entries = computed(() =>
  buildMessageListEntries(
    props.messages,
    props.streamingMessages,
    props.tools,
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
        entry.kind === "message"
          ? `${entry.key}:${entry.content ?? ""}`
          : `${entry.key}:${entry.status}`,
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
    aria-label="Conversation messages"
    data-testid="message-list"
    @scroll.passive="updateFollowPreference"
  >
    <div v-if="props.loading" class="message-list__state" role="status">
      Loading messages…
    </div>
    <div
      v-else-if="
        props.messages.length === 0 &&
        props.streamingMessages.length === 0 &&
        props.tools.length === 0
      "
      class="message-list__empty"
    >
      <p class="message-list__eyebrow">New conversation</p>
      <h2>What would you like to work on?</h2>
      <p>Start with a question or describe the outcome you need.</p>
    </div>
    <div v-else class="message-list__content">
      <template v-for="entry in entries" :key="entry.key">
        <AppMessageBubble
          v-if="entry.kind === 'message'"
          :message-id="entry.messageId"
          :role="entry.role"
          :content="entry.content"
          :streaming="entry.streaming"
        />
        <AppToolCallCard
          v-else
          :tool-call-id="entry.toolCallId"
          :name="entry.name"
          :arguments-text="entry.argumentsText"
          :result="entry.result"
          :status="entry.status"
          :error-message="entry.errorMessage"
        />
      </template>
    </div>
  </section>
</template>
