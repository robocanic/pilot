import { describe, expect, it, vi } from "vitest";

import { handleWorkspaceKeydown } from "@/composables";

function createKeyEvent(
  overrides: Partial<KeyboardEvent>,
): KeyboardEvent & { prevented: boolean } {
  const event = {
    key: "",
    metaKey: false,
    ctrlKey: false,
    altKey: false,
    shiftKey: false,
    target: null,
    prevented: false,
    preventDefault() {
      event.prevented = true;
    },
    ...overrides,
  };
  return event as unknown as KeyboardEvent & { prevented: boolean };
}

function createHandlers(): {
  onNewConversation: ReturnType<typeof vi.fn<() => void>>;
  onToggleSidebar: ReturnType<typeof vi.fn<() => void>>;
  onFocusComposer: ReturnType<typeof vi.fn<() => void>>;
  onEscape: ReturnType<typeof vi.fn<() => void>>;
} {
  return {
    onNewConversation: vi.fn<() => void>(),
    onToggleSidebar: vi.fn<() => void>(),
    onFocusComposer: vi.fn<() => void>(),
    onEscape: vi.fn<() => void>(),
  };
}

describe("workspace keyboard shortcuts", () => {
  it("triggers new conversation on Cmd/Ctrl+K", () => {
    const handlers = createHandlers();
    const event = createKeyEvent({ key: "k", metaKey: true });

    expect(handleWorkspaceKeydown(event, handlers)).toBe(true);
    expect(event.prevented).toBe(true);
    expect(handlers.onNewConversation).toHaveBeenCalledOnce();
  });

  it("toggles sidebar on Cmd/Ctrl+\\", () => {
    const handlers = createHandlers();
    const event = createKeyEvent({ key: "\\", ctrlKey: true });

    expect(handleWorkspaceKeydown(event, handlers)).toBe(true);
    expect(event.prevented).toBe(true);
    expect(handlers.onToggleSidebar).toHaveBeenCalledOnce();
  });

  it("focuses composer on Cmd/Ctrl+/", () => {
    const handlers = createHandlers();
    const event = createKeyEvent({ key: "/", metaKey: true });

    expect(handleWorkspaceKeydown(event, handlers)).toBe(true);
    expect(event.prevented).toBe(true);
    expect(handlers.onFocusComposer).toHaveBeenCalledOnce();
  });

  it("handles Escape and ignores unmodified keys", () => {
    const handlers = createHandlers();
    expect(handleWorkspaceKeydown(createKeyEvent({ key: "Escape" }), handlers)).toBe(
      true,
    );
    expect(handlers.onEscape).toHaveBeenCalledOnce();

    expect(handleWorkspaceKeydown(createKeyEvent({ key: "k" }), handlers)).toBe(
      false,
    );
    expect(handlers.onNewConversation).not.toHaveBeenCalled();
  });
});
