import {
  defineComponent,
  h,
  nextTick,
  ref,
  type PropType,
} from "vue";
import { beforeEach, describe, expect, it, vi } from "vitest";

import ComposerScript from "@/components/AppChatComposer.vue";
import ConversationItemScript from "@/components/AppConversationItem.vue";
import MessageListScript from "@/components/AppMessageList.vue";
import ShellScript from "@/components/AppShell.vue";
import type { TurnViewModel } from "@/stores";
import {
  parseConversationResponse,
  parseTurnResponse,
  type ConversationSummary,
} from "@/types";

import { loadHttpGolden } from "../streaming/fixtures";
import {
  findTestNode,
  invokeBinding,
  mountForTest,
  readBindingRef,
  runScriptSetup,
  trigger,
} from "./renderer";

const senderControl: {
  text: string;
  clearCount: number;
} = {
  text: "",
  clearCount: 0,
};

const SenderStub = defineComponent({
  name: "XSender",
  emits: {
    change: (): boolean => true,
    submit: (): boolean => true,
  },
  setup(_props, { emit, expose }) {
    expose({
      getModelValue: () => ({
        html: "",
        text: senderControl.text,
        mention: [],
        trigger: {},
        select: {},
        input: {},
      }),
      clear: () => {
        senderControl.text = "";
        senderControl.clearCount += 1;
      },
    });
    return () =>
      h("sender-editor", {
        onInput: (value: unknown): void => {
          if (typeof value !== "string") {
            throw new Error("Sender input must be a string.");
          }
          senderControl.text = value;
          emit("change");
        },
        onKeydown: (key: unknown): void => {
          if (key === "Enter") {
            emit("submit");
          }
        },
      });
  },
});

const InteractiveComposer = defineComponent({
  props: {
    disabled: { type: Boolean, required: true },
    loading: { type: Boolean, required: true },
    maxLength: { type: Number, required: true },
    placeholder: { type: String, default: "Message Pilot" },
    onSend: {
      type: Function as PropType<(content: string) => Promise<void>>,
      required: true,
    },
  },
  setup(props, context) {
    const bindings = runScriptSetup(ComposerScript, props, context);
    const sender = readBindingRef(bindings, "sender");
    const validationError = readBindingRef(bindings, "validationError");
    return () =>
      h("composer-host", [
        h(SenderStub, {
          ref: sender,
          onChange: (): unknown => invokeBinding(bindings, "syncDraft"),
          onSubmit: (): unknown => invokeBinding(bindings, "submit"),
        }),
        h("composer-error", String(validationError.value ?? "")),
      ]);
  },
});

const InteractiveConversationItem = defineComponent({
  props: {
    conversation: {
      type: Object as PropType<ConversationSummary>,
      required: true,
    },
    active: { type: Boolean, required: true },
  },
  emits: {
    select: (_conversationId: string): boolean => true,
    rename: (_conversationId: string, _title: string): boolean => true,
    remove: (_conversationId: string): boolean => true,
  },
  setup(props, context) {
    const bindings = runScriptSetup(ConversationItemScript, props, context);
    const editing = readBindingRef(bindings, "editing");
    const titleDraft = readBindingRef(bindings, "titleDraft");
    const titleInput = readBindingRef(bindings, "titleInput");
    return () => {
      if (editing.value === true) {
        return h("conversation-title-input", {
          ref: titleInput,
          value: titleDraft.value,
          onInput: (value: unknown): void => {
            if (typeof value !== "string") {
              throw new Error("Conversation title must be a string.");
            }
            titleDraft.value = value;
          },
          onKeydown: (key: unknown): unknown =>
            key === "Enter"
              ? invokeBinding(bindings, "commitRename")
              : key === "Escape"
                ? invokeBinding(bindings, "cancelRename")
                : undefined,
        });
      }
      return h("conversation-actions", [
        h("more-actions-button"),
        h("rename-menu-item", {
          onClick: (): unknown =>
            invokeBinding(bindings, "handleMenuCommand", "rename"),
          onKeydown: (key: unknown): unknown =>
            key === "Enter"
              ? invokeBinding(bindings, "handleMenuCommand", "rename")
              : undefined,
        }),
        h("delete-menu-item", {
          onClick: (): unknown =>
            invokeBinding(bindings, "handleMenuCommand", "remove"),
          onKeydown: (key: unknown): unknown =>
            key === "Enter"
              ? invokeBinding(bindings, "handleMenuCommand", "remove")
              : undefined,
        }),
      ]);
    };
  },
});

const InteractiveShell = defineComponent({
  props: {
    mobileOpen: { type: Boolean, required: true },
    sidebarCollapsed: { type: Boolean, required: true },
  },
  emits: {
    "update:mobileOpen": (_open: boolean): boolean => true,
    "update:sidebarCollapsed": (_collapsed: boolean): boolean => true,
  },
  setup(props, context) {
    const bindings = runScriptSetup(ShellScript, props, context);
    const mobileOpen = readBindingRef(bindings, "mobileOpen");
    const sidebarCollapsed = readBindingRef(bindings, "sidebarCollapsed");
    return () =>
      h("shell-host", [
        h("mobile-menu-button", {
          onClick: (): void => {
            mobileOpen.value = true;
          },
        }),
        h("sidebar-toggle-button", {
          onClick: (): void => {
            sidebarCollapsed.value = !sidebarCollapsed.value;
          },
        }),
        h("drawer-state", String(mobileOpen.value)),
        h("sidebar-state", String(sidebarCollapsed.value)),
      ]);
  },
});

const InteractiveShellHost = defineComponent({
  setup() {
    const mobileOpen = ref(false);
    const sidebarCollapsed = ref(false);
    return () =>
      h(InteractiveShell, {
        mobileOpen: mobileOpen.value,
        sidebarCollapsed: sidebarCollapsed.value,
        "onUpdate:mobileOpen": (open: boolean): void => {
          mobileOpen.value = open;
        },
        "onUpdate:sidebarCollapsed": (collapsed: boolean): void => {
          sidebarCollapsed.value = collapsed;
        },
      });
  },
});

const InteractiveMessageList = defineComponent({
  props: {
    turns: { type: Array as PropType<readonly TurnViewModel[]>, required: true },
    streamingMessages: { type: Array, required: true },
    tools: { type: Array, required: true },
    loading: { type: Boolean, required: true },
    hasMore: { type: Boolean, default: false },
    loadingOlder: { type: Boolean, default: false },
  },
  emits: {
    "load-older": (): boolean => true,
  },
  setup(props, context) {
    const bindings = runScriptSetup(MessageListScript, props, context);
    const scroller = readBindingRef(bindings, "scroller");
    return () =>
      h("message-scroller", {
        ref: scroller,
        onScroll: (): unknown =>
          invokeBinding(bindings, "updateFollowPreference"),
        onFollow: (): unknown =>
          invokeBinding(bindings, "scrollToLatestIfFollowing"),
        onLoadOlderClick: (): unknown =>
          invokeBinding(bindings, "requestLoadOlder"),
      });
  },
});

describe("real script-setup component interactions", () => {
  beforeEach(() => {
    senderControl.text = "";
    senderControl.clearCount = 0;
  });

  it("drives Composer input and Enter, clearing only after success", async () => {
    const onSend = vi.fn<(content: string) => Promise<void>>().mockResolvedValue();
    const mounted = mountForTest(InteractiveComposer, {
      disabled: false,
      loading: false,
      maxLength: 100,
      onSend,
    });
    const editor = findTestNode(mounted.root, "sender-editor");

    await trigger(editor, "onInput", "  Hello  ");
    await trigger(editor, "onKeydown", "Enter");
    await flushPromises();

    expect(onSend).toHaveBeenCalledWith("Hello");
    expect(senderControl).toEqual({ text: "", clearCount: 1 });
    mounted.app.unmount();
  });

  it("keeps Composer content and displays an error when Enter submission fails", async () => {
    const onSend = vi
      .fn<(content: string) => Promise<void>>()
      .mockRejectedValue(new Error("busy"));
    const mounted = mountForTest(InteractiveComposer, {
      disabled: false,
      loading: false,
      maxLength: 100,
      onSend,
    });
    const editor = findTestNode(mounted.root, "sender-editor");

    await trigger(editor, "onInput", "Keep me");
    await trigger(editor, "onKeydown", "Enter");
    await flushPromises();

    expect(onSend).toHaveBeenCalledWith("Keep me");
    expect(senderControl).toEqual({ text: "Keep me", clearCount: 0 });
    expect(findTestNode(mounted.root, "composer-error").children[0]?.text).toContain(
      "草稿已保留",
    );
    mounted.app.unmount();
  });

  it("drives ConversationItem rename and delete commands from its actions menu", async () => {
    const conversation = parseConversationResponse(
      loadHttpGolden().conversation_detail,
    );
    const renamed = vi.fn<(conversationId: string, title: string) => void>();
    const removed = vi.fn<(conversationId: string) => void>();
    const mounted = mountForTest(InteractiveConversationItem, {
      conversation,
      active: true,
      onRename: renamed,
      onRemove: removed,
    });

    expect(findTestNode(mounted.root, "more-actions-button")).toBeDefined();
    await trigger(findTestNode(mounted.root, "rename-menu-item"), "onKeydown", "Enter");
    await nextTick();
    const input = findTestNode(mounted.root, "conversation-title-input");
    expect(input.focusCount).toBe(1);
    expect(input.selectCount).toBe(1);
    await trigger(input, "onInput", "Renamed with keyboard");
    await trigger(input, "onKeydown", "Enter");
    await nextTick();
    expect(renamed).toHaveBeenCalledWith(
      conversation.id,
      "Renamed with keyboard",
    );

    await trigger(findTestNode(mounted.root, "delete-menu-item"), "onKeydown", "Enter");
    expect(removed).toHaveBeenCalledWith(conversation.id);
    mounted.app.unmount();
  });

  it("opens the mobile Drawer model from the menu control", async () => {
    const mounted = mountForTest(InteractiveShellHost, {});

    await trigger(findTestNode(mounted.root, "mobile-menu-button"), "onClick");
    await nextTick();

    expect(findTestNode(mounted.root, "drawer-state").children[0]?.text).toBe(
      "true",
    );
    mounted.app.unmount();
  });

  it("collapses and restores the desktop conversation sidebar", async () => {
    const mounted = mountForTest(InteractiveShellHost, {});
    const toggle = findTestNode(mounted.root, "sidebar-toggle-button");

    await trigger(toggle, "onClick");
    await nextTick();
    expect(findTestNode(mounted.root, "sidebar-state").children[0]?.text).toBe(
      "true",
    );

    await trigger(toggle, "onClick");
    await nextTick();
    expect(findTestNode(mounted.root, "sidebar-state").children[0]?.text).toBe(
      "false",
    );
    mounted.app.unmount();
  });

  it("auto-scrolls only while the user remains near the bottom and emits load-older near top", async () => {
    const onLoadOlder = vi.fn();
    const baseTurn = parseTurnResponse(
      (loadHttpGolden().turn_list as { items: unknown[] }).items[0],
    );
    const turn2: TurnViewModel = {
      ...baseTurn,
      id: "702",
      turn_no: "2",
      messages: [],
      messagesLoaded: true,
    };
    const turn1: TurnViewModel = {
      ...baseTurn,
      id: "701",
      turn_no: "1",
      messages: [],
      messagesLoaded: true,
    };
    const turnsRef = ref<readonly TurnViewModel[]>([turn2]);
    const hasMoreRef = ref(true);

    const Host = defineComponent({
      setup() {
        return () =>
          h(InteractiveMessageList, {
            turns: turnsRef.value,
            streamingMessages: [],
            tools: [],
            loading: false,
            hasMore: hasMoreRef.value,
            loadingOlder: false,
            onLoadOlder,
          });
      },
    });
    const mounted = mountForTest(Host, {});
    const scroller = findTestNode(mounted.root, "message-scroller");
    await flushPromises();
    expect(scroller.scrollTop).toBe(500);

    // User scrolls away from bottom: auto-scroll stops
    scroller.scrollTop = 100;
    scroller.scrollHeight = 800;
    await trigger(scroller, "onScroll");
    scroller.scrollHeight = 900;
    await trigger(scroller, "onFollow");
    await nextTick();
    expect(scroller.scrollTop).toBe(100);

    // Clicking or scrolling near top emits load-older
    await trigger(scroller, "onLoadOlderClick");
    expect(onLoadOlder).toHaveBeenCalledOnce();

    // Prepending older turn preserves scroll anchor: scrollTop += newScrollHeight - prevScrollHeight
    scroller.scrollTop = 20;
    scroller.scrollHeight = 900;
    turnsRef.value = [turn1, turn2];
    await Promise.resolve();
    scroller.scrollHeight = 1_300;
    await flushPromises();
    expect(scroller.scrollTop).toBe(420);

    // Scrolling back to bottom re-enables auto-scroll
    scroller.scrollTop = 1_200;
    await trigger(scroller, "onScroll");
    scroller.scrollHeight = 1_500;
    await trigger(scroller, "onFollow");
    await nextTick();
    expect(scroller.scrollTop).toBe(1_500);
    mounted.app.unmount();
  });
});

async function flushPromises(): Promise<void> {
  await Promise.resolve();
  await Promise.resolve();
  await nextTick();
}
