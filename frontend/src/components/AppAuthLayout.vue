<script setup lang="ts">
defineProps<{
  title: string;
  description: string;
}>();

defineSlots<{
  default: () => unknown;
  footer: () => unknown;
}>();
</script>

<template>
  <main class="auth-layout">
    <section class="auth-card" :aria-labelledby="`${title}-heading`">
      <p class="auth-card__product">Pilot</p>
      <h1 :id="`${title}-heading`">{{ title }}</h1>
      <p class="auth-card__description">{{ description }}</p>
      <slot />
      <footer class="auth-card__footer">
        <slot name="footer" />
      </footer>
    </section>
  </main>
</template>
