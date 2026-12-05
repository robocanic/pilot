<script setup lang="ts">
import { ref } from "vue";
import { useRoute, useRouter } from "vue-router";

import { ApiError } from "@/api";
import { AppAuthLayout, AppLoginForm } from "@/components";
import { sanitizeRedirect } from "@/composables";
import { useSessionStore } from "@/stores";
import type { LoginRequest } from "@/types";

const session = useSessionStore();
const route = useRoute();
const router = useRouter();
const error = ref<string | null>(null);

async function login(input: LoginRequest): Promise<void> {
  if (session.loading) {
    return;
  }
  error.value = null;
  try {
    await session.login(input);
    await router.replace(sanitizeRedirect(route.query.redirect));
  } catch (cause: unknown) {
    error.value = describeLoginError(cause);
  }
}

function describeLoginError(cause: unknown): string {
  if (!(cause instanceof ApiError)) {
    return "无法连接到麦芽，请检查网络后重试。";
  }
  switch (cause.code) {
    case "invalid_credentials":
      return "邮箱或密码不正确。";
    case "auth_service_unavailable":
    case "network_error":
      return "登录服务暂时不可用，请稍后重试。";
    case "request_validation_failed":
      return "请检查邮箱和密码后重试。";
    default:
      return "登录未能完成，请重试。";
  }
}
</script>

<template>
  <AppAuthLayout title="欢迎回来" description="登录你的麦芽账号，继续处理日常经营与对话复盘。">
    <AppLoginForm :loading="session.loading" :error="error" @submit="login" />
    <template #footer>
      还没有账号？<RouterLink :to="{ name: 'register', query: route.query }">
        创建账号
      </RouterLink>
    </template>
  </AppAuthLayout>
</template>
