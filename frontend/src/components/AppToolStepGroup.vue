<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { AlertCircle, Check, ChevronRight, Loader2 } from "@lucide/vue";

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
const userToggled = ref(false);
const expanded = ref(hasActiveTool.value || hasFailedTool.value);

watch(
  () => [hasActiveTool.value, hasFailedTool.value] as const,
  ([active, failed]) => {
    if (!userToggled.value) {
      expanded.value = active || failed;
    }
  },
);

function toggleExpanded(): void {
  userToggled.value = true;
  expanded.value = !expanded.value;
}

const stateClass = computed(() => {
  if (hasActiveTool.value) {
    return "tool-step-group--active";
  }
  if (hasFailedTool.value) {
    return "tool-step-group--failed";
  }
  return "tool-step-group--completed";
});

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
  <div
    class="tool-step-group"
    :class="[stateClass, { 'tool-step-group--open': expanded }]"
  >
    <button
      type="button"
      class="tool-step-group__summary"
      :aria-expanded="expanded"
      @click="toggleExpanded"
    >
      <span class="tool-step-group__indicator" aria-hidden="true">
        <Loader2
          v-if="hasActiveTool"
          class="tool-step-group__spinner"
          :size="12"
          :stroke-width="2.1"
        />
        <AlertCircle
          v-else-if="hasFailedTool"
          :size="12"
          :stroke-width="2.1"
        />
        <Check v-else :size="12" :stroke-width="2.2" />
      </span>
      <span class="tool-step-group__label">{{ summaryLabel }}</span>
      <ChevronRight
        class="tool-step-group__chevron"
        :size="14"
        :stroke-width="1.8"
        aria-hidden="true"
      />
    </button>
    <div class="tool-step-group__drawer" :aria-hidden="!expanded">
      <div class="tool-step-group__drawer-inner">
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
      </div>
    </div>
  </div>
</template>
