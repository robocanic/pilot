<script setup lang="ts">
import { computed } from "vue";

import type { MessageListToolEntry } from "./message-list-model";
import AppToolCallCard from "./AppToolCallCard.vue";

const props = defineProps<{
  tools: readonly MessageListToolEntry[];
}>();

const hasActiveTool = computed(() =>
  props.tools.some(
    (tool) => tool.status === "pending" || tool.status === "started",
  ),
);
const hasFailedTool = computed(() =>
  props.tools.some((tool) => tool.status === "failed"),
);
const summaryLabel = computed(() => {
  const count = props.tools.length;
  if (hasActiveTool.value) {
    return `正在执行 ${count} 个步骤`;
  }
  if (hasFailedTool.value) {
    return `已执行 ${count} 个步骤，有失败`;
  }
  return `已执行 ${count} 个步骤`;
});
</script>

<template>
  <details class="tool-step-group" open>
    <summary class="tool-step-group__summary">
      <span class="tool-step-group__indicator" aria-hidden="true">
        {{ hasActiveTool ? "·" : "✓" }}
      </span>
      <span>{{ summaryLabel }}</span>
      <span class="tool-step-group__chevron" aria-hidden="true">›</span>
    </summary>
    <div class="tool-step-group__items">
      <AppToolCallCard
        v-for="tool in props.tools"
        :key="tool.key"
        :tool-call-id="tool.toolCallId"
        :name="tool.name"
        :arguments-text="tool.argumentsText"
        :result="tool.result"
        :status="tool.status"
        :error-message="tool.errorMessage"
      />
    </div>
  </details>
</template>
