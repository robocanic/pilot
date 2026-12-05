<script setup lang="ts">
import { AlertCircle, AlertTriangle, Loader2, RefreshCw, X } from "@lucide/vue";

const props = withDefaults(
  defineProps<{
    kind: "running" | "reconnecting" | "recovery" | "failed" | "error";
    message: string;
    actionLabel?: string;
    dismissible?: boolean;
  }>(),
  {
    actionLabel: undefined,
    dismissible: false,
  },
);

const emit = defineEmits<{
  action: [];
  dismiss: [];
}>();

const labels: Readonly<Record<typeof props.kind, string>> = {
  running: "正在回复",
  reconnecting: "正在重连",
  recovery: "连接已重置",
  failed: "回复失败",
  error: "操作失败",
};
</script>

<template>
  <div
    class="status-banner"
    :class="`status-banner--${props.kind}`"
    :role="props.kind === 'failed' || props.kind === 'error' ? 'alert' : 'status'"
    data-testid="status-banner"
  >
    <Loader2
      v-if="props.kind === 'running' || props.kind === 'reconnecting'"
      class="status-banner__icon status-banner__icon--spin"
      :size="15"
      :stroke-width="2"
      aria-hidden="true"
    />
    <RefreshCw
      v-else-if="props.kind === 'recovery'"
      class="status-banner__icon"
      :size="15"
      :stroke-width="1.9"
      aria-hidden="true"
    />
    <AlertTriangle
      v-else-if="props.kind === 'failed'"
      class="status-banner__icon"
      :size="15"
      :stroke-width="1.9"
      aria-hidden="true"
    />
    <AlertCircle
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
    <button
      v-if="props.dismissible"
      type="button"
      class="icon-button status-banner__dismiss"
      aria-label="关闭提示"
      @click="emit('dismiss')"
    >
      <X :size="14" :stroke-width="1.8" aria-hidden="true" />
    </button>
  </div>
</template>
