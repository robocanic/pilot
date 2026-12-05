<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useRoute } from "vue-router";
import { AlertTriangle } from "@lucide/vue";

import {
  AppChatComposer,
  AppConversationSidebar,
  AppMessageList,
  AppShell,
  AppStatusBanner,
} from "@/components";
import { ApiError } from "@/api";
import { useWorkspaceShortcuts } from "@/composables";
import { useSessionStore } from "@/stores";

import { useConversationWorkspace } from "./useConversationWorkspace";

const route = useRoute();
const workspace = useConversationWorkspace();
const session = useSessionStore();
const mobileOpen = ref(false);
const sidebarCollapsed = ref(false);
const logoutError = ref<string | null>(null);
const pendingDeleteId = ref<string | null>(null);
const deletingConversation = ref(false);
const cancelDeleteButton = ref<HTMLButtonElement | null>(null);
const composerRef = ref<InstanceType<typeof AppChatComposer> | null>(null);

const title = computed(() => workspace.current.value?.title ?? "新对话");
const agentStatusLabels = {
  idle: "空闲",
  running: "回复中",
  failed: "需处理",
} as const;

const showHeaderStatus = computed(() => {
  const status = workspace.current.value?.agent_status;
  return status === "running" || status === "failed";
});

const visibleBanner = computed(() => {
  const status = workspace.status.value;
  if (status === null || status.kind === "running") {
    return null;
  }
  return status;
});

const isEmptyStage = computed(
  () =>
    !workspace.loadingTurns.value &&
    workspace.turns.value.length === 0 &&
    workspace.streamingMessages.value.length === 0 &&
    workspace.tools.value.length === 0,
);

const pendingDeleteConversation = computed(() => {
  if (pendingDeleteId.value === null) {
    return null;
  }
  return (
    workspace.conversations.value.find(
      (item) => item.id === pendingDeleteId.value,
    ) ?? null
  );
});

async function initialize(): Promise<void> {
  await workspace.initialize();
}

async function selectConversation(conversationId: string): Promise<void> {
  mobileOpen.value = false;
  await workspace.navigateToConversation(conversationId);
}

async function handleCreateConversation(): Promise<void> {
  mobileOpen.value = false;
  await workspace.createConversation();
  await nextTick();
  composerRef.value?.focus();
}

async function handleQuickPrompt(prompt: string): Promise<void> {
  if (!workspace.inputEnabled.value || workspace.submitting.value) {
    return;
  }
  try {
    await workspace.sendMessage(prompt);
  } catch {
    // Error is surfaced through workspace.actionError.
  }
}

async function requestRemoveConversation(conversationId: string): Promise<void> {
  pendingDeleteId.value = conversationId;
  await nextTick();
  cancelDeleteButton.value?.focus();
}

function cancelRemoveConversation(): void {
  if (deletingConversation.value) {
    return;
  }
  pendingDeleteId.value = null;
}

async function confirmRemoveConversation(): Promise<void> {
  const id = pendingDeleteId.value;
  if (id === null || deletingConversation.value) {
    return;
  }
  deletingConversation.value = true;
  try {
    await workspace.removeConversation(id);
  } finally {
    deletingConversation.value = false;
    pendingDeleteId.value = null;
  }
}

function dismissBanner(): void {
  workspace.actionError.value = null;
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

useWorkspaceShortcuts({
  onNewConversation: () => {
    void handleCreateConversation();
  },
  onToggleSidebar: () => {
    sidebarCollapsed.value = !sidebarCollapsed.value;
  },
  onFocusComposer: () => {
    composerRef.value?.focus();
  },
  onEscape: () => {
    if (pendingDeleteId.value !== null) {
      cancelRemoveConversation();
    }
  },
});

watch(
  () => route.params.conversationId,
  (next, previous) => {
    const nextId = typeof next === "string" ? next : null;
    const previousId = typeof previous === "string" ? previous : null;
    if (nextId !== null && nextId !== previousId) {
      void workspace.openConversation(nextId);
    } else if (nextId === null && previousId !== null) {
      workspace.enterDraft();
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
    :empty-stage="isEmptyStage"
    @logout="logout"
    @create="handleCreateConversation"
  >
    <template #sidebar>
      <AppConversationSidebar
        :conversations="workspace.conversations.value"
        :current-id="workspace.current.value?.id ?? null"
        :loading="workspace.loadingConversations.value"
        :has-more="workspace.hasMoreConversations.value"
        @create="handleCreateConversation"
        @select="selectConversation"
        @rename="workspace.renameConversation"
        @remove="requestRemoveConversation"
        @load-more="workspace.loadMore"
      />
    </template>
    <template #header>
      <div class="workspace-header">
        <h2>{{ title }}</h2>
        <span
          v-if="showHeaderStatus && workspace.current.value"
          class="workspace-header__status"
          :class="`workspace-header__status--${workspace.current.value.agent_status}`"
        >
          <span class="workspace-header__status-dot" aria-hidden="true"></span>
          <span>{{ agentStatusLabels[workspace.current.value.agent_status] }}</span>
        </span>
      </div>
    </template>

    <Transition name="pilot-banner">
      <AppStatusBanner
        v-if="visibleBanner"
        :kind="visibleBanner.kind"
        :message="visibleBanner.message"
        :action-label="visibleBanner.actionLabel"
        :dismissible="visibleBanner.kind === 'error'"
        @action="workspace.recoverStream"
        @dismiss="dismissBanner"
      />
    </Transition>
    <AppMessageList
      :turns="workspace.turns.value"
      :active-turn-id="workspace.activeTurnId.value"
      :streaming-messages="workspace.streamingMessages.value"
      :tools="workspace.tools.value"
      :display-name="session.user?.display_name ?? null"
      :loading="workspace.loadingTurns.value"
      :has-more="workspace.hasMoreTurns.value"
      :loading-older="workspace.loadingOlderTurns.value"
      @load-older="workspace.loadOlderTurns"
      @quick-prompt="handleQuickPrompt"
    />

    <template #composer>
      <AppChatComposer
        ref="composerRef"
        :disabled="!workspace.inputEnabled.value"
        :loading="workspace.submitting.value"
        :max-length="workspace.maxMessageLength.value"
        :placeholder="
          workspace.current.value === null
            ? '输入经营问题，开始新对话'
            : workspace.inputEnabled.value
              ? '给麦芽发送消息'
              : '正在等待当前回复完成'
        "
        :on-send="workspace.sendMessage"
      />
    </template>
  </AppShell>

  <Transition name="pilot-fade">
    <div
      v-if="pendingDeleteConversation"
      class="pilot-dialog-backdrop"
      role="presentation"
      @click.self="cancelRemoveConversation"
    >
      <section
        class="pilot-dialog pilot-dialog--danger"
        role="alertdialog"
        aria-modal="true"
        aria-labelledby="delete-conversation-title"
        aria-describedby="delete-conversation-desc"
        data-testid="delete-confirm-dialog"
      >
        <div class="pilot-dialog__icon-head">
          <span class="pilot-dialog__warn-badge" aria-hidden="true">
            <AlertTriangle :size="18" :stroke-width="1.9" />
          </span>
          <h2 id="delete-conversation-title">删除这个对话？</h2>
        </div>
        <p id="delete-conversation-desc" class="pilot-dialog__body">
          将永久删除「<strong>{{ pendingDeleteConversation.title }}</strong>」及其全部消息记录，删除后无法恢复。
        </p>
        <div class="pilot-dialog__actions">
          <button
            ref="cancelDeleteButton"
            type="button"
            class="secondary-button"
            :disabled="deletingConversation"
            @click="cancelRemoveConversation"
          >
            取消
          </button>
          <button
            type="button"
            class="danger-button"
            :disabled="deletingConversation"
            data-testid="confirm-delete-conversation"
            @click="confirmRemoveConversation"
          >
            {{ deletingConversation ? "正在删除…" : "确认删除" }}
          </button>
        </div>
      </section>
    </div>
  </Transition>
</template>
