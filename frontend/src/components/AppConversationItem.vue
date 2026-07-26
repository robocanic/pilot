<script setup lang="ts">
import { nextTick, ref } from "vue";

import type { ConversationSummary } from "@/types";

const props = defineProps<{
  conversation: ConversationSummary;
  active: boolean;
}>();

const emit = defineEmits<{
  select: [conversationId: string];
  rename: [conversationId: string, title: string];
  remove: [conversationId: string];
}>();

const editing = ref(false);
const titleDraft = ref("");
const titleInput = ref<HTMLInputElement | null>(null);

async function beginRename(): Promise<void> {
  titleDraft.value = props.conversation.title;
  editing.value = true;
  await nextTick();
  titleInput.value?.focus();
  titleInput.value?.select();
}

function commitRename(): void {
  if (!editing.value) {
    return;
  }
  const title = titleDraft.value.trim();
  editing.value = false;
  if (title.length > 0 && title !== props.conversation.title) {
    emit("rename", props.conversation.id, title);
  }
}

function cancelRename(): void {
  editing.value = false;
}
</script>

<template>
  <li
    class="conversation-item"
    :class="{ 'conversation-item--active': props.active }"
    :data-conversation-id="props.conversation.id"
    data-testid="conversation-item"
  >
    <form v-if="editing" class="conversation-item__edit" @submit.prevent="commitRename">
      <label class="visually-hidden" :for="`title-${props.conversation.id}`">
        Conversation title
      </label>
      <input
        :id="`title-${props.conversation.id}`"
        ref="titleInput"
        v-model="titleDraft"
        maxlength="120"
        @keydown.esc.prevent="cancelRename"
        @blur="commitRename"
      />
    </form>
    <button
      v-else
      type="button"
      class="conversation-item__select"
      :aria-current="props.active ? 'page' : undefined"
      @click="emit('select', props.conversation.id)"
    >
      <span class="conversation-item__title">{{ props.conversation.title }}</span>
      <span
        v-if="props.conversation.agent_status === 'running'"
        class="conversation-item__running"
        role="status"
      >
        Running
      </span>
      <span
        v-else-if="props.conversation.agent_status === 'failed'"
        class="conversation-item__failed"
      >
        Needs attention
      </span>
    </button>
    <div class="conversation-item__actions">
      <button
        type="button"
        class="icon-button"
        :aria-label="`Rename ${props.conversation.title}`"
        @click="beginRename"
      >
        <span aria-hidden="true">✎</span>
      </button>
      <button
        type="button"
        class="icon-button"
        :aria-label="`Delete ${props.conversation.title}`"
        @click="emit('remove', props.conversation.id)"
      >
        <span aria-hidden="true">×</span>
      </button>
    </div>
  </li>
</template>
