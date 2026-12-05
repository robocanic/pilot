<script setup lang="ts">
import { SquarePen } from "@lucide/vue";

import type { ConversationSummary } from "@/types";

import AppBrandMark from "./AppBrandMark.vue";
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
  <aside class="conversation-sidebar" aria-label="对话列表" data-testid="sidebar">
    <header class="conversation-sidebar__header">
      <div class="brand-lockup">
        <AppBrandMark size="sm" />
        <h1 class="brand-lockup__name">麦芽</h1>
      </div>
    </header>
    <div class="conversation-sidebar__toolbar">
      <button
        type="button"
        class="conversation-sidebar__new"
        aria-label="新建对话"
        data-testid="new-conversation"
        @click="emit('create')"
      >
        <span class="conversation-sidebar__new-label">
          <SquarePen
            class="conversation-sidebar__new-icon"
            :size="15"
            :stroke-width="1.75"
            aria-hidden="true"
          />
          <span>新建对话</span>
        </span>
        <kbd class="conversation-sidebar__kbd" aria-hidden="true">⌘K</kbd>
      </button>
    </div>
    <div
      v-if="props.loading && props.conversations.length === 0"
      class="conversation-sidebar__skeleton"
      role="status"
      aria-label="正在加载对话"
    >
      <span class="visually-hidden">正在加载对话…</span>
      <span class="pilot-skeleton pilot-skeleton--row" style="width: 82%"></span>
      <span class="pilot-skeleton pilot-skeleton--row" style="width: 68%"></span>
      <span class="pilot-skeleton pilot-skeleton--row" style="width: 90%"></span>
      <span class="pilot-skeleton pilot-skeleton--row" style="width: 58%"></span>
    </div>
    <div v-else-if="props.conversations.length === 0" class="conversation-sidebar__state">
      还没有历史对话
    </div>
    <nav v-else aria-label="历史对话">
      <p class="conversation-sidebar__section-title">最近对话</p>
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
      加载更多
    </button>
  </aside>
</template>
