<script setup lang="ts">
import { ref } from "vue";
import { useRoute, useRouter } from "vue-router";

import { AppAuthLayout, AppRegisterForm } from "@/components";
import { sanitizeRedirect } from "@/composables";
import { resolveUserError } from "@/errors";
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
    error.value = resolveUserError(cause, "register").message;
  }
}
</script>

<template>
  <AppAuthLayout title="创建账号" description="创建你的麦芽账号，开启极简电商 AI 经营助手。">
    <AppRegisterForm :loading="session.loading" :error="error" @submit="register" />
    <template #footer>
      已有账号？<RouterLink :to="{ name: 'login', query: route.query }">
        返回登录
      </RouterLink>
    </template>
  </AppAuthLayout>
</template>
