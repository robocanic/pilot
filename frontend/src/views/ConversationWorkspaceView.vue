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
import { ApiError } from "@/api";
import { useSessionStore } from "@/stores";

import { useConversationWorkspace } from "./useConversationWorkspace";

const route = useRoute();
const workspace = useConversationWorkspace();
const session = useSessionStore();
const mobileOpen = ref(false);
const sidebarCollapsed = ref(false);
const logoutError = ref<string | null>(null);

const title = computed(() => workspace.current.value?.title ?? "新对话");
const agentStatusLabels = {
  idle: "空闲",
  running: "回复中",
  failed: "需处理",
} as const;

async function initialize(): Promise<void> {
  await workspace.initialize();
}

async function selectConversation(conversationId: string): Promise<void> {
  mobileOpen.value = false;
  await workspace.navigateToConversation(conversationId);
}

async function logout(): Promise<void> {
  if (session.loading) {
    return;
  }
  logoutError.value = null;
  try {
    await session.logout();
  } catch (error: unknown) {
    logoutError.value =
      error instanceof ApiError &&
      (error.code === "auth_service_unavailable" || error.code === "network_error")
        ? "暂时无法退出，请稍后重试。"
        : "退出登录未能完成，请重试。";
  }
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
  <AppShell
    v-model:mobile-open="mobileOpen"
    v-model:sidebar-collapsed="sidebarCollapsed"
    :display-name="session.user?.display_name ?? null"
    :logout-loading="session.loading"
    :logout-error="logoutError"
    @logout="logout"
  >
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
        <h2>{{ title }}</h2>
        <div
          v-if="workspace.current.value || workspace.conversationTokenUsage.value !== null"
          class="workspace-header__meta"
        >
          <div
            v-if="workspace.conversationTokenUsage.value !== null"
            class="workspace-header__usage"
            data-testid="conversation-token-usage"
            aria-live="off"
          >
            {{
              `总计 ${workspace.conversationTokenUsage.value.total_tokens} tokens（输入 ${workspace.conversationTokenUsage.value.input_tokens} · 输出 ${workspace.conversationTokenUsage.value.output_tokens}）`
            }}
          </div>
          <span v-if="workspace.current.value" class="workspace-header__status">
            {{ agentStatusLabels[workspace.current.value.agent_status] }}
          </span>
        </div>
      </div>
    </template>

    <AppStatusBanner
      v-if="workspace.status.value"
      :kind="workspace.status.value.kind"
      :message="workspace.status.value.message"
      :action-label="workspace.status.value.actionLabel"
      @action="workspace.recoverStream"
    />
    <AppMessageList
      :messages="workspace.messages.value"
      :active-request-message-id="workspace.activeRequestMessageId.value"
      :streaming-messages="workspace.streamingMessages.value"
      :tools="workspace.tools.value"
      :turn-usage-by-request-id="workspace.turnUsageByRequestId.value"
      :loading="workspace.loadingMessages.value"
    />

    <template #composer>
      <AppChatComposer
        :disabled="!workspace.inputEnabled.value"
        :loading="workspace.submitting.value"
        :max-length="workspace.maxMessageLength.value"
        :placeholder="
          workspace.current.value === null
            ? '输入消息，开始新对话'
            : workspace.inputEnabled.value
              ? '给 Pilot 发送消息'
              : '正在等待当前回复完成'
        "
        :on-send="workspace.sendMessage"
      />
    </template>
  </AppShell>
</template>
