<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useRoute } from "vue-router";

import {
  AppBrandMark,
  AppChatComposer,
  AppConfirmDialog,
  AppConversationSidebar,
  AppMessageList,
  AppShell,
  AppShortcutsDialog,
  AppStatusBanner,
} from "@/components";
import { useWorkspaceShortcuts } from "@/composables";
import { notifyError } from "@/errors";
import { useSessionStore } from "@/stores";

import { useConversationWorkspace } from "./useConversationWorkspace";

const route = useRoute();
const workspace = useConversationWorkspace();
const session = useSessionStore();
const mobileOpen = ref(false);
const sidebarCollapsed = ref(false);
const shortcutsOpen = ref(false);
const pendingDeleteId = ref<string | null>(null);
const deletingConversation = ref(false);
const composerRef = ref<InstanceType<typeof AppChatComposer> | null>(null);

const title = computed(() => {
  if (workspace.conversationNotFound.value) {
    return "对话不存在";
  }
  return workspace.current.value?.title ?? "新对话";
});
const agentStatusLabels = {
  idle: "空闲",
  running: "回复中",
  failed: "需处理",
} as const;

const showHeaderStatus = computed(() => {
  const status = workspace.current.value?.agent_status;
  return status === "running" || status === "failed";
});

const visibleBanner = computed(() => workspace.status.value);

const isEmptyStage = computed(
  () =>
    !workspace.conversationNotFound.value &&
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
    // Error is surfaced once via L2 Toast in workspace.sendMessage.
  }
}

function requestRemoveConversation(conversationId: string): void {
  pendingDeleteId.value = conversationId;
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

async function logout(): Promise<void> {
  if (session.loading) {
    return;
  }
  try {
    await session.logout();
  } catch (error: unknown) {
    notifyError(error, "logout");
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
    if (shortcutsOpen.value) {
      shortcutsOpen.value = false;
      return;
    }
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
    :empty-stage="isEmptyStage"
    @logout="logout"
    @create="handleCreateConversation"
    @open-shortcuts="shortcutsOpen = true"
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
    <template #banner>
      <Transition name="mera-banner">
        <AppStatusBanner
          v-if="visibleBanner"
          :kind="visibleBanner.kind"
          :message="visibleBanner.message"
          :action-label="visibleBanner.actionLabel"
          @action="workspace.recoverStream"
        />
      </Transition>
    </template>

    <section
      v-if="workspace.conversationNotFound.value"
      class="conversation-not-found"
      aria-labelledby="conversation-not-found-heading"
      data-testid="conversation-not-found"
    >
      <div class="conversation-not-found__card">
        <AppBrandMark size="md" mood="error" />
        <h2 id="conversation-not-found-heading">该对话不存在或已被删除</h2>
        <p class="conversation-not-found__desc">
          你可能访问了已删除的对话或无效链接，可以随时开启一段新的经营对话。
        </p>
        <button
          type="button"
          class="primary-button"
          data-testid="conversation-not-found-new"
          @click="handleCreateConversation"
        >
          开始新对话
        </button>
      </div>
    </section>
    <AppMessageList
      v-else
      :turns="workspace.turns.value"
      :active-turn-id="workspace.activeTurnId.value"
      :streaming-messages="workspace.streamingMessages.value"
      :tools="workspace.tools.value"
      :display-name="session.user?.display_name ?? null"
      :loading="workspace.loadingTurns.value"
      :has-more="workspace.hasMoreTurns.value"
      :loading-older="workspace.loadingOlderTurns.value"
      :messages-error="workspace.messagesError.value"
      @load-older="workspace.loadOlderTurns"
      @quick-prompt="handleQuickPrompt"
      @retry-messages="workspace.retryTurnMessages"
    />

    <template v-if="!workspace.conversationNotFound.value" #composer>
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

  <AppConfirmDialog
    :open="pendingDeleteConversation !== null"
    title="删除这个对话？"
    confirm-label="确认删除"
    loading-label="正在删除…"
    :loading="deletingConversation"
    danger
    test-id="delete-confirm-dialog"
    confirm-test-id="confirm-delete-conversation"
    @cancel="cancelRemoveConversation"
    @confirm="confirmRemoveConversation"
  >
    将永久删除「<strong>{{ pendingDeleteConversation?.title }}</strong>」及其全部消息记录，删除后无法恢复。
  </AppConfirmDialog>

  <AppShortcutsDialog
    :open="shortcutsOpen"
    @close="shortcutsOpen = false"
  />
</template>
