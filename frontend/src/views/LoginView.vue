<script setup lang="ts">
import { ref } from "vue";
import { useRoute, useRouter } from "vue-router";

import { AppAuthLayout, AppLoginForm } from "@/components";
import { sanitizeRedirect } from "@/composables";
import { resolveUserError } from "@/errors";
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
    error.value = resolveUserError(cause, "login").message;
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
