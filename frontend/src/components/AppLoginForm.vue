<script setup lang="ts">
import { computed, nextTick, ref, watch } from "vue";
import { Eye, EyeOff } from "@lucide/vue";

const props = defineProps<{
  loading: boolean;
  error: string | null;
}>();

const emit = defineEmits<{
  submit: [value: Readonly<{ email: string; password: string }>];
}>();

const email = ref("");
const password = ref("");
const showPassword = ref(false);
const emailTouched = ref(false);
const passwordTouched = ref(false);
const errorSummary = ref<HTMLElement | null>(null);

const emailHintError = computed(() => {
  if (!emailTouched.value) {
    return null;
  }
  const trimmed = email.value.trim();
  if (trimmed.length === 0) {
    return "请输入邮箱地址。";
  }
  if (!trimmed.includes("@")) {
    return "邮箱格式似乎有误，请检查是否包含 @。";
  }
  return null;
});

const passwordHintError = computed(() => {
  if (!passwordTouched.value) {
    return null;
  }
  if (password.value.length === 0) {
    return "请输入密码。";
  }
  if (password.value.length < 8) {
    return "密码长度至少需要 8 位。";
  }
  return null;
});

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
    <label class="auth-form__field">
      <span>密码</span>
      <div class="auth-form__password-wrap">
        <input
          v-model="password"
          :type="showPassword ? 'text' : 'password'"
          name="password"
          autocomplete="current-password"
          placeholder="请输入 8–32 位密码"
          minlength="8"
          maxlength="32"
          :aria-invalid="passwordHintError !== null ? 'true' : undefined"
          :aria-describedby="passwordHintError ? 'login-password-error' : undefined"
          required
          :disabled="loading"
          @blur="passwordTouched = true"
        />
        <button
          type="button"
          class="icon-button auth-form__password-toggle"
          :aria-label="showPassword ? '隐藏密码' : '显示密码'"
          :disabled="loading"
          @click="showPassword = !showPassword"
        >
          <EyeOff v-if="showPassword" :size="16" :stroke-width="1.75" aria-hidden="true" />
          <Eye v-else :size="16" :stroke-width="1.75" aria-hidden="true" />
        </button>
      </div>
      <small
        v-if="passwordHintError"
        id="login-password-error"
        class="auth-form__field-error"
      >
        {{ passwordHintError }}
      </small>
    </label>
    <button class="primary-button auth-form__submit" type="submit" :disabled="loading">
      {{ loading ? "正在登录…" : "登录" }}
    </button>
  </form>
</template>
