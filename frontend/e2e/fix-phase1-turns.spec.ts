import { expect, test, type APIRequestContext, type Page } from "@playwright/test";

type ScenarioStatus = Readonly<{
  final_chunk_paused: boolean;
  final_chunk_released: boolean;
  tool_completed: boolean;
  tool_call_count: number;
  model_call_count: number;
}>;

type TurnUsage = Readonly<{
  input_tokens: number;
  output_tokens: number;
  total_tokens: number;
}>;

type TurnItem = Readonly<{
  id: string;
  turn_status: "running" | "completed" | "failed";
  usage: TurnUsage | null;
}>;

type TurnList = Readonly<{
  items: readonly TurnItem[];
  next_cursor: string | null;
  active_turn_id: string | null;
}>;

test.beforeEach(async ({ request }) => {
  await resetScenario(request);
});

test.afterEach(async ({ request }) => {
  await resetScenario(request);
});

test("back-to-back multi-step turns stream live per-turn usage, settle with zero reloads, and persist across reload", async ({
  page,
}) => {
  await page.goto("/");
  await registerAccount(page);
  const request = page.context().request;
  await expect(page.getByTestId("desktop-layout")).toBeVisible();

  const submitPaths: string[] = [];
  const reloadCalls: string[] = [];
  page.on("request", (req) => {
    const url = new URL(req.url());
    if (req.method() === "POST" && url.pathname === "/api/v1/conversations") {
      submitPaths.push(url.pathname);
    }
    if (
      req.method() === "GET" &&
      (/^\/api\/v1\/conversations\/[1-9][0-9]*\/turns$/u.test(url.pathname) ||
        /^\/api\/v1\/conversations\/[1-9][0-9]*\/messages$/u.test(url.pathname))
    ) {
      reloadCalls.push(`${req.method()} ${url.pathname}`);
    }
  });

  const composer = page.getByTestId("composer");
  const draftEditor = composer.getByRole("textbox", {
    name: "输入经营问题，开始新对话",
  });
  const sendButton = composer.getByRole("button", { name: "发送消息" });

  await draftEditor.fill("multi-step-usage");
  await expect(sendButton).toBeEnabled();
  await sendButton.click();
  await expect(page).toHaveURL(/\/c\/[1-9][0-9]*$/u);
  const conversationId = conversationIdFrom(page);
  expect(submitPaths).toHaveLength(1);

  const toolCard = page.getByTestId("tool-card");
  await expect(toolCard).toBeVisible();
  await expect(toolCard).toContainText("已完成");
  await expect(page.getByText("Turn 1 complete:", { exact: false })).toBeVisible();
  await expect
    .poll(async () => readScenarioStatus(request))
    .toMatchObject({
      final_chunk_paused: true,
      tool_completed: true,
      tool_call_count: 1,
      model_call_count: 2,
    });

  // Step 1 tool-call usage is visible per-turn; no conversation-level total usage exists.
  await expect(page.getByTestId("turn-token-usage")).toHaveCount(1);
  await expect(page.getByTestId("turn-token-usage").first()).toContainText(
    "120 tokens · 输入 100 / 输出 20",
  );
  await expect(page.getByTestId("conversation-token-usage")).toHaveCount(0);

  const released = await request.post("/_test/e2e/release");
  expect(released.ok()).toBe(true);

  await expect(
    page.getByText("Turn 1 complete: step two done.", { exact: false }),
  ).toBeVisible();
  await expect(page.getByTestId("turn-token-usage").first()).toContainText(
    "300 tokens · 输入 250 / 输出 50",
  );
  await expect(page.getByTestId("status-banner")).toHaveCount(0);

  // Immediately send Turn 2 back-to-back via unified POST /api/v1/conversations.
  const replyEditor = composer.getByRole("textbox", {
    name: "给麦芽发送消息",
  });
  await expect(replyEditor).toBeVisible();
  await replyEditor.fill("turn-two-usage");
  await expect(sendButton).toBeEnabled();
  await sendButton.click();
  expect(submitPaths).toHaveLength(2);

  await expect(
    page.getByText("Turn 2 immediate reply.", { exact: false }),
  ).toBeVisible();
  await expect(page.getByTestId("status-banner")).toHaveCount(0);
  await expect(page.getByTestId("agent-loop")).toHaveCount(2);
  await expect(page.getByTestId("turn-token-usage")).toHaveCount(2);
  await expect(page.getByTestId("turn-token-usage").nth(0)).toContainText(
    "300 tokens · 输入 250 / 输出 50",
  );
  await expect(page.getByTestId("turn-token-usage").nth(1)).toContainText(
    "120 tokens · 输入 80 / 输出 40",
  );
  await expect(page.getByTestId("conversation-token-usage")).toHaveCount(0);

  // Zero GET /turns or GET /messages reloads occurred during both completed turns.
  expect(reloadCalls).toEqual([]);

  await expect
    .poll(async () => readConversationAgentStatus(request, conversationId))
    .toBe("idle");

  const turns = await readTurns(request, conversationId);
  expect(turns.items).toHaveLength(2);
  expect(turns.items.map((item) => item.turn_status)).toEqual([
    "completed",
    "completed",
  ]);
  expect(turns.items.map((item) => item.usage)).toEqual([
    { input_tokens: 250, output_tokens: 50, total_tokens: 300 },
    { input_tokens: 80, output_tokens: 40, total_tokens: 120 },
  ]);

  await page.reload();
  await expect(
    page.getByText("Turn 1 complete: step two done.", { exact: false }),
  ).toBeVisible();
  await expect(
    page.getByText("Turn 2 immediate reply.", { exact: false }),
  ).toBeVisible();
  await expect(page.getByTestId("agent-loop")).toHaveCount(2);
  await expect(page.getByTestId("turn-token-usage")).toHaveCount(2);
  await expect(page.getByTestId("turn-token-usage").nth(0)).toContainText(
    "300 tokens · 输入 250 / 输出 50",
  );
  await expect(page.getByTestId("turn-token-usage").nth(1)).toContainText(
    "120 tokens · 输入 80 / 输出 40",
  );
  await expect(page.getByTestId("conversation-token-usage")).toHaveCount(0);
  await expect(page.getByTestId("status-banner")).toHaveCount(0);
});

test("failed turn displays inline turn error without global banner or reload, unlocks composer, and next turn succeeds", async ({
  page,
}) => {
  await page.goto("/");
  await registerAccount(page);
  const request = page.context().request;
  await expect(page.getByTestId("desktop-layout")).toBeVisible();

  const reloadCalls: string[] = [];
  page.on("request", (req) => {
    const url = new URL(req.url());
    if (
      req.method() === "GET" &&
      (/^\/api\/v1\/conversations\/[1-9][0-9]*\/turns$/u.test(url.pathname) ||
        /^\/api\/v1\/conversations\/[1-9][0-9]*\/messages$/u.test(url.pathname))
    ) {
      reloadCalls.push(url.pathname);
    }
  });

  const composer = page.getByTestId("composer");
  const draftEditor = composer.getByRole("textbox", {
    name: "输入经营问题，开始新对话",
  });
  const sendButton = composer.getByRole("button", { name: "发送消息" });

  await draftEditor.fill("trigger-failure");
  await expect(sendButton).toBeEnabled();
  await sendButton.click();
  await expect(page).toHaveURL(/\/c\/[1-9][0-9]*$/u);
  const conversationId = conversationIdFrom(page);

  const inlineError = page.getByTestId("turn-error");
  await expect(inlineError).toHaveCount(1);
  await expect(inlineError).toBeVisible();
  await expect(inlineError).toContainText("本轮回复未能顺利完成，请稍后重试。");
  await expect(inlineError).not.toContainText("The Agent Loop could not complete.");
  await expect(page.getByTestId("status-banner")).toHaveCount(0);
  expect(reloadCalls).toEqual([]);

  // Composer must unlock automatically without reloading the page.
  const replyEditor = composer.getByRole("textbox", {
    name: "给麦芽发送消息",
  });
  await expect(replyEditor).toBeVisible();
  await replyEditor.fill("turn-after-failure");
  await expect(sendButton).toBeEnabled();
  await sendButton.click();

  await expect(
    page.getByText("Recovered successfully.", { exact: false }),
  ).toBeVisible();
  await expect(page.getByTestId("status-banner")).toHaveCount(0);
  await expect(page.getByTestId("turn-error")).toHaveCount(1);
  await expect(page.getByTestId("turn-token-usage")).toHaveCount(1);
  await expect(page.getByTestId("turn-token-usage").first()).toContainText(
    "60 tokens · 输入 45 / 输出 15",
  );
  await expect(page.getByTestId("conversation-token-usage")).toHaveCount(0);
  expect(reloadCalls).toEqual([]);

  await expect
    .poll(async () => readConversationAgentStatus(request, conversationId))
    .toBe("idle");

  const turns = await readTurns(request, conversationId);
  expect(turns.items).toHaveLength(2);
  expect(turns.items.map((item) => item.turn_status)).toEqual([
    "failed",
    "completed",
  ]);

  await page.reload();
  await expect(
    page.getByText("Recovered successfully.", { exact: false }),
  ).toBeVisible();
  await expect(page.getByTestId("turn-error")).toHaveCount(1);
  await expect(page.getByTestId("turn-token-usage")).toHaveCount(1);
  await expect(page.getByTestId("turn-token-usage").first()).toContainText(
    "60 tokens · 输入 45 / 输出 15",
  );
  await expect(page.getByTestId("status-banner")).toHaveCount(0);
});

test("null-usage turn hides per-turn token usage before and after reload", async ({
  page,
}) => {
  await page.goto("/");
  await registerAccount(page);
  const request = page.context().request;
  await expect(page.getByTestId("desktop-layout")).toBeVisible();

  const composer = page.getByTestId("composer");
  const draftEditor = composer.getByRole("textbox", {
    name: "输入经营问题，开始新对话",
  });
  const sendButton = composer.getByRole("button", { name: "发送消息" });

  await draftEditor.fill("no-usage");
  await expect(sendButton).toBeEnabled();
  await sendButton.click();
  await expect(page).toHaveURL(/\/c\/[1-9][0-9]*$/u);
  const conversationId = conversationIdFrom(page);

  await expect(
    page.getByText("Reply without usage metadata.", { exact: false }),
  ).toBeVisible();
  await expect
    .poll(async () => readConversationAgentStatus(request, conversationId))
    .toBe("idle");

  await expect(page.getByTestId("agent-loop")).toHaveCount(1);
  await expect(page.getByTestId("turn-token-usage")).toHaveCount(0);
  await expect(page.getByTestId("conversation-token-usage")).toHaveCount(0);
  await expect(page.getByTestId("status-banner")).toHaveCount(0);

  const turns = await readTurns(request, conversationId);
  expect(turns.items).toHaveLength(1);
  expect(turns.items[0]?.turn_status).toBe("completed");
  expect(turns.items[0]?.usage).toBeNull();

  await page.reload();
  await expect(
    page.getByText("Reply without usage metadata.", { exact: false }),
  ).toBeVisible();
  await expect(page.getByTestId("agent-loop")).toHaveCount(1);
  await expect(page.getByTestId("turn-token-usage")).toHaveCount(0);
  await expect(page.getByTestId("conversation-token-usage")).toHaveCount(0);
});

test("long conversation loads latest 20 turns + 1 batch messages call, expands tool with 0 requests, and prepends older turns", async ({
  page,
}) => {
  await page.goto("/");
  await registerAccount(page);
  const request = page.context().request;
  await expect(page.getByTestId("desktop-layout")).toBeVisible();

  const seeded = await request.post("/_test/e2e/seed-long-conversation?turn_count=25");
  expect(seeded.ok()).toBe(true);
  const seededBody: unknown = await seeded.json();
  if (!isRecord(seededBody) || typeof seededBody.conversation_id !== "string") {
    throw new Error("Invalid seed response.");
  }
  const conversationId = seededBody.conversation_id;

  const turnRequests: string[] = [];
  const messageBatchRequests: string[] = [];
  page.on("request", (req) => {
    const url = new URL(req.url());
    if (req.method() !== "GET") {
      return;
    }
    if (url.pathname === `/api/v1/conversations/${conversationId}/turns`) {
      turnRequests.push(url.search);
    }
    if (url.pathname === `/api/v1/conversations/${conversationId}/messages`) {
      messageBatchRequests.push(url.search);
    }
  });

  await page.goto(`/c/${conversationId}`);
  await expect(page.getByText("Historical reply #25", { exact: true })).toBeVisible();
  await expect(page.getByTestId("agent-loop")).toHaveCount(20);
  await expect(page.getByText("Historical prompt #6", { exact: true })).toBeAttached();
  await expect(page.getByText("Historical prompt #5", { exact: true })).toHaveCount(0);

  // Wait for the single batch GET /messages?turn_id=... to hydrate the latest page's tool step.
  const toolCard = page.getByTestId("tool-card");
  await expect(toolCard).toHaveCount(1);
  expect(turnRequests).toHaveLength(1);
  expect(messageBatchRequests).toHaveLength(1);
  expect(
    new URLSearchParams(messageBatchRequests[0]).getAll("turn_id"),
  ).toHaveLength(20);

  // Expanding the collapsed tool group & card makes ZERO additional network requests.
  const messageCountBeforeExpand = messageBatchRequests.length;
  await page.getByRole("button", { name: "已执行 1 个步骤" }).click();
  await toolCard.getByText("查看详情", { exact: true }).click();
  await expect(toolCard).toContainText("seeded-tool-output");
  expect(messageBatchRequests).toHaveLength(messageCountBeforeExpand);

  // Load older 5 turns via the top pagination button.
  const loadOlderButton = page.getByTestId("load-older-turns");
  await expect(loadOlderButton).toBeVisible();
  await loadOlderButton.click();

  await expect(page.getByTestId("agent-loop")).toHaveCount(25);
  await expect(page.getByText("Historical prompt #1", { exact: true })).toBeAttached();
  await expect(page.getByText("Historical reply #5", { exact: true })).toBeAttached();
  await expect(loadOlderButton).toHaveCount(0);
  expect(turnRequests).toHaveLength(2);
  expect(messageBatchRequests).toHaveLength(2);
  expect(
    new URLSearchParams(messageBatchRequests[1]).getAll("turn_id"),
  ).toHaveLength(5);
});

test("non-existent conversation displays Chinese 404 state without raw English error and recovers to draft", async ({
  page,
}) => {
  await page.goto("/");
  await registerAccount(page);
  await expect(page.getByTestId("desktop-layout")).toBeVisible();

  await page.goto("/c/999999");
  await expect(page.getByTestId("conversation-not-found")).toBeVisible();
  await expect(page.getByText("该对话不存在或已被删除")).toBeVisible();
  await expect(page.getByText("Conversation not found.")).toHaveCount(0);
  await expect(page.getByTestId("status-banner")).toHaveCount(0);
  await expect(page.getByTestId("composer")).toHaveCount(0);

  await page.getByTestId("conversation-not-found-new").click();
  await expect(page).toHaveURL(/\/$/u);
  await expect(page.getByTestId("composer")).toBeVisible();
  const editor = page
    .getByTestId("composer")
    .getByRole("textbox", { name: "输入经营问题，开始新对话" });
  await expect(editor).toBeVisible();
});

async function resetScenario(request: APIRequestContext): Promise<void> {
  const response = await request.post("/_test/e2e/reset");
  expect(response.ok()).toBe(true);
}

async function registerAccount(page: Page): Promise<void> {
  const email = `fix-phase1-${crypto.randomUUID()}@example.com`;
  const password = `Mera-${crypto.randomUUID()}-credential`;
  await expect(page).toHaveURL(/\/login(?:\?|$)/u);
  await page.getByRole("link", { name: "创建账号" }).click();
  await page.getByLabel("显示名称").fill("Fix Phase1 User");
  await page.getByLabel("邮箱").fill(email);
  await page.getByLabel("密码", { exact: true }).fill(password);
  await page.getByRole("button", { name: "创建账号" }).click();
  await expect(page).toHaveURL(/\/$/u);
}

function conversationIdFrom(page: Page): string {
  const match = /\/c\/([1-9][0-9]*)$/u.exec(new URL(page.url()).pathname);
  if (match?.[1] === undefined) {
    throw new Error(`Expected a conversation route, received ${page.url()}`);
  }
  return match[1];
}

async function readScenarioStatus(
  request: APIRequestContext,
): Promise<ScenarioStatus> {
  const response = await request.get("/_test/e2e/status");
  expect(response.ok()).toBe(true);
  const value: unknown = await response.json();
  if (!isRecord(value)) {
    throw new Error("The E2E status response is not an object.");
  }
  return {
    final_chunk_paused: readBoolean(value, "final_chunk_paused"),
    final_chunk_released: readBoolean(value, "final_chunk_released"),
    tool_completed: readBoolean(value, "tool_completed"),
    tool_call_count: readNumber(value, "tool_call_count"),
    model_call_count: readNumber(value, "model_call_count"),
  };
}

async function readConversationAgentStatus(
  request: APIRequestContext,
  conversationId: string,
): Promise<string> {
  const response = await request.get(`/api/v1/conversations/${conversationId}`);
  expect(response.ok()).toBe(true);
  const value: unknown = await response.json();
  if (!isRecord(value) || typeof value.agent_status !== "string") {
    throw new Error("The Conversation API response has no agent_status.");
  }
  return value.agent_status;
}

async function readTurns(
  request: APIRequestContext,
  conversationId: string,
): Promise<TurnList> {
  const response = await request.get(
    `/api/v1/conversations/${conversationId}/turns`,
  );
  expect(response.ok()).toBe(true);
  const value: unknown = await response.json();
  if (!isRecord(value) || !Array.isArray(value.items)) {
    throw new Error("The Turns API response is invalid.");
  }
  expect("has_more" in value).toBe(false);
  expect("total_usage" in value).toBe(false);
  return {
    items: value.items.map((item) => {
      if (!isRecord(item) || typeof item.id !== "string") {
        throw new Error("The Turns API returned an invalid turn item.");
      }
      const turnStatus = item.turn_status;
      if (
        turnStatus !== "running" &&
        turnStatus !== "completed" &&
        turnStatus !== "failed"
      ) {
        throw new Error("The Turns API returned an invalid turn_status.");
      }
      return {
        id: item.id,
        turn_status: turnStatus,
        usage: readNullableUsage(item.usage),
      };
    }),
    next_cursor: typeof value.next_cursor === "string" ? value.next_cursor : null,
    active_turn_id:
      typeof value.active_turn_id === "string" ? value.active_turn_id : null,
  };
}

function readNullableUsage(value: unknown): TurnUsage | null {
  if (value === null) {
    return null;
  }
  if (!isRecord(value)) {
    throw new Error("Expected turn usage to be an object or null.");
  }
  return {
    input_tokens: readNumber(value, "input_tokens"),
    output_tokens: readNumber(value, "output_tokens"),
    total_tokens: readNumber(value, "total_tokens"),
  };
}

function readBoolean(
  record: Readonly<Record<string, unknown>>,
  key: string,
): boolean {
  const value = record[key];
  if (typeof value !== "boolean") {
    throw new Error(`Expected ${key} to be a boolean.`);
  }
  return value;
}

function readNumber(
  record: Readonly<Record<string, unknown>>,
  key: string,
): number {
  const value = record[key];
  if (typeof value !== "number") {
    throw new Error(`Expected ${key} to be a number.`);
  }
  return value;
}

function isRecord(value: unknown): value is Readonly<Record<string, unknown>> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}
