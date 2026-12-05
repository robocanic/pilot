<script setup lang="ts">
import { useRoute, useRouter } from "vue-router";

import { AppBrandLockup } from "@/components";
import { sanitizeRedirect } from "@/composables";
import { useSessionStore } from "@/stores";

const session = useSessionStore();
const route = useRoute();
const router = useRouter();

async function retryBootstrap(): Promise<void> {
  try {
    await session.bootstrap();
    if (route.meta.anonymousOnly === true) {
      await router.replace(sanitizeRedirect(route.query.redirect));
    }
  } catch {
    if (session.status === "anonymous" && route.meta.requiresAuth === true) {
      const redirect = sanitizeRedirect(route.fullPath);
      await router.replace({
        name: "login",
        query: redirect === "/" ? {} : { redirect },
      });
    }
  }
}
</script>

<template>
  <main v-if="session.status === 'unknown'" class="auth-state-page">
    <section aria-labelledby="auth-state-heading">
      <AppBrandLockup
        class="auth-card__brand"
        size="sm"
        :mood="session.error ? 'error' : 'thinking'"
      />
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
