<script setup lang="ts">
import { Globe, Mic, Sparkles, TrendingDown } from "@lucide/vue";

import AppBrandMark from "./AppBrandMark.vue";

const props = withDefaults(
  defineProps<{
    displayName?: string | null;
  }>(),
  {
    displayName: null,
  },
);

const emit = defineEmits<{
  quickPrompt: [prompt: string];
}>();

interface StarterPrompt {
  readonly id: string;
  readonly title: string;
  readonly prompt: string;
  readonly icon: "trend" | "copy" | "live" | "research";
}

const starterPrompts: readonly StarterPrompt[] = [
  {
    id: "conversion",
    title: "复盘转化率下滑",
    prompt:
      "帮我拆解主力商品昨日转化率下滑的可能原因，并给出今天可立刻执行的 3 条优化动作。",
    icon: "trend",
  },
  {
    id: "sku-copy",
    title: "优化商品卖点",
    prompt:
      "帮我提炼一款秋冬针织衫的核心差异化卖点，输出主图角标文案和详情页首屏三段话。",
    icon: "copy",
  },
  {
    id: "live-script",
    title: "写直播间三段话术",
    prompt:
      "帮我写一段 45 秒内能念完的直播间促单三段式话术：开场抛痛点、中段讲实测、尾段催下单。",
    icon: "live",
  },
  {
    id: "competitor",
    title: "拆解竞品与评价",
    prompt:
      "帮我梳理同类头部竞品常见的价格带策略与中差评痛点，列出我们能打差异化的切入点。",
    icon: "research",
  },
];
</script>

<template>
  <div class="message-list__empty">
    <div class="message-list__hero">
      <AppBrandMark size="lg" mood="idle" interactive show-shadow />
      <div class="message-list__greeting">
        <p class="message-list__hi">
          {{ props.displayName ? `Hi, ${props.displayName}` : "Hi, 欢迎回来" }}
        </p>
        <h2>今天想一起处理什么？</h2>
      </div>
    </div>
    <div class="message-list__starters" role="group" aria-label="电商高频快捷提问">
      <button
        v-for="starter in starterPrompts"
        :key="starter.id"
        type="button"
        class="starter-chip"
        @click="emit('quickPrompt', starter.prompt)"
      >
        <TrendingDown
          v-if="starter.icon === 'trend'"
          class="starter-chip__icon"
          :size="15"
          :stroke-width="1.75"
          aria-hidden="true"
        />
        <Sparkles
          v-else-if="starter.icon === 'copy'"
          class="starter-chip__icon"
          :size="15"
          :stroke-width="1.75"
          aria-hidden="true"
        />
        <Mic
          v-else-if="starter.icon === 'live'"
          class="starter-chip__icon"
          :size="15"
          :stroke-width="1.75"
          aria-hidden="true"
        />
        <Globe
          v-else
          class="starter-chip__icon"
          :size="15"
          :stroke-width="1.75"
          aria-hidden="true"
        />
        <span>{{ starter.title }}</span>
      </button>
    </div>
  </div>
</template>
