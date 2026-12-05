<script setup lang="ts">
import { X } from "@lucide/vue";

import AppModal from "./AppModal.vue";

const props = defineProps<{
  open: boolean;
}>();

const emit = defineEmits<{
  close: [];
}>();
</script>

<template>
  <AppModal
    :open="props.open"
    title-id="mera-shortcuts-title"
    test-id="shortcuts-dialog"
    @close="emit('close')"
  >
    <header class="mera-dialog__header">
      <h2 id="mera-shortcuts-title">快捷键与操作指南</h2>
      <button
        type="button"
        class="icon-button"
        aria-label="关闭快捷键说明"
        @click="emit('close')"
      >
        <X :size="16" :stroke-width="1.75" aria-hidden="true" />
      </button>
    </header>
    <dl class="mera-shortcuts-list">
      <div class="mera-shortcuts-list__row">
        <dt>新建经营对话</dt>
        <dd><kbd>⌘</kbd><kbd>K</kbd></dd>
      </div>
      <div class="mera-shortcuts-list__row">
        <dt>收起 / 展开侧栏</dt>
        <dd><kbd>⌘</kbd><kbd>\</kbd></dd>
      </div>
      <div class="mera-shortcuts-list__row">
        <dt>聚焦对话输入框</dt>
        <dd><kbd>⌘</kbd><kbd>/</kbd></dd>
      </div>
      <div class="mera-shortcuts-list__row">
        <dt>发送消息 / 换行</dt>
        <dd><kbd>Enter</kbd> / <kbd>Shift</kbd><kbd>Enter</kbd></dd>
      </div>
      <div class="mera-shortcuts-list__row">
        <dt>关闭浮层或取消重命名</dt>
        <dd><kbd>Esc</kbd></dd>
      </div>
    </dl>
  </AppModal>
</template>
