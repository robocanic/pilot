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
  total_usage: TurnUsage | null;
}>;

test.beforeEach(async ({ request }) => {
  await resetScenario(request);
});

test.afterEach(async ({ request }) => {
  await resetScenario(request);
});

test("back-to-back multi-step turns stream live cumulative usage and persist across reload", async ({
  page,
}) => {
  await page.goto("/");
  await registerAccount(page);
  const request = page.context().request;
  await expect(page.getByTestId("desktop-layout")).toBeVisible();

  const composer = page.getByTestId("composer");
  const draftEditor = composer.getByRole("textbox", {
    name: "输入消息，开始新对话",
  });
  const sendButton = composer.getByRole("button", { name: "发送消息" });

  await draftEditor.fill("multi-step-usage");
  await expect(sendButton).toBeEnabled();
  await sendButton.click();
  await expect(page).toHaveURL(/\/c\/[1-9][0-9]*$/u);
  const conversationId = conversationIdFrom(page);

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

  // Step 1 tool-call usage is already visible live before Step 2 finishes.
  await expect(page.getByTestId("turn-token-usage")).toHaveCount(1);
  await expect(page.getByTestId("turn-token-usage").first()).toHaveText(
    "Tokens: 120（输入 100 · 输出 20）",
  );
  await expect(page.getByTestId("conversation-token-usage")).toHaveText(
    "总计 120 tokens（输入 100 · 输出 20）",
  );

  const released = await request.post("/_test/e2e/release");
  expect(released.ok()).toBe(true);

  await expect(
    page.getByText("Turn 1 complete: step two done.", { exact: false }),
  ).toBeVisible();
  await expect(page.getByTestId("turn-token-usage").first()).toHaveText(
    "Tokens: 300（输入 250 · 输出 50）",
  );
  await expect(page.getByTestId("conversation-token-usage")).toHaveText(
    "总计 300 tokens（输入 250 · 输出 50）",
  );
  await expect(page.getByTestId("status-banner")).toHaveCount(0);

  // Immediately send Turn 2 back-to-back without reload once composer unlocks.
  const replyEditor = composer.getByRole("textbox", {
    name: "给 Pilot 发送消息",
  });
  await expect(replyEditor).toBeVisible();
  await replyEditor.fill("turn-two-usage");
  await expect(sendButton).toBeEnabled();
  await sendButton.click();

  await expect(
    page.getByText("Turn 2 immediate reply.", { exact: false }),
  ).toBeVisible();
  await expect(page.getByTestId("status-banner")).toHaveCount(0);
  await expect(page.getByTestId("agent-loop")).toHaveCount(2);
  await expect(page.getByTestId("turn-token-usage")).toHaveCount(2);
  await expect(page.getByTestId("turn-token-usage").nth(0)).toHaveText(
    "Tokens: 300（输入 250 · 输出 50）",
  );
  await expect(page.getByTestId("turn-token-usage").nth(1)).toHaveText(
    "Tokens: 120（输入 80 · 输出 40）",
  );
  await expect(page.getByTestId("conversation-token-usage")).toHaveText(
    "总计 420 tokens（输入 330 · 输出 90）",
  );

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
  expect(turns.total_usage).toEqual({
    input_tokens: 330,
    output_tokens: 90,
    total_tokens: 420,
  });

  await page.reload();
  await expect(
    page.getByText("Turn 1 complete: step two done.", { exact: false }),
  ).toBeVisible();
  await expect(
    page.getByText("Turn 2 immediate reply.", { exact: false }),
  ).toBeVisible();
  await expect(page.getByTestId("agent-loop")).toHaveCount(2);
  await expect(page.getByTestId("turn-token-usage")).toHaveCount(2);
  await expect(page.getByTestId("turn-token-usage").nth(0)).toHaveText(
    "Tokens: 300（输入 250 · 输出 50）",
  );
  await expect(page.getByTestId("turn-token-usage").nth(1)).toHaveText(
    "Tokens: 120（输入 80 · 输出 40）",
  );
  await expect(page.getByTestId("conversation-token-usage")).toHaveText(
    "总计 420 tokens（输入 330 · 输出 90）",
  );
  await expect(page.getByTestId("status-banner")).toHaveCount(0);
});

test("failed turn unlocks composer without manual reload and next turn succeeds", async ({
  page,
}) => {
  await page.goto("/");
  await registerAccount(page);
  const request = page.context().request;
  await expect(page.getByTestId("desktop-layout")).toBeVisible();

  const composer = page.getByTestId("composer");
  const draftEditor = composer.getByRole("textbox", {
    name: "输入消息，开始新对话",
  });
  const sendButton = composer.getByRole("button", { name: "发送消息" });

  await draftEditor.fill("trigger-failure");
  await expect(sendButton).toBeEnabled();
  await sendButton.click();
  await expect(page).toHaveURL(/\/c\/[1-9][0-9]*$/u);
  const conversationId = conversationIdFrom(page);

  const banner = page.getByTestId("status-banner");
  await expect(banner).toBeVisible();
  await expect(banner).toContainText("回复失败");

  // Composer must unlock automatically without reloading the page.
  const replyEditor = composer.getByRole("textbox", {
    name: "给 Pilot 发送消息",
  });
  await expect(replyEditor).toBeVisible();
  await replyEditor.fill("turn-after-failure");
  await expect(sendButton).toBeEnabled();
  await sendButton.click();

  await expect(
    page.getByText("Recovered successfully.", { exact: false }),
  ).toBeVisible();
  await expect(page.getByTestId("status-banner")).toHaveCount(0);
  await expect(page.getByTestId("turn-token-usage")).toHaveCount(1);
  await expect(page.getByTestId("turn-token-usage").first()).toHaveText(
    "Tokens: 60（输入 45 · 输出 15）",
  );
  await expect(page.getByTestId("conversation-token-usage")).toHaveText(
    "总计 60 tokens（输入 45 · 输出 15）",
  );

  await expect
    .poll(async () => readConversationAgentStatus(request, conversationId))
    .toBe("idle");

  const turns = await readTurns(request, conversationId);
  expect(turns.items).toHaveLength(2);
  expect(turns.items.map((item) => item.turn_status)).toEqual([
    "failed",
    "completed",
  ]);
  expect(turns.items.map((item) => item.usage)).toEqual([
    null,
    { input_tokens: 45, output_tokens: 15, total_tokens: 60 },
  ]);
  expect(turns.total_usage).toEqual({
    input_tokens: 45,
    output_tokens: 15,
    total_tokens: 60,
  });

  await page.reload();
  await expect(
    page.getByText("Recovered successfully.", { exact: false }),
  ).toBeVisible();
  await expect(page.getByTestId("turn-token-usage")).toHaveCount(1);
  await expect(page.getByTestId("turn-token-usage").first()).toHaveText(
    "Tokens: 60（输入 45 · 输出 15）",
  );
  await expect(page.getByTestId("conversation-token-usage")).toHaveText(
    "总计 60 tokens（输入 45 · 输出 15）",
  );
  await expect(page.getByTestId("status-banner")).toHaveCount(0);
});

test("null-usage turn hides turn and conversation token usage before and after reload", async ({
  page,
}) => {
  await page.goto("/");
  await registerAccount(page);
  const request = page.context().request;
  await expect(page.getByTestId("desktop-layout")).toBeVisible();

  const composer = page.getByTestId("composer");
  const draftEditor = composer.getByRole("textbox", {
    name: "输入消息，开始新对话",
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
  expect(turns.total_usage).toBeNull();

  await page.reload();
  await expect(
    page.getByText("Reply without usage metadata.", { exact: false }),
  ).toBeVisible();
  await expect(page.getByTestId("agent-loop")).toHaveCount(1);
  await expect(page.getByTestId("turn-token-usage")).toHaveCount(0);
  await expect(page.getByTestId("conversation-token-usage")).toHaveCount(0);
});

async function resetScenario(request: APIRequestContext): Promise<void> {
  const response = await request.post("/_test/e2e/reset");
  expect(response.ok()).toBe(true);
}

async function registerAccount(page: Page): Promise<void> {
  const email = `fix-phase1-${crypto.randomUUID()}@example.com`;
  const password = `Pilot-${crypto.randomUUID()}-credential`;
  await expect(page).toHaveURL(/\/login(?:\?|$)/u);
  await page.getByRole("link", { name: "创建账号" }).click();
  await page.getByLabel("显示名称").fill("Fix Phase1 User");
  await page.getByLabel("邮箱").fill(email);
  await page.getByLabel("密码").fill(password);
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
    total_usage: readNullableUsage(value.total_usage),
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
