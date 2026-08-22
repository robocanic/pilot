<script setup lang="ts">
import {
  computed,
  markRaw,
  onBeforeUnmount,
  onMounted,
  shallowRef,
  type Component,
} from "vue";

import { renderSafeMarkdown } from "./markdown";
import { createStreamingMarkdownRendererProps } from "./streaming-markdown";

const props = withDefaults(
  defineProps<{
    content: string;
    streaming?: boolean;
  }>(),
  {
    streaming: false,
  },
);

const sanitizedHtml = computed(() => renderSafeMarkdown(props.content));
const streamingRenderer = shallowRef<Component | null>(null);
const streamingRendererProps = computed(() =>
  createStreamingMarkdownRendererProps(props.content),
);

let disposed = false;
onMounted(() => {
  if (!props.streaming) {
    return;
  }
  void import("x-markdown-vue").then((module) => {
    if (!disposed) {
      streamingRenderer.value = markRaw(module.MarkdownRenderer);
    }
  });
});

onBeforeUnmount(() => {
  disposed = true;
});
</script>

<template>
  <div
    v-if="props.streaming && streamingRenderer !== null"
    class="app-markdown app-markdown--streaming"
  >
    <component
      :is="streamingRenderer"
      v-bind="streamingRendererProps"
    ></component>
  </div>
  <div v-else class="app-markdown" v-html="sanitizedHtml"></div>
</template>
