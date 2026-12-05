<script setup lang="ts">
import { useRouter } from "vue-router";

import { AppBrandMark } from "@/components";
import { useSessionStore } from "@/stores";

const session = useSessionStore();
const router = useRouter();

async function retryBootstrap(): Promise<void> {
  try {
    await session.bootstrap();
  } catch {
    if (session.status === "anonymous") {
      await router.replace({ name: "login" });
    }
  }
}
</script>

<template>
  <main v-if="session.status === 'unknown'" class="auth-state-page">
    <section aria-labelledby="auth-state-heading">
      <div class="brand-lockup auth-card__brand">
        <AppBrandMark size="sm" :mood="session.error ? 'error' : 'thinking'" />
        <span class="brand-lockup__name">麦芽</span>
      </div>
      <h1 id="auth-state-heading">正在连接麦芽</h1>
      <p v-if="session.error" role="alert">{{ session.error }}</p>
      <p v-else>正在安全地检查当前会话…</p>
      <button
        v-if="session.error"
        type="button"
        class="primary-button"
        :disabled="session.loading"
        @click="retryBootstrap"
      >
        {{ session.loading ? "正在重试…" : "重试" }}
      </button>
    </section>
  </main>
  <RouterView v-else />
</template>
