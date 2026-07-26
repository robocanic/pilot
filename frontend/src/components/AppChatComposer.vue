<script setup lang="ts">
import { computed, ref, watch } from "vue";
import type { XSender as XSenderComponent } from "vue-element-plus-x";

import { submitComposerDraft } from "./composer";

type XSenderInstance = InstanceType<typeof XSenderComponent>;

const props = withDefaults(
  defineProps<{
    disabled: boolean;
    loading: boolean;
    maxLength: number;
    placeholder?: string;
    onSend: (content: string) => Promise<void>;
  }>(),
  {
    placeholder: "Message Cloud Harness",
  },
);

const sender = ref<XSenderInstance | null>(null);
const draft = ref("");
const validationError = ref<string | null>(null);

const remaining = computed(() => Math.max(props.maxLength - draft.value.length, 0));

function syncDraft(): void {
  draft.value = sender.value?.getModelValue().text ?? "";
  if (draft.value.trim().length > 0 && draft.value.length <= props.maxLength) {
    validationError.value = null;
  }
}

async function submit(): Promise<void> {
  syncDraft();
  const result = await submitComposerDraft(
    draft.value,
    props.maxLength,
    props.disabled || props.loading,
    props.onSend,
  );
  validationError.value = result.error;
  if (result.clearDraft) {
    sender.value?.clear();
    draft.value = "";
  }
}

watch(
  () => props.disabled,
  (disabled) => {
    if (!disabled) {
      validationError.value = null;
    }
  },
);
</script>

<template>
  <div class="chat-composer" data-testid="composer">
    <XSender
      ref="sender"
      :disabled="props.disabled"
      :loading="props.loading"
      :max-length="props.maxLength"
      :placeholder="props.placeholder"
      submit-type="enter"
      clearable
      :tip-config="false"
      @change="syncDraft"
      @submit="submit"
    />
    <div class="chat-composer__meta">
      <p v-if="validationError" class="chat-composer__error" role="alert">
        {{ validationError }}
      </p>
      <span v-else class="chat-composer__hint">Enter to send · Shift+Enter for a new line</span>
      <span class="chat-composer__count" aria-live="off">{{ remaining }}</span>
    </div>
  </div>
</template>
