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

type ConversationMenuCommand = "rename" | "remove";
const RENAME_COMMAND: ConversationMenuCommand = "rename";
const REMOVE_COMMAND: ConversationMenuCommand = "remove";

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

function handleMenuCommand(command: string | number | object): void {
  if (command === RENAME_COMMAND) {
    void beginRename();
    return;
  }
  if (command === REMOVE_COMMAND) {
    emit("remove", props.conversation.id);
  }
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
        对话标题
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
        回复中
      </span>
      <span
        v-else-if="props.conversation.agent_status === 'failed'"
        class="conversation-item__failed"
      >
        需处理
      </span>
    </button>
    <div v-if="!editing" class="conversation-item__actions" @click.stop>
      <ElDropdown
        trigger="click"
        placement="bottom-end"
        popper-class="conversation-item-menu"
        :show-arrow="false"
        @command="handleMenuCommand"
      >
        <button
          type="button"
          class="icon-button conversation-item__more"
          :aria-label="`${props.conversation.title} 的更多操作`"
          aria-haspopup="menu"
          @click.stop
        >
          <svg
            class="conversation-item__more-icon"
            viewBox="0 0 24 24"
            aria-hidden="true"
            focusable="false"
          >
            <circle cx="5" cy="12" r="1.7" />
            <circle cx="12" cy="12" r="1.7" />
            <circle cx="19" cy="12" r="1.7" />
          </svg>
        </button>
        <template #dropdown>
          <ElDropdownMenu>
            <ElDropdownItem command="rename" text-value="重命名">
              <svg
                class="conversation-item-menu__icon"
                viewBox="0 0 24 24"
                aria-hidden="true"
                focusable="false"
              >
                <path d="M4 20h4l11-11-4-4L4 16v4Z" />
                <path d="m13.5 6.5 4 4" />
              </svg>
              <span>重命名</span>
            </ElDropdownItem>
            <ElDropdownItem
              command="remove"
              text-value="删除对话"
              class="conversation-item-menu__danger"
            >
              <svg
                class="conversation-item-menu__icon"
                viewBox="0 0 24 24"
                aria-hidden="true"
                focusable="false"
              >
                <path d="M4 7h16" />
                <path d="M9 7V4h6v3" />
                <path d="m6 7 1 13h10l1-13" />
                <path d="M10 11v5M14 11v5" />
              </svg>
              <span>删除对话</span>
            </ElDropdownItem>
          </ElDropdownMenu>
        </template>
      </ElDropdown>
    </div>
  </li>
</template>
