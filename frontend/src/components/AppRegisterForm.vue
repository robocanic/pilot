<script setup lang="ts">
import { computed, nextTick, ref, watch } from "vue";

import AppPasswordInput from "./AppPasswordInput.vue";
import {
  validateDisplayName,
  validateEmail,
  validatePassword,
} from "./auth-validation";

const props = defineProps<{
  loading: boolean;
  error: string | null;
}>();

const emit = defineEmits<{
  submit: [
    value: Readonly<{ email: string; display_name: string; password: string }>,
  ];
}>();

const email = ref("");
const displayName = ref("");
const password = ref("");
const nameTouched = ref(false);
const emailTouched = ref(false);
const passwordTouched = ref(false);
const errorSummary = ref<HTMLElement | null>(null);

const nameHintError = computed(() =>
  nameTouched.value ? validateDisplayName(displayName.value) : null,
);

const emailHintError = computed(() =>
  emailTouched.value ? validateEmail(email.value) : null,
);

const passwordHintError = computed(() =>
  passwordTouched.value ? validatePassword(password.value, false) : null,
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
  nameTouched.value = true;
  emailTouched.value = true;
  passwordTouched.value = true;
  if (
    validateDisplayName(displayName.value) !== null ||
    validateEmail(email.value) !== null ||
    validatePassword(password.value, false) !== null
  ) {
    return;
  }
  emit("submit", {
    email: email.value.trim(),
    display_name: displayName.value.trim(),
    password: password.value,
  });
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
      <span>显示名称</span>
      <input
        v-model="displayName"
        type="text"
        name="name"
        autocomplete="name"
        placeholder="例如：林掌柜"
        maxlength="200"
        :aria-invalid="nameHintError !== null ? 'true' : undefined"
        :aria-describedby="nameHintError ? 'register-name-error' : undefined"
        required
        :disabled="loading"
        @blur="nameTouched = true"
      />
      <small v-if="nameHintError" id="register-name-error" class="auth-form__field-error">
        {{ nameHintError }}
      </small>
    </label>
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
        :aria-describedby="emailHintError ? 'register-email-error' : undefined"
        required
        :disabled="loading"
        @blur="emailTouched = true"
      />
      <small v-if="emailHintError" id="register-email-error" class="auth-form__field-error">
        {{ emailHintError }}
      </small>
    </label>
    <div class="auth-form__field">
      <label for="register-password-input">密码</label>
      <AppPasswordInput
        id="register-password-input"
        v-model="password"
        autocomplete="new-password"
        placeholder="设置 8–32 位密码"
        :disabled="loading"
        :invalid="passwordHintError !== null"
        described-by="register-password-hint"
        @blur="passwordTouched = true"
      />
      <small
        id="register-password-hint"
        :class="{ 'auth-form__field-error': passwordHintError !== null }"
      >
        {{ passwordHintError ?? "使用 8–32 个字符，支持粘贴密码。" }}
      </small>
    </div>
    <button class="primary-button auth-form__submit" type="submit" :disabled="loading">
      {{ loading ? "正在创建账号…" : "创建账号" }}
    </button>
  </form>
</template>
