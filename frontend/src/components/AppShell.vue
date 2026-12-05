<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from "vue";
import {
  ChevronsUpDown,
  Keyboard,
  LogOut,
  Menu,
  Moon,
  PanelLeftClose,
  PanelLeftOpen,
  SquarePen,
  Sun,
  X,
} from "@lucide/vue";

import { useTheme } from "@/composables";

withDefaults(
  defineProps<{
    displayName?: string | null;
    logoutLoading?: boolean;
    logoutError?: string | null;
    emptyStage?: boolean;
  }>(),
  {
    displayName: null,
    logoutLoading: false,
    logoutError: null,
    emptyStage: false,
  },
);

const emit = defineEmits<{
  logout: [];
  create: [];
}>();

const mobileOpen = defineModel<boolean>("mobileOpen", { required: true });
const sidebarCollapsed = defineModel<boolean>("sidebarCollapsed", {
  required: true,
});

defineSlots<{
  sidebar: () => unknown;
  header: () => unknown;
  default: () => unknown;
  composer: () => unknown;
}>();

const { theme, toggleTheme } = useTheme();
const accountMenuOpen = ref(false);
const shortcutsOpen = ref(false);
const desktopAccountRef = ref<HTMLElement | null>(null);
const mobileAccountRef = ref<HTMLElement | null>(null);

function toggleAccountMenu(): void {
  accountMenuOpen.value = !accountMenuOpen.value;
}

function closeOverlays(): void {
  accountMenuOpen.value = false;
  shortcutsOpen.value = false;
}

function openShortcuts(): void {
  accountMenuOpen.value = false;
  mobileOpen.value = false;
  shortcutsOpen.value = true;
}

function handleDocumentClick(event: MouseEvent): void {
  if (!accountMenuOpen.value) {
    return;
  }
  const target = event.target;
  if (!(target instanceof Node)) {
    return;
  }
  if (
    desktopAccountRef.value?.contains(target) ||
    mobileAccountRef.value?.contains(target)
  ) {
    return;
  }
  accountMenuOpen.value = false;
}

function handleDocumentKeydown(event: KeyboardEvent): void {
  if (event.key === "Escape") {
    closeOverlays();
  }
}

onMounted(() => {
  if (typeof document !== "undefined") {
    document.addEventListener("click", handleDocumentClick);
    document.addEventListener("keydown", handleDocumentKeydown);
  }
});

onBeforeUnmount(() => {
  if (typeof document !== "undefined") {
    document.removeEventListener("click", handleDocumentClick);
    document.removeEventListener("keydown", handleDocumentKeydown);
  }
});

function handleCreateFromHeader(): void {
  mobileOpen.value = false;
  emit("create");
}
</script>

<template>
  <div
    class="app-shell"
    :class="{
      'app-shell--sidebar-collapsed': sidebarCollapsed,
      'app-shell--empty-stage': emptyStage,
    }"
    data-testid="desktop-layout"
  >
    <div class="app-shell__sidebar">
      <div class="app-shell__sidebar-inner">
        <button
          v-if="!sidebarCollapsed"
          type="button"
          class="icon-button app-shell__sidebar-collapse"
          aria-label="收起对话列表"
          title="收起对话列表 (⌘\)"
          data-testid="sidebar-toggle"
          @click="sidebarCollapsed = true"
        >
          <PanelLeftClose :size="17" :stroke-width="1.75" aria-hidden="true" />
        </button>
        <div class="app-shell__sidebar-body">
          <slot name="sidebar" />
        </div>
        <footer class="app-shell__sidebar-footer">
          <div ref="desktopAccountRef" class="app-shell__account">
            <button
              type="button"
              class="app-shell__account-trigger"
              :aria-expanded="accountMenuOpen"
              aria-haspopup="menu"
              :aria-label="`账号菜单：${displayName ?? '当前用户'}`"
              @click.stop="toggleAccountMenu"
            >
              <span class="app-shell__avatar" aria-hidden="true">
                {{ (displayName ?? "账").slice(0, 1).toUpperCase() }}
              </span>
              <span class="app-shell__account-name">{{ displayName ?? "账号" }}</span>
              <ChevronsUpDown
                class="app-shell__account-chevron"
                :size="14"
                :stroke-width="1.75"
                aria-hidden="true"
              />
            </button>
            <Transition name="pilot-pop">
              <div
                v-show="accountMenuOpen"
                class="app-shell__account-menu"
                role="menu"
              >
                <p v-if="logoutError" class="app-shell__account-error" role="alert">
                  {{ logoutError }}
                </p>
                <button
                  type="button"
                  class="app-shell__menu-item"
                  role="menuitem"
                  @click="openShortcuts"
                >
                  <Keyboard :size="15" :stroke-width="1.75" aria-hidden="true" />
                  <span>快捷键说明</span>
                </button>
                <button
                  type="button"
                  class="app-shell__menu-item app-shell__menu-item--danger"
                  role="menuitem"
                  :disabled="logoutLoading"
                  @click="emit('logout')"
                >
                  <LogOut :size="15" :stroke-width="1.75" aria-hidden="true" />
                  <span>{{ logoutLoading ? "正在退出…" : "退出登录" }}</span>
                </button>
              </div>
            </Transition>
          </div>
          <button
            type="button"
            class="icon-button app-shell__theme-toggle"
            :aria-label="theme === 'dark' ? '切换到浅色模式' : '切换到深色模式'"
            :title="theme === 'dark' ? '切换到浅色模式' : '切换到深色模式'"
            data-testid="theme-toggle"
            @click="toggleTheme"
          >
            <Transition name="pilot-icon-swap" mode="out-in">
              <Sun
                v-if="theme === 'dark'"
                key="sun"
                :size="16"
                :stroke-width="1.75"
                aria-hidden="true"
              />
              <Moon
                v-else
                key="moon"
                :size="16"
                :stroke-width="1.75"
                aria-hidden="true"
              />
            </Transition>
          </button>
        </footer>
      </div>
    </div>

    <main class="app-shell__main">
      <header class="app-shell__header">
        <div v-if="sidebarCollapsed" class="app-shell__collapsed-controls">
          <button
            type="button"
            class="icon-button app-shell__sidebar-expand"
            aria-label="展开对话列表"
            title="展开对话列表 (⌘\)"
            data-testid="sidebar-toggle"
            @click="sidebarCollapsed = false"
          >
            <PanelLeftOpen :size="17" :stroke-width="1.75" aria-hidden="true" />
          </button>
          <button
            type="button"
            class="icon-button app-shell__header-new"
            aria-label="新建对话"
            title="新建对话 (⌘K)"
            @click="handleCreateFromHeader"
          >
            <SquarePen :size="16" :stroke-width="1.75" aria-hidden="true" />
          </button>
        </div>
        <button
          type="button"
          class="icon-button app-shell__menu"
          aria-label="打开对话列表"
          data-testid="mobile-menu"
          @click="mobileOpen = true"
        >
          <Menu :size="19" :stroke-width="1.75" aria-hidden="true" />
        </button>
        <slot name="header" />
        <button
          type="button"
          class="icon-button app-shell__mobile-new"
          aria-label="新建对话"
          title="新建对话"
          @click="handleCreateFromHeader"
        >
          <SquarePen :size="18" :stroke-width="1.75" aria-hidden="true" />
        </button>
      </header>
      <div class="app-shell__content">
        <slot />
      </div>
      <footer class="app-shell__composer">
        <slot name="composer" />
      </footer>
    </main>

    <ElDrawer
      v-model="mobileOpen"
      class="app-shell__drawer"
      direction="ltr"
      size="min(86vw, 20rem)"
      :with-header="false"
      aria-label="对话导航"
      data-testid="mobile-drawer"
    >
      <div class="app-shell__drawer-inner">
        <div class="app-shell__sidebar-body">
          <slot name="sidebar" />
        </div>
        <footer class="app-shell__sidebar-footer">
          <div ref="mobileAccountRef" class="app-shell__account">
            <button
              type="button"
              class="app-shell__account-trigger"
              :aria-expanded="accountMenuOpen"
              aria-haspopup="menu"
              :aria-label="`账号菜单：${displayName ?? '当前用户'}`"
              @click.stop="toggleAccountMenu"
            >
              <span class="app-shell__avatar" aria-hidden="true">
                {{ (displayName ?? "账").slice(0, 1).toUpperCase() }}
              </span>
              <span class="app-shell__account-name">{{ displayName ?? "账号" }}</span>
              <ChevronsUpDown
                class="app-shell__account-chevron"
                :size="14"
                :stroke-width="1.75"
                aria-hidden="true"
              />
            </button>
            <Transition name="pilot-pop">
              <div
                v-show="accountMenuOpen"
                class="app-shell__account-menu"
                role="menu"
              >
                <p v-if="logoutError" class="app-shell__account-error" role="alert">
                  {{ logoutError }}
                </p>
                <button
                  type="button"
                  class="app-shell__menu-item app-shell__menu-item--danger"
                  role="menuitem"
                  :disabled="logoutLoading"
                  @click="emit('logout')"
                >
                  <LogOut :size="15" :stroke-width="1.75" aria-hidden="true" />
                  <span>{{ logoutLoading ? "正在退出…" : "退出登录" }}</span>
                </button>
              </div>
            </Transition>
          </div>
          <button
            type="button"
            class="icon-button app-shell__theme-toggle"
            :aria-label="theme === 'dark' ? '切换到浅色模式' : '切换到深色模式'"
            :title="theme === 'dark' ? '切换到浅色模式' : '切换到深色模式'"
            @click="toggleTheme"
          >
            <Sun
              v-if="theme === 'dark'"
              :size="17"
              :stroke-width="1.75"
              aria-hidden="true"
            />
            <Moon
              v-else
              :size="17"
              :stroke-width="1.75"
              aria-hidden="true"
            />
          </button>
        </footer>
      </div>
    </ElDrawer>

    <Transition name="pilot-fade">
      <div
        v-if="shortcutsOpen"
        class="pilot-dialog-backdrop"
        role="presentation"
        @click.self="shortcutsOpen = false"
      >
        <section
          class="pilot-dialog"
          role="dialog"
          aria-modal="true"
          aria-labelledby="pilot-shortcuts-title"
        >
          <header class="pilot-dialog__header">
            <h2 id="pilot-shortcuts-title">快捷键与操作指南</h2>
            <button
              type="button"
              class="icon-button"
              aria-label="关闭快捷键说明"
              @click="shortcutsOpen = false"
            >
              <X :size="16" :stroke-width="1.75" aria-hidden="true" />
            </button>
          </header>
          <dl class="pilot-shortcuts-list">
            <div class="pilot-shortcuts-list__row">
              <dt>新建经营对话</dt>
              <dd><kbd>⌘</kbd><kbd>K</kbd></dd>
            </div>
            <div class="pilot-shortcuts-list__row">
              <dt>收起 / 展开侧栏</dt>
              <dd><kbd>⌘</kbd><kbd>\</kbd></dd>
            </div>
            <div class="pilot-shortcuts-list__row">
              <dt>聚焦对话输入框</dt>
              <dd><kbd>⌘</kbd><kbd>/</kbd></dd>
            </div>
            <div class="pilot-shortcuts-list__row">
              <dt>发送消息 / 换行</dt>
              <dd><kbd>Enter</kbd> / <kbd>Shift</kbd><kbd>Enter</kbd></dd>
            </div>
            <div class="pilot-shortcuts-list__row">
              <dt>关闭浮层或取消重命名</dt>
              <dd><kbd>Esc</kbd></dd>
            </div>
          </dl>
        </section>
      </div>
    </Transition>
  </div>
</template>
