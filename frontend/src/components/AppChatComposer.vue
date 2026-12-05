<script setup lang="ts">
import {
  computed,
  nextTick,
  onMounted,
  ref,
  watch,
} from "vue";
import { ArrowUp, Loader2 } from "@lucide/vue";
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
    placeholder: "给麦芽发送消息",
  },
);

const sender = ref<XSenderInstance | null>(null);
const composer = ref<HTMLDivElement | null>(null);
const draft = ref("");
const validationError = ref<string | null>(null);

const remaining = computed(() => Math.max(props.maxLength - draft.value.length, 0));
const showRemainingCount = computed(
  () => draft.value.length >= Math.floor(props.maxLength * 0.8),
);
const sendDisabled = computed(
  () => props.disabled || props.loading || draft.value.trim().length === 0,
);
const senderStyle: Partial<CSSStyleDeclaration> = {
  minHeight: "2.25rem",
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

function focus(): void {
  const editor = composer.value?.querySelector<HTMLElement>(
    '[contenteditable="true"]',
  );
  editor?.focus();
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

defineExpose({ focus });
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
        <div class="chat-composer__bar">
          <p v-if="validationError" class="chat-composer__error" role="alert">
            {{ validationError }}
          </p>
          <span v-else class="chat-composer__hint">
            Enter 发送 · Shift + Enter 换行
          </span>
          <div class="chat-composer__bar-right">
            <span
              v-if="showRemainingCount"
              class="chat-composer__count"
              aria-live="off"
            >
              还可输入 {{ remaining }} 字
            </span>
            <button
              type="button"
              class="chat-composer__send"
              :disabled="sendDisabled"
              aria-label="发送消息"
              data-testid="composer-send"
              @click="submit"
            >
              <span>{{ props.loading ? "发送中" : "发送" }}</span>
              <Loader2
                v-if="props.loading"
                class="chat-composer__send-spinner"
                :size="14"
                :stroke-width="2"
                aria-hidden="true"
              />
              <ArrowUp
                v-else
                class="chat-composer__send-arrow"
                :size="14"
                :stroke-width="2"
                aria-hidden="true"
              />
            </button>
          </div>
        </div>
      </template>
    </XSender>
  </div>
</template>
