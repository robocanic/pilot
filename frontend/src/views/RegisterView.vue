<script setup lang="ts">
import { ref } from "vue";
import { useRoute, useRouter } from "vue-router";

import { ApiError } from "@/api";
import { AppAuthLayout, AppRegisterForm } from "@/components";
import { sanitizeRedirect } from "@/composables";
import { useSessionStore } from "@/stores";
import type { RegisterRequest } from "@/types";

const session = useSessionStore();
const route = useRoute();
const router = useRouter();
const error = ref<string | null>(null);

async function register(input: RegisterRequest): Promise<void> {
  if (session.loading) {
    return;
  }
  error.value = null;
  try {
    await session.register(input);
    await router.replace(sanitizeRedirect(route.query.redirect));
  } catch (cause: unknown) {
    error.value = describeRegistrationError(cause);
  }
}

function describeRegistrationError(cause: unknown): string {
  if (!(cause instanceof ApiError)) {
    return "无法连接到 Pilot，请检查网络后重试。";
  }
  switch (cause.code) {
    case "email_unavailable":
      return "这个邮箱暂时无法用于注册。";
    case "auth_service_unavailable":
    case "network_error":
      return "注册服务暂时不可用，请稍后重试。";
    case "request_validation_failed":
      return "请检查显示名称、邮箱和密码要求。";
    default:
      return "账号未能创建，请重试。";
  }
}
</script>

<template>
  <AppAuthLayout title="创建账号" description="创建一个仅用于此 Pilot 实例的本地账号。">
    <AppRegisterForm :loading="session.loading" :error="error" @submit="register" />
    <template #footer>
      已有账号？<RouterLink :to="{ name: 'login', query: route.query }">
        返回登录
      </RouterLink>
    </template>
  </AppAuthLayout>
</template>
