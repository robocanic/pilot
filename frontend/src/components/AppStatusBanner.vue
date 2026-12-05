<script setup lang="ts">
import { Loader2, RefreshCw } from "@lucide/vue";

const props = withDefaults(
  defineProps<{
    kind: "reconnecting" | "recovery";
    message: string;
    actionLabel?: string;
  }>(),
  {
    actionLabel: undefined,
  },
);

const emit = defineEmits<{
  action: [];
}>();

const labels: Readonly<Record<typeof props.kind, string>> = {
  reconnecting: "正在重连",
  recovery: "连接已重置",
};
</script>

<template>
  <div
    class="status-banner"
    :class="`status-banner--${props.kind}`"
    role="status"
    data-testid="status-banner"
  >
    <Loader2
      v-if="props.kind === 'reconnecting'"
      class="status-banner__icon status-banner__icon--spin"
      :size="15"
      :stroke-width="2"
      aria-hidden="true"
    />
    <RefreshCw
      v-else
      class="status-banner__icon"
      :size="15"
      :stroke-width="1.9"
      aria-hidden="true"
    />
    <strong class="status-banner__label">{{ labels[props.kind] }}</strong>
    <span class="status-banner__message">{{ props.message }}</span>
    <button
      v-if="props.actionLabel"
      type="button"
      class="secondary-button status-banner__action"
      @click="emit('action')"
    >
      {{ props.actionLabel }}
    </button>
  </div>
</template>
