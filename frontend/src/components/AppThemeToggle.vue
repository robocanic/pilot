<script setup lang="ts">
import { Moon, Sun } from "@lucide/vue";

import { useTheme } from "@/composables";

const props = withDefaults(
  defineProps<{
    size?: number;
    testId?: string;
  }>(),
  {
    size: 16,
    testId: undefined,
  },
);

const { theme, toggleTheme } = useTheme();
</script>

<template>
  <button
    type="button"
    class="icon-button"
    :aria-label="theme === 'dark' ? '切换到浅色模式' : '切换到深色模式'"
    :title="theme === 'dark' ? '切换到浅色模式' : '切换到深色模式'"
    :data-testid="props.testId"
    @click="toggleTheme"
  >
    <Transition name="mera-icon-swap" mode="out-in">
      <Sun
        v-if="theme === 'dark'"
        key="sun"
        :size="props.size"
        :stroke-width="1.75"
        aria-hidden="true"
      />
      <Moon
        v-else
        key="moon"
        :size="props.size"
        :stroke-width="1.75"
        aria-hidden="true"
      />
    </Transition>
  </button>
</template>
