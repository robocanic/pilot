<script setup lang="ts">
import AppMarkdown from "./AppMarkdown.vue";

const props = withDefaults(
  defineProps<{
    messageId: string;
    role: "user" | "assistant";
    content: string | null;
    streaming?: boolean;
  }>(),
  {
    streaming: false,
  },
);
</script>

<template>
  <article
    class="message-bubble"
    :class="`message-bubble--${props.role}`"
    :aria-label="props.role === 'user' ? '你的消息' : 'Pilot 的消息'"
    :data-message-id="props.messageId"
    data-testid="message"
  >
    <Bubble
      :placement="props.role === 'user' ? 'end' : 'start'"
      :variant="props.role === 'user' ? 'filled' : 'borderless'"
      max-width="min(50rem, 100%)"
      no-style
    >
      <template #content>
        <div class="message-bubble__surface">
          <span class="message-bubble__label">
            {{ props.role === "user" ? "你" : "Pilot" }}
          </span>
          <AppMarkdown v-if="props.content" :content="props.content" />
          <p v-else-if="props.streaming" class="message-bubble__pending">
            正在思考<span aria-hidden="true">…</span>
          </p>
          <span v-if="props.streaming" class="message-bubble__streaming" role="status">
            正在生成回复
          </span>
        </div>
      </template>
    </Bubble>
  </article>
</template>
