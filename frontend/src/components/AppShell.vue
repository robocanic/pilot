<script setup lang="ts">
import {
  Menu,
  PanelLeftClose,
  PanelLeftOpen,
  SquarePen,
} from "@lucide/vue";

import AppAccountMenu from "./AppAccountMenu.vue";
import AppThemeToggle from "./AppThemeToggle.vue";

withDefaults(
  defineProps<{
    displayName?: string | null;
    logoutLoading?: boolean;
    emptyStage?: boolean;
  }>(),
  {
    displayName: null,
    logoutLoading: false,
    emptyStage: false,
  },
);

const emit = defineEmits<{
  logout: [];
  create: [];
  openShortcuts: [];
}>();

const mobileOpen = defineModel<boolean>("mobileOpen", { required: true });
const sidebarCollapsed = defineModel<boolean>("sidebarCollapsed", {
  required: true,
});

defineSlots<{
  sidebar: () => unknown;
  header: () => unknown;
  banner?: () => unknown;
  default: () => unknown;
  composer?: () => unknown;
}>();

function handleCreateFromHeader(): void {
  mobileOpen.value = false;
  emit("create");
}

function handleOpenShortcuts(): void {
  mobileOpen.value = false;
  emit("openShortcuts");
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
          <AppAccountMenu
            :display-name="displayName"
            :logout-loading="logoutLoading"
            :show-shortcuts="true"
            @logout="emit('logout')"
            @open-shortcuts="handleOpenShortcuts"
          />
          <AppThemeToggle
            class="app-shell__theme-toggle"
            :size="16"
            test-id="theme-toggle"
          />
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
      <div v-if="$slots.banner" class="app-shell__banner">
        <slot name="banner" />
      </div>
      <div class="app-shell__content">
        <slot />
      </div>
      <footer v-if="$slots.composer" class="app-shell__composer">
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
          <AppAccountMenu
            :display-name="displayName"
            :logout-loading="logoutLoading"
            :show-shortcuts="false"
            @logout="emit('logout')"
          />
          <AppThemeToggle class="app-shell__theme-toggle" :size="16" />
        </footer>
      </div>
    </ElDrawer>
  </div>
</template>
