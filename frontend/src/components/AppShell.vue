<script setup lang="ts">
const mobileOpen = defineModel<boolean>("mobileOpen", { required: true });

defineSlots<{
  sidebar: () => unknown;
  header: () => unknown;
  default: () => unknown;
  composer: () => unknown;
}>();
</script>

<template>
  <div class="app-shell" data-testid="desktop-layout">
    <div class="app-shell__sidebar">
      <slot name="sidebar" />
    </div>
    <main class="app-shell__main">
      <header class="app-shell__header">
        <button
          type="button"
          class="icon-button app-shell__menu"
          aria-label="Open conversations"
          data-testid="mobile-menu"
          @click="mobileOpen = true"
        >
          <span aria-hidden="true">☰</span>
        </button>
        <slot name="header" />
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
      aria-label="Conversation navigation"
      data-testid="mobile-drawer"
    >
      <slot name="sidebar" />
    </ElDrawer>
  </div>
</template>
