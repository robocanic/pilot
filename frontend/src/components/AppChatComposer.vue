<script setup lang="ts">
import {
  computed,
  nextTick,
  onMounted,
  ref,
  watch,
} from "vue";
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
    placeholder: "给 Pilot 发送消息",
  },
);

const sender = ref<XSenderInstance | null>(null);
const composer = ref<HTMLDivElement | null>(null);
const draft = ref("");
const validationError = ref<string | null>(null);

const remaining = computed(() => Math.max(props.maxLength - draft.value.length, 0));
const sendDisabled = computed(
  () => props.disabled || props.loading || draft.value.trim().length === 0,
);
const senderStyle: Partial<CSSStyleDeclaration> = {
  minHeight: "3.5rem",
};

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

async function applySenderAccessibility(): Promise<void> {
  await nextTick();
  const editor = composer.value?.querySelector<HTMLElement>(
    '[contenteditable="true"]',
  );
  editor?.setAttribute("role", "textbox");
  editor?.setAttribute("aria-label", props.placeholder);
  editor?.setAttribute("aria-multiline", "true");
}

onMounted(() => {
  void applySenderAccessibility();
});

watch(
  () => [props.disabled, props.loading, props.placeholder] as const,
  ([disabled]) => {
    if (!disabled) {
      validationError.value = null;
    }
    void applySenderAccessibility();
  },
);
</script>

<template>
  <div ref="composer" class="chat-composer" data-testid="composer">
    <XSender
      ref="sender"
      :disabled="props.disabled"
      :loading="props.loading"
      :max-length="props.maxLength"
      :placeholder="props.placeholder"
      variant="updown"
      submit-type="enter"
      :custom-style="senderStyle"
      :clearable="false"
      :tip-config="false"
      @change="syncDraft"
      @submit="submit"
    >
      <template #action-list>
        <button
          type="button"
          class="chat-composer__send"
          :disabled="sendDisabled"
          aria-label="发送消息"
          data-testid="composer-send"
          @click="submit"
        >
          <span>{{ props.loading ? "发送中" : "发送" }}</span>
          <svg aria-hidden="true" viewBox="0 0 20 20">
            <path d="M10 15V5m0 0L6.5 8.5M10 5l3.5 3.5" />
          </svg>
        </button>
      </template>
      <template #footer>
        <div class="chat-composer__meta">
          <p v-if="validationError" class="chat-composer__error" role="alert">
            {{ validationError }}
          </p>
          <span v-else class="chat-composer__hint">Enter 发送 · Shift + Enter 换行</span>
          <span class="chat-composer__count" aria-live="off">还可输入 {{ remaining }} 字</span>
        </div>
      </template>
    </XSender>
  </div>
</template>
