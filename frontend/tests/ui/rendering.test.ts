import { createSSRApp, defineComponent, h, type App as VueApp } from "vue";
import { renderToString, type SSRContext } from "vue/server-renderer";
import { describe, expect, it } from "vitest";

import {
  AppConversationItem,
  AppMessageBubble,
  AppMessageList,
  AppShell,
  AppToolCallCard,
} from "@/components";
import { ApiClient, EventStreamClient } from "@/api";
import {
  ConversationStreamRuntime,
  StreamSnapshotRepository,
  type DisplayMessage,
  type ToolDisplay,
  useConversationStreamStore,
} from "@/stores";
import { parseEntityId } from "@/types";

import {
  createFakeStoreHarness,
  FakeEventSourceFactory,
  MemorySnapshotStorage,
  RecordingHttpTransport,
} from "../streaming/fakes";
import {
  derivedChunkEvent,
  derivedAgentEvent,
  derivedToolChunkEvent,
  goldenDefaultEvent,
  goldenAgentEvent,
} from "../streaming/fixtures";

const userId = parseEntityId("1", "user");
const conversationId = parseEntityId("123", "conversation");
const requestMessageId = parseEntityId("456", "request message");
const eventsUrl = "/api/v1/conversations/123/events";

const BubbleStub = defineComponent({
  name: "Bubble",
  props: {
    maxWidth: {
      type: String,
      default: "",
    },
  },
  setup(props, { slots }) {
    return () =>
      h(
        "div",
        { class: "bubble-stub", "data-max-width": props.maxWidth },
        slots.content?.(),
      );
  },
});

const DrawerStub = defineComponent({
  name: "ElDrawer",
  setup(_props, { slots }) {
    return () =>
      h("section", { "data-testid": "mobile-drawer" }, slots.default?.());
  },
});

const DropdownStub = defineComponent({
  name: "ElDropdown",
  setup(_props, { slots }) {
    return () =>
      h("div", { class: "dropdown-stub" }, [
        slots.default?.(),
        slots.dropdown?.(),
      ]);
  },
});

const DropdownMenuStub = defineComponent({
  name: "ElDropdownMenu",
  setup(_props, { slots }) {
    return () => h("ul", { class: "dropdown-menu-stub" }, slots.default?.());
  },
});

const DropdownItemStub = defineComponent({
  name: "ElDropdownItem",
  setup(_props, { slots }) {
    return () => h("li", { class: "dropdown-item-stub" }, slots.default?.());
  },
});

function registerUiStubs(app: VueApp): VueApp {
  app.component("Bubble", BubbleStub);
  app.component("ElDrawer", DrawerStub);
  app.component("ElDropdown", DropdownStub);
  app.component("ElDropdownMenu", DropdownMenuStub);
  app.component("ElDropdownItem", DropdownItemStub);
  return app;
}

describe("conversation UI rendering", () => {
  it("renders conversation actions behind one three-dot menu", async () => {
    const html = await renderToString(
      registerUiStubs(
        createSSRApp({
          render: () =>
            h(AppConversationItem, {
              conversation: {
                id: conversationId,
                title: "新建 Markdown 文件",
                status: "normal",
                agent_status: "idle",
                created_at: "2026-08-22T00:00:00Z",
                updated_at: "2026-08-22T00:00:00Z",
              },
              active: true,
            }),
        }),
      ),
    );

    expect(html).toContain('aria-label="新建 Markdown 文件 的更多操作"');
    expect(html).toContain("conversation-item__more-icon");
    expect(html).toContain(">重命名</span>");
    expect(html).toContain(">删除对话</span>");
    expect(html).toContain("conversation-item-menu__danger");
    expect(html).not.toContain("✎");
    expect(html).not.toContain(">×<");
  });

  it("lets the human message use the full conversation content width", async () => {
    const html = await renderToString(
      registerUiStubs(
        createSSRApp({
          render: () =>
            h(AppMessageBubble, {
              messageId: "456",
              role: "user",
              content: "A longer human message",
            }),
        }),
      ),
    );

    expect(html).toContain('data-max-width="min(50rem, 100%)"');
  });

  it("replaces a temporary assistant with the persisted message", async () => {
    const harness = createFakeStoreHarness();
    const factory = new FakeEventSourceFactory();
    const runtime = new ConversationStreamRuntime(
      new ApiClient(new RecordingHttpTransport([])),
      new EventStreamClient(factory),
      new StreamSnapshotRepository(new MemorySnapshotStorage()),
    );
    harness.stream.start(
      userId,
      conversationId,
      requestMessageId,
      eventsUrl,
      runtime,
    );
    const connection = factory.latest();
    connection.dispatch(goldenDefaultEvent("1-0", "text_chunk"));
    expect(harness.stream.stream?.streamingMessages).toHaveLength(1);

    connection.dispatch(goldenAgentEvent("2-0", "assistant_persisted"));

    expect(harness.stream.stream?.streamingMessages).toHaveLength(0);
    const formalMessages = harness.messages.forConversation(conversationId);
    expect(formalMessages).toHaveLength(1);
    const html = await renderToString(
      registerUiStubs(
        createSSRApp({
          render: () =>
            h(AppMessageList, {
              messages: formalMessages,
              streamingMessages:
                harness.stream.stream?.streamingMessages ?? [],
              tools: harness.stream.stream?.tools ?? [],
              loading: false,
            }),
        }),
      ),
    );
    expect(formalMessages[0]?.id).toBe(parseEntityId("457", "assistant message"));
    expect(html).not.toContain('data-message-id="457"');
    expect(html).toContain("slow_tool");
    expect(html).toContain("等待执行");
  });

  it("renders multiple completion IDs and all tool lifecycle states", async () => {
    createFakeStoreHarness();
    const factory = new FakeEventSourceFactory();
    const runtime = new ConversationStreamRuntime(
      new ApiClient(new RecordingHttpTransport([])),
      new EventStreamClient(factory),
      new StreamSnapshotRepository(new MemorySnapshotStorage()),
    );
    const stream = useConversationStreamStore();
    stream.start(userId, conversationId, requestMessageId, eventsUrl, runtime);
    const connection = factory.latest();
    connection.dispatch(derivedChunkEvent("1-0", "completion-a", "First"));
    connection.dispatch(derivedChunkEvent("2-0", "completion-b", "Second"));
    connection.dispatch(
      derivedToolChunkEvent("3-0", "completion-a", 0, {
        id: "call-running",
        name: "lookup",
        arguments: "{}",
      }),
    );
    connection.dispatch(
      derivedAgentEvent("4-0", "agent.tool.started", {
        tool_call_id: "call-running",
        name: "lookup",
      }),
    );
    connection.dispatch(
      derivedAgentEvent("5-0", "agent.tool.completed", {
        tool_call_id: "call-running",
        message_id: "900",
      }),
    );
    connection.dispatch(
      derivedAgentEvent("6-0", "agent.tool.started", {
        tool_call_id: "call-failed",
        name: "unstable",
      }),
    );
    connection.dispatch(
      derivedAgentEvent("7-0", "agent.tool.failed", {
        tool_call_id: "call-failed",
        message_id: "901",
        code: "tool_failed",
        message: "The tool could not finish.",
      }),
    );

    const app = registerUiStubs(
      createSSRApp({
        render: () =>
          h(AppMessageList, {
            messages: [],
            streamingMessages: stream.stream?.streamingMessages ?? [],
            tools: stream.stream?.tools ?? [],
            loading: false,
          }),
      }),
    );
    const html = await renderToString(app);

    expect(html).toContain("First");
    expect(html).toContain("Second");
    expect(html).toContain("已完成");
    expect(html).toContain("失败");
    expect(html).toContain("The tool could not finish.");
  });

  it("renders distinct started, completed, and failed tool cards", async () => {
    const html = await renderToString(
      registerUiStubs(createSSRApp({
        render: () =>
          h("div", [
            h(AppToolCallCard, {
              toolCallId: "one",
              name: "first",
              status: "started",
            }),
            h(AppToolCallCard, {
              toolCallId: "two",
              name: "second",
              status: "completed",
            }),
            h(AppToolCallCard, {
              toolCallId: "three",
              name: "third",
              status: "failed",
              errorMessage: "Recoverable failure",
            }),
          ]),
      })),
    );

    expect(html).toContain("执行中");
    expect(html).toContain("已完成");
    expect(html).toContain("失败");
    expect(html).toContain("Recoverable failure");
  });

  it("renders one ordered Tool trace when persisted results and live state overlap", async () => {
    const messages: readonly DisplayMessage[] = [
      displayMessage("457", "2", "assistant", null, [
        publicToolCall("call-one", "lookup"),
        publicToolCall("call-two", "unstable"),
      ]),
      displayMessage(
        "458",
        "3",
        "tool",
        '{"ok":true}',
        null,
        "call-one",
      ),
      displayMessage(
        "459",
        "4",
        "tool",
        '{"error":{"code":"tool_failed","message":"Recovered safely."}}',
        null,
        "call-two",
      ),
      displayMessage("460", "5", "assistant", "Finished after tools.", null),
    ];
    const tools: readonly ToolDisplay[] = [
      toolDisplay("call-one", "completed"),
      toolDisplay("call-two", "failed"),
    ];
    const html = await renderToString(
      registerUiStubs(
        createSSRApp({
          render: () =>
            h(AppMessageList, {
              messages,
              streamingMessages: [],
              tools,
              loading: false,
            }),
        }),
      ),
    );

    expect(countOccurrences(html, 'data-testid="agent-loop"')).toBe(1);
    expect(countOccurrences(html, 'data-testid="tool-card"')).toBe(2);
    expect(html).not.toContain('data-message-id="457"');
    expect(html).toContain('data-message-id="460"');
    expect(html).toContain("已执行 2 个步骤");
    expect(countOccurrences(html, 'data-tool-call-id="call-one"')).toBe(1);
    expect(countOccurrences(html, 'data-tool-call-id="call-two"')).toBe(1);
    expect(html.indexOf('data-tool-call-id="call-one"')).toBeLessThan(
      html.indexOf('data-tool-call-id="call-two"'),
    );
    expect(html.indexOf('data-tool-call-id="call-two"')).toBeLessThan(
      html.indexOf('data-message-id="460"'),
    );
    expect(html).toContain("Recovered safely.");
    expect(html).not.toContain("tool_failed");
  });

  it("renders a two-column shell and a mobile conversation drawer without a right rail", async () => {
    const context: SSRContext = {};
    const html = await renderToString(
      registerUiStubs(createSSRApp({
        render: () =>
          h(
            AppShell,
            {
              mobileOpen: true,
              sidebarCollapsed: false,
              "onUpdate:mobileOpen": (): void => undefined,
              "onUpdate:sidebarCollapsed": (): void => undefined,
            },
            {
              sidebar: () => h("nav", "Conversation navigation"),
              header: () => h("h1", "Current conversation"),
              default: () => h("section", "Message flow"),
              composer: () => h("form", "Composer"),
            },
          ),
      })),
      context,
    );

    expect(html).toContain('data-testid="desktop-layout"');
    expect(html).toContain('data-testid="mobile-menu"');
    expect(`${html}${Object.values(context.teleports ?? {}).join("")}`).toContain(
      "Conversation navigation",
    );
    expect(html).not.toContain("right-rail");
  });
});

function displayMessage(
  id: string,
  sequenceNo: string,
  role: DisplayMessage["role"],
  content: string | null,
  toolCalls: DisplayMessage["tool_calls"],
  toolCallId: string | null = null,
): DisplayMessage {
  return {
    id: parseEntityId(id, "message"),
    conversation_id: conversationId,
    sequence_no: sequenceNo,
    role,
    content,
    tool_calls: toolCalls,
    tool_call_id: toolCallId,
    request_message_id: requestMessageId,
    created_at: "2026-07-26T00:00:00Z",
  };
}

function publicToolCall(
  id: string,
  name: string,
): NonNullable<DisplayMessage["tool_calls"]>[number] {
  return {
    id,
    type: "function",
    function: { name, arguments: "{}" },
  };
}

function toolDisplay(
  toolCallId: string,
  status: ToolDisplay["status"],
): ToolDisplay {
  return {
    toolCallId,
    name: "",
    arguments: "",
    status,
    messageId: null,
    error: null,
  };
}

function countOccurrences(value: string, needle: string): number {
  return value.split(needle).length - 1;
}
