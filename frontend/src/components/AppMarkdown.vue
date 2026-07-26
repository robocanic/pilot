<script setup lang="ts">
import { computed } from "vue";

import { renderSafeMarkdown } from "./markdown";

const props = defineProps<{
  content: string;
}>();

const sanitizedHtml = computed(() => renderSafeMarkdown(props.content));
</script>

<template>
  <div class="app-markdown" v-html="sanitizedHtml"></div>
</template>
