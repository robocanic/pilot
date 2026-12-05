<script setup lang="ts">
import { useRouter } from "vue-router";

import { AppBrandLockup } from "@/components";

const router = useRouter();

async function goHome(): Promise<void> {
  await router.push({ name: "home" });
}
</script>

<template>
  <main class="auth-state-page" data-testid="not-found-page">
    <section aria-labelledby="not-found-heading">
      <AppBrandLockup class="auth-card__brand" size="sm" mood="idle" />
      <h1 id="not-found-heading">页面不存在</h1>
      <p>你访问的链接无效，或相关内容已被移除。</p>
      <button type="button" class="primary-button" @click="goHome">
        返回首页
      </button>
    </section>
  </main>
</template>
