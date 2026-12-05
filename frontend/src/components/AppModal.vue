<script setup lang="ts">
import { nextTick, onBeforeUnmount, ref, watch } from "vue";

const props = withDefaults(
  defineProps<{
    open: boolean;
    titleId: string;
    describedById?: string;
    role?: "dialog" | "alertdialog";
    danger?: boolean;
    closeDisabled?: boolean;
    testId?: string;
  }>(),
  {
    describedById: undefined,
    role: "dialog",
    danger: false,
    closeDisabled: false,
    testId: undefined,
  },
);

const emit = defineEmits<{
  close: [];
}>();

defineSlots<{
  default: () => unknown;
}>();

const dialogRef = ref<HTMLElement | null>(null);
let previouslyFocused: HTMLElement | null = null;
let previousBodyOverflow: string | null = null;

const FOCUSABLE_SELECTOR = [
  "a[href]",
  "button:not([disabled])",
  "input:not([disabled])",
  "select:not([disabled])",
  "textarea:not([disabled])",
  '[tabindex]:not([tabindex="-1"])',
].join(",");

function getFocusableElements(): HTMLElement[] {
  if (dialogRef.value === null) {
    return [];
  }
  return Array.from(
    dialogRef.value.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR),
  );
}

function requestClose(): void {
  if (!props.closeDisabled) {
    emit("close");
  }
}

function handleKeydown(event: KeyboardEvent): void {
  if (!props.open) {
    return;
  }
  if (event.key === "Escape") {
    event.preventDefault();
    requestClose();
    return;
  }
  if (event.key !== "Tab") {
    return;
  }
  const focusable = getFocusableElements();
  if (focusable.length === 0) {
    event.preventDefault();
    dialogRef.value?.focus();
    return;
  }
  const first = focusable[0];
  const last = focusable[focusable.length - 1];
  if (first === undefined || last === undefined) {
    return;
  }
  const active =
    typeof document !== "undefined" ? document.activeElement : null;
  if (event.shiftKey) {
    if (active === first || !dialogRef.value?.contains(active)) {
      event.preventDefault();
      last.focus();
    }
  } else if (active === last || !dialogRef.value?.contains(active)) {
    event.preventDefault();
    first.focus();
  }
}

function lockBackground(): void {
  if (typeof document === "undefined") {
    return;
  }
  previouslyFocused =
    document.activeElement instanceof HTMLElement
      ? document.activeElement
      : null;
  previousBodyOverflow = document.body.style.overflow;
  document.body.style.overflow = "hidden";
  document.addEventListener("keydown", handleKeydown);
}

function unlockBackground(): void {
  if (typeof document === "undefined") {
    return;
  }
  document.removeEventListener("keydown", handleKeydown);
  if (previousBodyOverflow !== null) {
    document.body.style.overflow = previousBodyOverflow;
    previousBodyOverflow = null;
  }
  if (previouslyFocused !== null) {
    previouslyFocused.focus();
    previouslyFocused = null;
  }
}

watch(
  () => props.open,
  async (isOpen) => {
    if (isOpen) {
      lockBackground();
      await nextTick();
      const firstFocusable = getFocusableElements()[0];
      if (firstFocusable !== undefined) {
        firstFocusable.focus();
      } else {
        dialogRef.value?.focus();
      }
    } else {
      unlockBackground();
    }
  },
  { immediate: true },
);

onBeforeUnmount(() => {
  unlockBackground();
});
</script>

<template>
  <Transition name="mera-fade">
    <div
      v-if="props.open"
      class="mera-dialog-backdrop"
      role="presentation"
      @click.self="requestClose"
    >
      <section
        ref="dialogRef"
        class="mera-dialog"
        :class="{ 'mera-dialog--danger': props.danger }"
        :role="props.role"
        aria-modal="true"
        :aria-labelledby="props.titleId"
        :aria-describedby="props.describedById"
        :data-testid="props.testId"
        tabindex="-1"
      >
        <slot />
      </section>
    </div>
  </Transition>
</template>
