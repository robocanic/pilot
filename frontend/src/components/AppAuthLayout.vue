<script setup lang="ts">
import AppBrandLockup from "./AppBrandLockup.vue";
import AppThemeToggle from "./AppThemeToggle.vue";

defineProps<{
  title: string;
  description: string;
}>();

defineSlots<{
  default: () => unknown;
  footer: () => unknown;
}>();
</script>

<template>
  <main class="auth-layout">
    <AppThemeToggle
      class="auth-layout__theme-toggle"
      :size="17"
      test-id="theme-toggle"
    />
    <section class="auth-card" :aria-labelledby="`${title}-heading`">
      <AppBrandLockup
        class="auth-card__brand"
        size="sm"
        mood="idle"
        interactive
      />
      <h1 :id="`${title}-heading`">{{ title }}</h1>
      <p class="auth-card__description">{{ description }}</p>
      <slot />
      <footer class="auth-card__footer">
        <slot name="footer" />
      </footer>
    </section>
  </main>
</template>
