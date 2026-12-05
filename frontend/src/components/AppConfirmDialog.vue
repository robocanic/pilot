<script setup lang="ts">
import { useId } from "vue";
import { AlertTriangle } from "@lucide/vue";

import AppModal from "./AppModal.vue";

const props = withDefaults(
  defineProps<{
    open: boolean;
    title: string;
    confirmLabel: string;
    cancelLabel?: string;
    loadingLabel?: string;
    loading?: boolean;
    danger?: boolean;
    testId?: string;
    confirmTestId?: string;
  }>(),
  {
    cancelLabel: "取消",
    loadingLabel: undefined,
    loading: false,
    danger: false,
    testId: undefined,
    confirmTestId: undefined,
  },
);

const emit = defineEmits<{
  cancel: [];
  confirm: [];
}>();

defineSlots<{
  default: () => unknown;
}>();

const uid = useId();
const titleId = `${uid}-title`;
const descId = `${uid}-desc`;
</script>

<template>
  <AppModal
    :open="props.open"
    :title-id="titleId"
    :described-by-id="descId"
    role="alertdialog"
    :danger="props.danger"
    :close-disabled="props.loading"
    :test-id="props.testId"
    @close="emit('cancel')"
  >
    <div class="mera-dialog__icon-head">
      <span v-if="props.danger" class="mera-dialog__warn-badge" aria-hidden="true">
        <AlertTriangle :size="18" :stroke-width="1.9" />
      </span>
      <h2 :id="titleId">{{ props.title }}</h2>
    </div>
    <p :id="descId" class="mera-dialog__body">
      <slot />
    </p>
    <div class="mera-dialog__actions">
      <button
        type="button"
        class="secondary-button"
        :disabled="props.loading"
        @click="emit('cancel')"
      >
        {{ props.cancelLabel }}
      </button>
      <button
        type="button"
        :class="props.danger ? 'danger-button' : 'primary-button'"
        :disabled="props.loading"
        :data-testid="props.confirmTestId"
        @click="emit('confirm')"
      >
        {{ props.loading ? (props.loadingLabel ?? props.confirmLabel) : props.confirmLabel }}
      </button>
    </div>
  </AppModal>
</template>
