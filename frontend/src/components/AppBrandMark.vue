<script setup lang="ts">
import { useId } from "vue";

export type BrandMarkSize = "xs" | "sm" | "md" | "lg";
export type BrandMarkMood = "static" | "idle" | "thinking" | "happy" | "error";

withDefaults(
  defineProps<{
    size?: BrandMarkSize;
    mood?: BrandMarkMood;
    interactive?: boolean;
    showShadow?: boolean;
  }>(),
  {
    size: "md",
    mood: "static",
    interactive: false,
    showShadow: false,
  },
);

const uid = useId();
const bodyGradId = `${uid}-body`;
const cleftGradId = `${uid}-cleft`;
const leafLeftGradId = `${uid}-ll`;
const leafRightGradId = `${uid}-lr`;
const stemGradId = `${uid}-stem`;
</script>

<template>
  <span
    class="brand-emblem"
    :class="[
      `brand-emblem--${size}`,
      { 'brand-emblem--interactive': interactive },
    ]"
    :data-mood="mood"
    aria-hidden="true"
  >
    <svg
      class="brand-emblem__svg"
      xmlns="http://www.w3.org/2000/svg"
      viewBox="0 0 64 64"
      fill="none"
      focusable="false"
    >
      <defs>
        <radialGradient :id="bodyGradId" cx="38%" cy="32%" r="68%" fx="34%" fy="26%">
          <stop offset="0%" stop-color="#FFF0C4" />
          <stop offset="48%" stop-color="#F5BF62" />
          <stop offset="100%" stop-color="#D4842A" />
        </radialGradient>
        <linearGradient :id="cleftGradId" x1="32" y1="24" x2="32" y2="39" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stop-color="#C87D28" stop-opacity="0.48" />
          <stop offset="100%" stop-color="#C87D28" stop-opacity="0" />
        </linearGradient>
        <linearGradient :id="leafLeftGradId" x1="18" y1="10" x2="32" y2="23" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stop-color="#76E37A" />
          <stop offset="100%" stop-color="#29A64A" />
        </linearGradient>
        <linearGradient :id="leafRightGradId" x1="48" y1="6" x2="31" y2="23" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stop-color="#7EE882" />
          <stop offset="100%" stop-color="#229942" />
        </linearGradient>
        <linearGradient :id="stemGradId" x1="32" y1="17" x2="32" y2="28" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stop-color="#43C45E" />
          <stop offset="100%" stop-color="#1E8A3A" />
        </linearGradient>
      </defs>

      <g class="mera-whole">
        <path
          d="M32 26.2C30.2 22.8 27.6 21.8 24.4 23.2C16.2 26.8 11.2 37.8 11.2 46.6C11.2 55.6 19.2 61.5 32 61.5C44.8 61.5 52.8 55.6 52.8 46.6C52.8 37.8 47.8 26.8 39.6 23.2C36.4 21.8 33.8 22.8 32 26.2Z"
          :fill="`url(#${bodyGradId})`"
        />
        <path
          d="M29.2 24.4C30.8 25.4 31.6 27.2 32 30.5C32.4 27.2 33.2 25.4 34.8 24.4C33.4 27.2 32.9 32.8 32 37.5C31.1 32.8 30.6 27.2 29.2 24.4Z"
          :fill="`url(#${cleftGradId})`"
        />

        <g class="mera-leaf-left">
          <path
            d="M31.4 22.2C24.2 22.4 18.6 18.4 17.6 11.6C17.4 10.4 18.4 9.5 19.6 9.8C26.4 11.2 30.8 15.6 31.4 22.2Z"
            :fill="`url(#${leafLeftGradId})`"
          />
          <path
            d="M21.2 12.6C24.8 14.8 28.2 17.8 31.2 21.8"
            stroke="#1E8238"
            stroke-opacity="0.55"
            stroke-width="1.35"
            stroke-linecap="round"
          />
        </g>

        <g class="mera-leaf-right">
          <path
            d="M32.4 21.8C32.2 13.6 37.8 6.8 47.8 5.2C49.2 5 50.2 6.2 49.8 7.5C47.4 16.2 41.2 21.4 32.4 21.8Z"
            :fill="`url(#${leafRightGradId})`"
          />
          <path
            d="M46.4 8.2C41.8 11.2 36.8 15.6 32.8 21.4"
            stroke="#1C7C34"
            stroke-opacity="0.55"
            stroke-width="1.5"
            stroke-linecap="round"
          />
        </g>

        <path
          d="M32 26.5C31.8 23.6 32 21.2 33.1 19"
          :stroke="`url(#${stemGradId})`"
          stroke-width="3.2"
          stroke-linecap="round"
        />

        <g class="mera-face">
          <g class="mera-blush">
            <ellipse cx="19.6" cy="47.4" rx="3.5" ry="2.05" fill="#F27E4E" />
            <ellipse cx="44.4" cy="47.4" rx="3.5" ry="2.05" fill="#F27E4E" />
          </g>
          <g class="mera-eyes">
            <circle cx="23.6" cy="42.4" r="2.75" fill="#3B2314" />
            <circle cx="40.4" cy="42.4" r="2.75" fill="#3B2314" />
          </g>
          <path
            d="M27.8 45.2C29.1 49.5 34.9 49.5 36.2 45.2"
            stroke="#3B2314"
            stroke-width="2.65"
            stroke-linecap="round"
          />
        </g>
      </g>
    </svg>
    <span v-if="showShadow" class="brand-emblem__shadow" aria-hidden="true"></span>
  </span>
</template>
