<script setup lang="ts">
import { nextTick, ref } from "vue";
import { AlertCircle, MoreHorizontal, Pencil, Trash2 } from "@lucide/vue";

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
    :class="{
      'conversation-item--active': props.active,
      'conversation-item--running': props.conversation.agent_status === 'running',
      'conversation-item--failed': props.conversation.agent_status === 'failed',
    }"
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
      <span class="conversation-item__title" :title="props.conversation.title">{{ props.conversation.title }}</span>
      <span
        v-if="props.conversation.agent_status === 'running'"
        class="conversation-item__running"
        role="status"
        title="回复中"
      >
        <span class="conversation-item__status-dot" aria-hidden="true"></span>
        <span class="visually-hidden">回复中</span>
      </span>
      <span
        v-else-if="props.conversation.agent_status === 'failed'"
        class="conversation-item__failed"
        title="需处理"
      >
        <AlertCircle :size="13" :stroke-width="1.9" aria-hidden="true" />
        <span class="visually-hidden">需处理</span>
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
          <MoreHorizontal
            class="conversation-item__more-icon"
            :size="16"
            :stroke-width="1.9"
            aria-hidden="true"
            focusable="false"
          />
        </button>
        <template #dropdown>
          <ElDropdownMenu>
            <ElDropdownItem command="rename" text-value="重命名">
              <Pencil
                class="conversation-item-menu__icon"
                :size="14"
                :stroke-width="1.75"
                aria-hidden="true"
                focusable="false"
              />
              <span>重命名</span>
            </ElDropdownItem>
            <ElDropdownItem
              command="remove"
              text-value="删除对话"
              class="conversation-item-menu__danger"
            >
              <Trash2
                class="conversation-item-menu__icon"
                :size="14"
                :stroke-width="1.75"
                aria-hidden="true"
                focusable="false"
              />
              <span>删除对话</span>
            </ElDropdownItem>
          </ElDropdownMenu>
        </template>
      </ElDropdown>
    </div>
  </li>
</template>
