import { createSSRApp, defineComponent, h, type App as VueApp } from "vue";
import { createMemoryHistory } from "vue-router";
import { renderToString, type SSRContext } from "vue/server-renderer";
import { describe, expect, it } from "vitest";

import {
  AppAgentLoop,
  AppConversationItem,
  AppMessageBubble,
  AppMessageList,
  AppShell,
  AppToolCallCard,
} from "@/components";
import { ApiClient, EventStreamClient } from "@/api";
import { createAppRouter } from "@/router";
import {
  ConversationStreamRuntime,
  type ToolDisplay,
  type TurnViewModel,
  useConversationStreamStore,
} from "@/stores";
import {
  parseConversationResponse,
  parseEntityId,
  parseTurnResponse,
  type TurnStepMessageResponse,
} from "@/types";
import { ConversationWorkspaceView } from "@/views";

import {
  createFakeStoreHarness,
  FakeEventSourceFactory,
  RecordingHttpTransport,
} from "../streaming/fakes";
import {
  derivedAgentEvent,
  derivedChunkEvent,
  derivedToolChunkEvent,
  goldenAgentEvent,
  goldenDefaultEvent,
  loadHttpGolden,
} from "../streaming/fixtures";

const conversationId = parseEntityId("123", "conversation");
const turnId = parseEntityId("789", "turn");
const requestMessageId = parseEntityId("456", "request message");
const eventsUrl = "/api/v1/conversations/123/turns/789/events";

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

const XSenderStub = defineComponent({
  name: "XSender",
  setup(_props, { slots }) {
    return () =>
      h("div", { class: "x-sender-stub" }, [
        slots["action-list"]?.(),
        slots.footer?.(),
      ]);
  },
});

function registerUiStubs(app: VueApp): VueApp {
  app.component("Bubble", BubbleStub);
  app.component("ElDrawer", DrawerStub);
  app.component("ElDropdown", DropdownStub);
  app.component("ElDropdownMenu", DropdownMenuStub);
  app.component("ElDropdownItem", DropdownItemStub);
  app.component("XSender", XSenderStub);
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
              content: "A longer human message",
            }),
        }),
      ),
    );

    expect(html).toContain('data-max-width="min(50rem, 100%)"');
  });

  it("replaces a temporary assistant with the persisted message on the active turn", async () => {
    const harness = createFakeStoreHarness();
    const factory = new FakeEventSourceFactory();
    const runtime = new ConversationStreamRuntime(
      new ApiClient(new RecordingHttpTransport([])),
      new EventStreamClient(factory),
    );
    harness.turns.upsertTurn(
      parseTurnResponse(
        (loadHttpGolden().turn_accepted as { turn: unknown }).turn,
      ),
    );
    harness.stream.startTurn(conversationId, turnId, eventsUrl, runtime);
    const connection = factory.latest();
    connection.dispatch(goldenDefaultEvent("1-0", "text_chunk"));
    expect(harness.stream.stream?.streamingMessages).toHaveLength(1);

    connection.dispatch(goldenAgentEvent("2-0", "assistant_persisted"));

    expect(harness.stream.stream?.streamingMessages).toHaveLength(0);
    const currentTurns = harness.turns.forConversation(conversationId);
    expect(currentTurns[0]?.messages).toHaveLength(1);
    const html = await renderToString(
      registerUiStubs(
        createSSRApp({
          render: () =>
            h(AppMessageList, {
              turns: currentTurns,
              activeTurnId: turnId,
              streamingMessages:
                harness.stream.stream?.streamingMessages ?? [],
              tools: harness.stream.stream?.tools ?? [],
              loading: false,
            }),
        }),
      ),
    );
    expect(currentTurns[0]?.messages[0]?.id).toBe(
      parseEntityId("457", "assistant message"),
    );
    expect(html).not.toContain('data-message-id="457"');
    expect(html).toContain("slow_tool");
    expect(html).toContain("等待执行");
  });

  it("renders multiple completion IDs and all tool lifecycle states", async () => {
    const harness = createFakeStoreHarness();
    const factory = new FakeEventSourceFactory();
    const runtime = new ConversationStreamRuntime(
      new ApiClient(new RecordingHttpTransport([])),
      new EventStreamClient(factory),
    );
    harness.turns.upsertTurn(
      parseTurnResponse(
        (loadHttpGolden().turn_accepted as { turn: unknown }).turn,
      ),
    );
    const stream = useConversationStreamStore();
    stream.startTurn(conversationId, turnId, eventsUrl, runtime);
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
            turns: harness.turns.forConversation(conversationId),
            activeTurnId: turnId,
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
    expect(html).toContain("工具执行失败，未能获取结果。");
    expect(html).not.toContain("The tool could not finish.");
  });

  it("renders distinct started, completed, and failed tool cards with Chinese error copy", async () => {
    const html = await renderToString(
      registerUiStubs(
        createSSRApp({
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
                errorCode: "tool_timeout",
              }),
            ]),
        }),
      ),
    );

    expect(html).toContain("执行中");
    expect(html).toContain("已完成");
    expect(html).toContain("失败");
    expect(html).toContain("工具执行超时，未能按时返回结果。");
  });

  it("renders one ordered Tool trace when persisted results and live state overlap", async () => {
    const turn = makeTurnViewModel({
      id: turnId,
      turnNo: "1",
      turnStatus: "running",
      messages: [
        stepMessage("457", "2", "assistant", null, [
          publicToolCall("call-one", "lookup"),
          publicToolCall("call-two", "unstable"),
        ]),
        stepMessage("458", "3", "tool", '{"ok":true}', null, "call-one"),
        stepMessage(
          "459",
          "4",
          "tool",
          '{"error":{"code":"tool_failed","message":"Recovered safely."}}',
          null,
          "call-two",
        ),
        stepMessage("460", "5", "assistant", "Finished after tools.", null),
      ],
    });
    const tools: readonly ToolDisplay[] = [
      toolDisplay("call-one", "completed"),
      toolDisplay("call-two", "failed"),
    ];
    const html = await renderToString(
      registerUiStubs(
        createSSRApp({
          render: () =>
            h(AppMessageList, {
              turns: [turn],
              activeTurnId: turnId,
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
    expect(html).toContain("工具执行失败，未能获取结果。");
    expect(html).not.toContain("Recovered safely.");
    expect(html).not.toContain("tool_failed");
  });

  it("renders a two-column shell with an independent banner slot outside content", async () => {
    const context: SSRContext = {};
    const html = await renderToString(
      registerUiStubs(
        createSSRApp({
          render: () =>
            h(
              AppShell,
              {
                mobileOpen: true,
                sidebarCollapsed: false,
                emptyStage: true,
                "onUpdate:mobileOpen": (): void => undefined,
                "onUpdate:sidebarCollapsed": (): void => undefined,
              },
              {
                sidebar: () => h("nav", "Conversation navigation"),
                header: () => h("h1", "Current conversation"),
                banner: () => h("div", { class: "banner-probe" }, "Reconnect banner"),
                default: () => h("section", "Message flow"),
                composer: () => h("form", "Composer"),
              },
            ),
        }),
      ),
      context,
    );

    expect(html).toContain('data-testid="desktop-layout"');
    expect(html).toContain('data-testid="mobile-menu"');
    expect(html).toContain('data-testid="theme-toggle"');
    expect(html).toContain("app-shell__banner");
    expect(html.indexOf("app-shell__banner")).toBeLessThan(
      html.indexOf("app-shell__content"),
    );
    expect(`${html}${Object.values(context.teleports ?? {}).join("")}`).toContain(
      "Conversation navigation",
    );
    expect(html).not.toContain("right-rail");
  });

  it("renders per-turn token usage when present, hides when null, and renders inline turn error with role=alert", async () => {
    const withUsageAndError = await renderToString(
      registerUiStubs(
        createSSRApp({
          render: () =>
            h(AppAgentLoop, {
              turnId,
              requestMessageId,
              items: [
                {
                  kind: "assistant",
                  key: "message:457",
                  messageId: "457",
                  content: "Partial",
                  streaming: false,
                },
              ],
              streaming: false,
              turnStatus: "failed",
              error: {
                code: "agent_execution_failed",
                message: "Model provider failed safely.",
              },
              usage: {
                input_tokens: 120,
                output_tokens: 45,
                total_tokens: 165,
              },
            }),
        }),
      ),
    );
    const withoutUsageOrError = await renderToString(
      registerUiStubs(
        createSSRApp({
          render: () =>
            h(AppAgentLoop, {
              turnId,
              requestMessageId,
              items: [
                {
                  kind: "assistant",
                  key: "message:457",
                  messageId: "457",
                  content: "Hello",
                  streaming: false,
                },
              ],
              streaming: false,
              turnStatus: "completed",
              error: null,
              usage: null,
            }),
        }),
      ),
    );

    expect(withUsageAndError).toContain('data-testid="turn-token-usage"');
    expect(withUsageAndError).toContain('aria-live="off"');
    expect(withUsageAndError).toContain("165");
    expect(withUsageAndError).toContain('data-testid="turn-error"');
    expect(withUsageAndError).toContain('role="alert"');
    expect(withUsageAndError).toContain("本轮回复未能顺利完成，请稍后重试。");
    expect(withUsageAndError).not.toContain("Model provider failed safely.");

    expect(withoutUsageOrError).not.toContain('data-testid="turn-token-usage"');
    expect(withoutUsageOrError).not.toContain('data-testid="turn-error"');
  });

  it("renders load-older button when hasMore is true and hides it when false", async () => {
    const turn = makeTurnViewModel({ id: turnId, turnNo: "2" });
    const withMore = await renderToString(
      registerUiStubs(
        createSSRApp({
          render: () =>
            h(AppMessageList, {
              turns: [turn],
              streamingMessages: [],
              tools: [],
              loading: false,
              hasMore: true,
              loadingOlder: false,
            }),
        }),
      ),
    );
    const withoutMore = await renderToString(
      registerUiStubs(
        createSSRApp({
          render: () =>
            h(AppMessageList, {
              turns: [turn],
              streamingMessages: [],
              tools: [],
              loading: false,
              hasMore: false,
              loadingOlder: false,
            }),
        }),
      ),
    );

    expect(withMore).toContain('data-testid="load-older-turns"');
    expect(withMore).toContain("加载更早对话");
    expect(withoutMore).not.toContain('data-testid="load-older-turns"');
  });

  it("removes conversation-token-usage from workspace header and renders failed turn inline without global failed banner", async () => {
    const harness = createFakeStoreHarness();
    const router = createAppRouter(createMemoryHistory());
    await router.push(`/c/${conversationId}`);
    const conversation = {
      ...parseConversationResponse(loadHttpGolden().conversation_detail),
      agent_status: "failed" as const,
      last_error: {
        code: "agent_execution_failed",
        message: "Failed inside turn.",
      },
    };
    harness.conversations.current = conversation;
    harness.conversations.items = [conversation];
    harness.turns.upsertTurn({
      ...parseTurnResponse(
        (loadHttpGolden().turn_list as { items: unknown[] }).items[0],
      ),
      turn_status: "failed",
      error: { code: "agent_execution_failed", message: "Failed inside turn." },
      usage: { input_tokens: 100, output_tokens: 50, total_tokens: 150 },
    });

    const html = await renderToString(
      registerUiStubs(
        createSSRApp(ConversationWorkspaceView)
          .use(harness.pinia)
          .use(router),
      ),
    );

    expect(html).not.toContain('data-testid="conversation-token-usage"');
    expect(html).not.toContain('data-testid="status-banner"');
    expect(html).toContain('data-testid="turn-token-usage"');
    expect(html).toContain('data-testid="turn-error"');
    expect(html).toContain("本轮回复未能顺利完成，请稍后重试。");
    expect(html).not.toContain("Failed inside turn.");
  });

  it("renders local step-message retry banner when messagesError is set", async () => {
    const turn = makeTurnViewModel({ id: turnId, turnNo: "1" });
    const html = await renderToString(
      registerUiStubs(
        createSSRApp({
          render: () =>
            h(AppMessageList, {
              turns: [turn],
              streamingMessages: [],
              tools: [],
              loading: false,
              messagesError: "步骤详情加载失败，请点击重试。",
            }),
        }),
      ),
    );

    expect(html).toContain('data-testid="turn-messages-error"');
    expect(html).toContain("步骤详情加载失败，请点击重试。");
    expect(html).toContain("重试加载");
  });
});

function makeTurnViewModel(
  options: Readonly<{
    id: string;
    turnNo: string;
    turnStatus?: TurnViewModel["turn_status"];
    messages?: readonly TurnStepMessageResponse[];
    usage?: TurnViewModel["usage"];
    error?: TurnViewModel["error"];
  }>,
): TurnViewModel {
  return {
    id: parseEntityId(options.id, "turn"),
    conversation_id: conversationId,
    turn_no: options.turnNo,
    parent_turn_id: null,
    request_message_id: requestMessageId,
    attempt_no: 1,
    is_active: true,
    turn_status: options.turnStatus ?? "completed",
    final_message_id: null,
    provider: "openai",
    model: "gpt-test",
    model_calls: 1,
    tool_calls: 0,
    usage: options.usage ?? null,
    error: options.error ?? null,
    events_url: `/api/v1/conversations/${conversationId}/turns/${options.id}/events`,
    started_at: "2026-07-26T00:00:00Z",
    first_token_at: null,
    finished_at: options.turnStatus === "running" ? null : "2026-07-26T00:00:01Z",
    user_message: {
      id: requestMessageId,
      sequence_no: "1",
      role: "user",
      content: "Hello",
      created_at: "2026-07-26T00:00:00Z",
    },
    final_message: null,
    messages: options.messages ?? [],
    messagesLoaded: true,
  };
}

function stepMessage(
  id: string,
  sequenceNo: string,
  role: TurnStepMessageResponse["role"],
  content: string | null,
  toolCalls: TurnStepMessageResponse["tool_calls"],
  toolCallId: string | null = null,
): TurnStepMessageResponse {
  return {
    id: parseEntityId(id, "message"),
    turn_id: turnId,
    sequence_no: sequenceNo,
    role,
    content,
    tool_calls: toolCalls,
    tool_call_id: toolCallId,
    created_at: "2026-07-26T00:00:00Z",
  };
}

function publicToolCall(
  id: string,
  name: string,
): NonNullable<TurnStepMessageResponse["tool_calls"]>[number] {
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
