<script setup lang="ts">
const props = defineProps<{
  kind: "running" | "reconnecting" | "recovery" | "failed" | "error";
  message: string;
  actionLabel?: string;
}>();

const emit = defineEmits<{
  action: [];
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
    <span class="status-banner__indicator" aria-hidden="true"></span>
    <strong>{{ labels[props.kind] }}</strong>
    <span>{{ props.message }}</span>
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
