<script setup lang="ts">
withDefaults(
  defineProps<{
    displayName?: string | null;
    logoutLoading?: boolean;
    logoutError?: string | null;
  }>(),
  {
    displayName: null,
    logoutLoading: false,
    logoutError: null,
  },
);

defineEmits<{
  logout: [];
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
</script>

<template>
  <div
    class="app-shell"
    :class="{ 'app-shell--sidebar-collapsed': sidebarCollapsed }"
    data-testid="desktop-layout"
  >
    <div class="app-shell__sidebar">
      <slot name="sidebar" />
    </div>
    <main class="app-shell__main">
      <header class="app-shell__header">
        <button
          type="button"
          class="icon-button app-shell__sidebar-toggle"
          :aria-label="sidebarCollapsed ? '展开对话列表' : '收起对话列表'"
          :title="sidebarCollapsed ? '展开对话列表' : '收起对话列表'"
          data-testid="sidebar-toggle"
          @click="sidebarCollapsed = !sidebarCollapsed"
        >
          <svg
            v-if="sidebarCollapsed"
            aria-hidden="true"
            viewBox="0 0 20 20"
          >
            <rect x="2.5" y="3" width="15" height="14" rx="2" />
            <path d="M7 3v14M10 10h4m0 0-1.75-1.75M14 10l-1.75 1.75" />
          </svg>
          <svg v-else aria-hidden="true" viewBox="0 0 20 20">
            <rect x="2.5" y="3" width="15" height="14" rx="2" />
            <path d="M7 3v14m7-7h-4m0 0 1.75-1.75M10 10l1.75 1.75" />
          </svg>
        </button>
        <button
          type="button"
          class="icon-button app-shell__menu"
          aria-label="打开对话列表"
          data-testid="mobile-menu"
          @click="mobileOpen = true"
        >
          <span aria-hidden="true">☰</span>
        </button>
        <slot name="header" />
        <details class="app-shell__account">
          <summary :aria-label="`账号菜单：${displayName ?? '当前用户'}`">
            {{ displayName ?? "账号" }}
          </summary>
          <div class="app-shell__account-menu">
            <p v-if="logoutError" role="alert">{{ logoutError }}</p>
            <button
              type="button"
              class="secondary-button"
              :disabled="logoutLoading"
              @click="$emit('logout')"
            >
              {{ logoutLoading ? "正在退出…" : "退出登录" }}
            </button>
          </div>
        </details>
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
      size="min(88vw, 21rem)"
      :with-header="false"
      aria-label="对话导航"
      data-testid="mobile-drawer"
    >
      <slot name="sidebar" />
    </ElDrawer>
  </div>
</template>
