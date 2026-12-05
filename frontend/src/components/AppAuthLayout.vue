<script setup lang="ts">
import { Moon, Sun } from "@lucide/vue";

import { useTheme } from "@/composables";
import AppBrandMark from "./AppBrandMark.vue";

defineProps<{
  title: string;
  description: string;
}>();

defineSlots<{
  default: () => unknown;
  footer: () => unknown;
}>();

const { theme, toggleTheme } = useTheme();
</script>

<template>
  <main class="auth-layout">
    <button
      type="button"
      class="icon-button auth-layout__theme-toggle"
      :aria-label="theme === 'dark' ? '切换到浅色模式' : '切换到深色模式'"
      :title="theme === 'dark' ? '切换到浅色模式' : '切换到深色模式'"
      data-testid="theme-toggle"
      @click="toggleTheme"
    >
      <Transition name="pilot-icon-swap" mode="out-in">
        <Sun
          v-if="theme === 'dark'"
          key="sun"
          :size="17"
          :stroke-width="1.75"
          aria-hidden="true"
        />
        <Moon
          v-else
          key="moon"
          :size="17"
          :stroke-width="1.75"
          aria-hidden="true"
        />
      </Transition>
    </button>
    <section class="auth-card" :aria-labelledby="`${title}-heading`">
      <div class="brand-lockup auth-card__brand">
        <AppBrandMark size="sm" mood="idle" interactive />
        <span class="brand-lockup__name">麦芽</span>
      </div>
      <h1 :id="`${title}-heading`">{{ title }}</h1>
      <p class="auth-card__description">{{ description }}</p>
      <slot />
      <footer class="auth-card__footer">
        <slot name="footer" />
      </footer>
    </section>
  </main>
</template>
