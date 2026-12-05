<script setup lang="ts">
import AppBrandMark, {
  type BrandMarkMood,
  type BrandMarkSize,
} from "./AppBrandMark.vue";

const props = withDefaults(
  defineProps<{
    size?: BrandMarkSize;
    mood?: BrandMarkMood;
    interactive?: boolean;
    headingTag?: "h1" | "span";
  }>(),
  {
    size: "sm",
    mood: "static",
    interactive: false,
    headingTag: "span",
  },
);
</script>

<template>
  <div class="brand-lockup">
    <AppBrandMark
      :size="props.size"
      :mood="props.mood"
      :interactive="props.interactive"
    />
    <component :is="props.headingTag" class="brand-lockup__name">麦芽</component>
  </div>
</template>
