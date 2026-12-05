<script setup lang="ts">
import { computed, nextTick, ref, watch } from "vue";

import AppPasswordInput from "./AppPasswordInput.vue";
import { validateEmail, validatePassword } from "./auth-validation";

const props = defineProps<{
  loading: boolean;
  error: string | null;
}>();

const emit = defineEmits<{
  submit: [value: Readonly<{ email: string; password: string }>];
}>();

const email = ref("");
const password = ref("");
const emailTouched = ref(false);
const passwordTouched = ref(false);
const errorSummary = ref<HTMLElement | null>(null);

const emailHintError = computed(() =>
  emailTouched.value ? validateEmail(email.value) : null,
);

const passwordHintError = computed(() =>
  passwordTouched.value ? validatePassword(password.value, true) : null,
);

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
  emailTouched.value = true;
  passwordTouched.value = true;
  if (
    validateEmail(email.value) !== null ||
    validatePassword(password.value, true) !== null
  ) {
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
        placeholder="name@shop.cn"
        maxlength="320"
        :aria-invalid="emailHintError !== null ? 'true' : undefined"
        :aria-describedby="emailHintError ? 'login-email-error' : undefined"
        required
        :disabled="loading"
        @blur="emailTouched = true"
      />
      <small v-if="emailHintError" id="login-email-error" class="auth-form__field-error">
        {{ emailHintError }}
      </small>
    </label>
    <div class="auth-form__field">
      <label for="login-password-input">密码</label>
      <AppPasswordInput
        id="login-password-input"
        v-model="password"
        autocomplete="current-password"
        placeholder="请输入 8–32 位密码"
        :disabled="loading"
        :invalid="passwordHintError !== null"
        :described-by="passwordHintError ? 'login-password-error' : undefined"
        @blur="passwordTouched = true"
      />
      <small
        v-if="passwordHintError"
        id="login-password-error"
        class="auth-form__field-error"
      >
        {{ passwordHintError }}
      </small>
    </div>
    <button class="primary-button auth-form__submit" type="submit" :disabled="loading">
      {{ loading ? "正在登录…" : "登录" }}
    </button>
  </form>
</template>
