<script setup lang="ts">
import AppMarkdown from "./AppMarkdown.vue";

const props = defineProps<{
  messageId: string;
  content: string | null;
}>();
</script>

<template>
  <article
    class="message-bubble message-bubble--user"
    aria-label="你的消息"
    :data-message-id="props.messageId"
    data-testid="message"
  >
    <Bubble
      placement="end"
      variant="filled"
      max-width="min(50rem, 100%)"
      no-style
    >
      <template #content>
        <div class="message-bubble__surface">
          <AppMarkdown v-if="props.content" :content="props.content" />
        </div>
      </template>
    </Bubble>
  </article>
</template>
