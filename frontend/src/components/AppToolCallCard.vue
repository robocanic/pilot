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
  pending: "Requested",
  started: "Running",
  completed: "Completed",
  failed: "Failed",
};
</script>

<template>
  <article
    class="tool-card"
    :class="`tool-card--${props.status}`"
    :aria-label="`${props.name || 'Tool'}: ${statusLabels[props.status]}`"
    :data-tool-call-id="props.toolCallId"
    data-testid="tool-card"
  >
    <header class="tool-card__header">
      <span class="tool-card__icon" aria-hidden="true">⌘</span>
      <strong class="tool-card__name">{{ props.name || "Tool call" }}</strong>
      <span class="tool-card__status" role="status">
        {{ statusLabels[props.status] }}
      </span>
    </header>
    <details
      v-if="props.argumentsText || props.result || props.errorMessage"
      class="tool-card__details"
    >
      <summary>Details</summary>
      <div v-if="props.argumentsText" class="tool-card__section">
        <span>Arguments</span>
        <pre>{{ props.argumentsText }}</pre>
      </div>
      <div v-if="props.result" class="tool-card__section">
        <span>Result</span>
        <pre>{{ props.result }}</pre>
      </div>
      <p v-if="props.errorMessage" class="tool-card__error">
        {{ props.errorMessage }}
      </p>
    </details>
    <span class="visually-hidden">Tool call ID: {{ props.toolCallId }}</span>
  </article>
</template>
