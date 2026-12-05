<script setup lang="ts">
import { computed, ref } from "vue";
import { ChevronRight, Globe, Wrench } from "@lucide/vue";

import { resolveCodeError } from "@/errors";
import type { ToolDisplayStatus } from "@/stores";

const props = withDefaults(
  defineProps<{
    toolCallId: string;
    name: string;
    argumentsText?: string;
    result?: string | null;
    status: ToolDisplayStatus;
    errorCode?: string | null;
  }>(),
  {
    argumentsText: "",
    result: null,
    errorCode: null,
  },
);

const detailsOpen = ref(false);

const statusLabels: Readonly<Record<ToolDisplayStatus, string>> = {
  pending: "等待执行",
  started: "执行中",
  completed: "已完成",
  failed: "失败",
};

const friendlyToolNames: Readonly<Record<string, string>> = {
  web_fetch: "网页信息抓取",
};

const displayName = computed(() => {
  if (!props.name) {
    return "工具调用";
  }
  return friendlyToolNames[props.name] ?? props.name;
});

const resolvedErrorMessage = computed(() => {
  if (props.status !== "failed" && props.errorCode === null) {
    return null;
  }
  return resolveCodeError(
    props.errorCode ?? "tool_execution_failed",
    "tool_execution",
  ).message;
});

const isWebTool = computed(() => props.name === "web_fetch");
const hasDetails = computed(() =>
  Boolean(props.argumentsText || props.result || resolvedErrorMessage.value),
);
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
      <span class="tool-card__icon" aria-hidden="true">
        <Globe v-if="isWebTool" :size="13" :stroke-width="1.8" />
        <Wrench v-else :size="13" :stroke-width="1.8" />
      </span>
      <span class="tool-card__status" role="status">
        {{ statusLabels[props.status] }}
      </span>
      <strong class="tool-card__name">{{ displayName }}</strong>
      <span
        v-if="props.name && displayName !== props.name"
        class="tool-card__raw-name"
      >
        {{ props.name }}
      </span>
    </header>
    <div
      v-if="hasDetails"
      class="tool-card__details"
      :class="{ 'tool-card__details--open': detailsOpen }"
    >
      <button
        type="button"
        class="tool-card__details-toggle"
        :aria-expanded="detailsOpen"
        @click="detailsOpen = !detailsOpen"
      >
        <ChevronRight
          class="tool-card__details-chevron"
          :size="13"
          :stroke-width="1.8"
          aria-hidden="true"
        />
        <span>{{ detailsOpen ? "收起详情" : "查看详情" }}</span>
      </button>
      <div class="tool-card__drawer" :aria-hidden="!detailsOpen">
        <div class="tool-card__drawer-inner">
          <div v-if="props.argumentsText" class="tool-card__section">
            <span>参数</span>
            <pre>{{ props.argumentsText }}</pre>
          </div>
          <div v-if="props.result" class="tool-card__section">
            <span>结果</span>
            <pre>{{ props.result }}</pre>
          </div>
          <p v-if="resolvedErrorMessage" class="tool-card__error" role="alert">
            {{ resolvedErrorMessage }}
          </p>
        </div>
      </div>
    </div>
    <span class="visually-hidden">工具调用 ID：{{ props.toolCallId }}</span>
  </article>
</template>
