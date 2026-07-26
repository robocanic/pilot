<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useRoute } from "vue-router";

import {
  AppChatComposer,
  AppConversationSidebar,
  AppMessageList,
  AppShell,
  AppStatusBanner,
} from "@/components";

import { useConversationWorkspace } from "./useConversationWorkspace";

const route = useRoute();
const workspace = useConversationWorkspace();
const mobileOpen = ref(false);

const title = computed(() => workspace.current.value?.title ?? "New conversation");

async function initialize(): Promise<void> {
  await workspace.initialize();
}

async function selectConversation(conversationId: string): Promise<void> {
  mobileOpen.value = false;
  await workspace.navigateToConversation(conversationId);
}

watch(
  () => route.params.conversationId,
  (next, previous) => {
    const nextId = typeof next === "string" ? next : null;
    const previousId = typeof previous === "string" ? previous : null;
    if (nextId !== null && nextId !== previousId) {
      void workspace.openConversation(nextId);
    } else if (nextId === null && previousId !== null) {
      workspace.disconnect();
    }
  },
);

onMounted(() => {
  void initialize();
});

onBeforeUnmount(() => {
  workspace.disconnect();
});
</script>

<template>
  <AppShell v-model:mobile-open="mobileOpen">
    <template #sidebar>
      <AppConversationSidebar
        :conversations="workspace.conversations.value"
        :current-id="workspace.current.value?.id ?? null"
        :loading="workspace.loadingConversations.value"
        :has-more="workspace.hasMoreConversations.value"
        @create="workspace.createConversation"
        @select="selectConversation"
        @rename="workspace.renameConversation"
        @remove="workspace.removeConversation"
        @load-more="workspace.loadMore"
      />
    </template>
    <template #header>
      <div class="workspace-header">
        <div>
          <p class="workspace-header__eyebrow">Conversation</p>
          <h2>{{ title }}</h2>
        </div>
        <span v-if="workspace.current.value" class="workspace-header__status">
          {{ workspace.current.value.agent_status }}
        </span>
      </div>
    </template>

    <AppStatusBanner
      v-if="workspace.status.value"
      :kind="workspace.status.value.kind"
      :message="workspace.status.value.message"
    />
    <AppMessageList
      :messages="workspace.messages.value"
      :streaming-messages="workspace.streamingMessages.value"
      :tools="workspace.tools.value"
      :loading="workspace.loadingMessages.value"
    />

    <template #composer>
      <AppChatComposer
        :disabled="!workspace.inputEnabled.value"
        :loading="workspace.submitting.value"
        :max-length="workspace.maxMessageLength.value"
        :placeholder="
          workspace.current.value === null
            ? 'Create a conversation to begin'
            : workspace.inputEnabled.value
              ? 'Message Cloud Harness'
              : 'Waiting for the current response'
        "
        :on-send="workspace.sendMessage"
      />
    </template>
  </AppShell>
</template>
