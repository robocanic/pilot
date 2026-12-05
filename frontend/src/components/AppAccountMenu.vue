<script setup lang="ts">
import { ChevronsUpDown, Keyboard, LogOut } from "@lucide/vue";

const props = withDefaults(
  defineProps<{
    displayName?: string | null;
    logoutLoading?: boolean;
    showShortcuts?: boolean;
  }>(),
  {
    displayName: null,
    logoutLoading: false,
    showShortcuts: true,
  },
);

const emit = defineEmits<{
  logout: [];
  openShortcuts: [];
}>();

function handleCommand(command: string | number | object): void {
  if (command === "shortcuts") {
    emit("openShortcuts");
    return;
  }
  if (command === "logout" && !props.logoutLoading) {
    emit("logout");
  }
}
</script>

<template>
  <div class="app-shell__account">
    <ElDropdown
      trigger="click"
      placement="top-start"
      popper-class="app-shell-account-popper"
      :show-arrow="false"
      @command="handleCommand"
    >
      <button
        type="button"
        class="app-shell__account-trigger"
        aria-haspopup="menu"
        :aria-label="`账号菜单：${props.displayName ?? '当前用户'}`"
      >
        <span class="app-shell__avatar" aria-hidden="true">
          {{ (props.displayName ?? "账").slice(0, 1).toUpperCase() }}
        </span>
        <span class="app-shell__account-name">{{ props.displayName ?? "账号" }}</span>
        <ChevronsUpDown
          class="app-shell__account-chevron"
          :size="14"
          :stroke-width="1.75"
          aria-hidden="true"
        />
      </button>
      <template #dropdown>
        <ElDropdownMenu>
          <ElDropdownItem
            v-if="props.showShortcuts"
            command="shortcuts"
            text-value="快捷键说明"
          >
            <Keyboard :size="15" :stroke-width="1.75" aria-hidden="true" />
            <span>快捷键说明</span>
          </ElDropdownItem>
          <ElDropdownItem
            command="logout"
            text-value="退出登录"
            :disabled="props.logoutLoading"
            class="conversation-item-menu__danger"
          >
            <LogOut :size="15" :stroke-width="1.75" aria-hidden="true" />
            <span>{{ props.logoutLoading ? "正在退出…" : "退出登录" }}</span>
          </ElDropdownItem>
        </ElDropdownMenu>
      </template>
    </ElDropdown>
  </div>
</template>
