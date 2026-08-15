<script setup lang="ts">
import { nextTick, ref, watch } from "vue";

const props = defineProps<{
  loading: boolean;
  error: string | null;
}>();

const emit = defineEmits<{
  submit: [value: Readonly<{ email: string; password: string }>];
}>();

const email = ref("");
const password = ref("");
const errorSummary = ref<HTMLElement | null>(null);

watch(
  () => props.error,
  async (error) => {
    if (error !== null) {
      await nextTick();
      errorSummary.value?.focus();
    }
  },
);

function submit(): void {
  if (props.loading) {
    return;
  }
  emit("submit", { email: email.value.trim(), password: password.value });
}
</script>

<template>
  <form class="auth-form" novalidate @submit.prevent="submit">
    <div
      v-if="error"
      ref="errorSummary"
      class="auth-form__error"
      role="alert"
      tabindex="-1"
    >
      {{ error }}
    </div>
    <label class="auth-form__field">
      <span>邮箱</span>
      <input
        v-model="email"
        type="email"
        name="email"
        autocomplete="email"
        inputmode="email"
        maxlength="320"
        required
        :disabled="loading"
      />
    </label>
    <label class="auth-form__field">
      <span>密码</span>
      <input
        v-model="password"
        type="password"
        name="password"
        autocomplete="current-password"
        minlength="8"
        maxlength="32"
        required
        :disabled="loading"
      />
    </label>
    <button class="primary-button auth-form__submit" type="submit" :disabled="loading">
      {{ loading ? "正在登录…" : "登录" }}
    </button>
  </form>
</template>
