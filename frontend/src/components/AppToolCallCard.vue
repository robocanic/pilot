<script setup lang="ts">
import type { ToolDisplayStatus } from "@/stores";

const props = withDefaults(
  defineProps<{
    toolCallId: string;
    name: string;
    argumentsText?: string;
    result?: string | null;
    status: ToolDisplayStatus;
    errorMessage?: string | null;
  }>(),
  {
    argumentsText: "",
    result: null,
    errorMessage: null,
  },
);

const statusLabels: Readonly<Record<ToolDisplayStatus, string>> = {
  pending: "等待执行",
  started: "执行中",
  completed: "已完成",
  failed: "失败",
};
</script>

<template>
  <article
    class="tool-card"
    :class="`tool-card--${props.status}`"
    :aria-label="`${props.name || '工具'}：${statusLabels[props.status]}`"
    :data-tool-call-id="props.toolCallId"
    data-testid="tool-card"
  >
    <header class="tool-card__header">
      <span class="tool-card__icon" aria-hidden="true">⌘</span>
      <strong class="tool-card__name">{{ props.name || "工具调用" }}</strong>
      <span class="tool-card__status" role="status">
        {{ statusLabels[props.status] }}
      </span>
    </header>
    <details
      v-if="props.argumentsText || props.result || props.errorMessage"
      class="tool-card__details"
    >
      <summary>查看详情</summary>
      <div v-if="props.argumentsText" class="tool-card__section">
        <span>参数</span>
        <pre>{{ props.argumentsText }}</pre>
      </div>
      <div v-if="props.result" class="tool-card__section">
        <span>结果</span>
        <pre>{{ props.result }}</pre>
      </div>
      <p v-if="props.errorMessage" class="tool-card__error">
        {{ props.errorMessage }}
      </p>
    </details>
    <span class="visually-hidden">工具调用 ID：{{ props.toolCallId }}</span>
  </article>
</template>
