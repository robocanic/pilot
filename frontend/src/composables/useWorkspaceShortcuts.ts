import { onBeforeUnmount, onMounted } from "vue";

export interface WorkspaceShortcutHandlers {
  readonly onNewConversation: () => void;
  readonly onToggleSidebar: () => void;
  readonly onFocusComposer: () => void;
  readonly onEscape?: () => void;
}

export function isEditableTarget(target: EventTarget | null): boolean {
  if (typeof HTMLElement === "undefined" || !(target instanceof HTMLElement)) {
    return false;
  }
  if (target.isContentEditable) {
    return true;
  }
  const tag = target.tagName;
  return tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT";
}

export function handleWorkspaceKeydown(
  event: KeyboardEvent,
  handlers: WorkspaceShortcutHandlers,
): boolean {
  if (event.key === "Escape") {
    if (handlers.onEscape !== undefined) {
      handlers.onEscape();
      return true;
    }
    return false;
  }

  const mod = event.metaKey || event.ctrlKey;
  if (!mod || event.altKey) {
    return false;
  }

  const key = event.key.toLowerCase();
  if (key === "k" && !event.shiftKey) {
    event.preventDefault();
    handlers.onNewConversation();
    return true;
  }
  if ((key === "\\" || key === "b") && !event.shiftKey && !isEditableTarget(event.target)) {
    event.preventDefault();
    handlers.onToggleSidebar();
    return true;
  }
  if (key === "\\" && !event.shiftKey) {
    event.preventDefault();
    handlers.onToggleSidebar();
    return true;
  }
  if (key === "/" && !event.shiftKey) {
    event.preventDefault();
    handlers.onFocusComposer();
    return true;
  }
  return false;
}

export function useWorkspaceShortcuts(handlers: WorkspaceShortcutHandlers): void {
  function listener(event: KeyboardEvent): void {
    handleWorkspaceKeydown(event, handlers);
  }

  onMounted(() => {
    if (typeof window !== "undefined") {
      window.addEventListener("keydown", listener);
    }
  });

  onBeforeUnmount(() => {
    if (typeof window !== "undefined") {
      window.removeEventListener("keydown", listener);
    }
  });
}
