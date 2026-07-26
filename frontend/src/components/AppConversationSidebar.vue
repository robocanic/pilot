<script setup lang="ts">
import type { ConversationSummary } from "@/types";

import AppConversationItem from "./AppConversationItem.vue";

const props = defineProps<{
  conversations: readonly ConversationSummary[];
  currentId: string | null;
  loading: boolean;
  hasMore: boolean;
}>();

const emit = defineEmits<{
  create: [];
  select: [conversationId: string];
  rename: [conversationId: string, title: string];
  remove: [conversationId: string];
  loadMore: [];
}>();
</script>

<template>
  <aside class="conversation-sidebar" aria-label="Conversations" data-testid="sidebar">
    <header class="conversation-sidebar__header">
      <div>
        <p class="conversation-sidebar__product">Cloud Harness</p>
        <h1>Conversations</h1>
      </div>
      <button
        type="button"
        class="primary-button conversation-sidebar__new"
        aria-label="New conversation"
        data-testid="new-conversation"
        @click="emit('create')"
      >
        <span aria-hidden="true">＋</span>
        <span>New</span>
      </button>
    </header>
    <div v-if="props.loading && props.conversations.length === 0" class="conversation-sidebar__state">
      Loading conversations…
    </div>
    <div v-else-if="props.conversations.length === 0" class="conversation-sidebar__state">
      No conversations yet.
    </div>
    <nav v-else aria-label="Conversation history">
      <ul class="conversation-sidebar__list">
        <AppConversationItem
          v-for="conversation in props.conversations"
          :key="conversation.id"
          :conversation="conversation"
          :active="conversation.id === props.currentId"
          @select="emit('select', $event)"
          @rename="(id, title) => emit('rename', id, title)"
          @remove="emit('remove', $event)"
        />
      </ul>
    </nav>
    <button
      v-if="props.hasMore"
      type="button"
      class="secondary-button conversation-sidebar__more"
      :disabled="props.loading"
      @click="emit('loadMore')"
    >
      Load more
    </button>
  </aside>
</template>
