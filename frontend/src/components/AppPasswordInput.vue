<script setup lang="ts">
import { ref } from "vue";
import { Eye, EyeOff } from "@lucide/vue";

const props = withDefaults(
  defineProps<{
    id?: string;
    name?: string;
    autocomplete: "current-password" | "new-password";
    placeholder: string;
    disabled: boolean;
    invalid?: boolean;
    describedBy?: string;
  }>(),
  {
    id: undefined,
    name: "password",
    invalid: false,
    describedBy: undefined,
  },
);

const emit = defineEmits<{
  blur: [];
}>();

const model = defineModel<string>({ required: true });
const showPassword = ref(false);
</script>

<template>
  <div class="auth-form__password-wrap">
    <input
      :id="props.id"
      v-model="model"
      :type="showPassword ? 'text' : 'password'"
      :name="props.name"
      :autocomplete="props.autocomplete"
      :placeholder="props.placeholder"
      minlength="8"
      maxlength="32"
      :aria-invalid="props.invalid ? 'true' : undefined"
      :aria-describedby="props.describedBy"
      required
      :disabled="props.disabled"
      @blur="emit('blur')"
    />
    <button
      type="button"
      class="icon-button auth-form__password-toggle"
      :aria-label="showPassword ? '隐藏密码' : '显示密码'"
      :disabled="props.disabled"
      @click="showPassword = !showPassword"
    >
      <EyeOff
        v-if="showPassword"
        :size="16"
        :stroke-width="1.75"
        aria-hidden="true"
      />
      <Eye v-else :size="16" :stroke-width="1.75" aria-hidden="true" />
    </button>
  </div>
</template>
