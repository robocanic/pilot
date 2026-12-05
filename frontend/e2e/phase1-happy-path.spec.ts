import { expect, test, type APIRequestContext, type Page } from "@playwright/test";

type ScenarioStatus = Readonly<{
  final_chunk_paused: boolean;
  final_chunk_released: boolean;
  tool_completed: boolean;
  tool_call_count: number;
  model_call_count: number;
}>;

type StepMessageItem = Readonly<{
  turn_id: string;
  role: "assistant" | "tool";
  content: string | null;
  tool_call_id: string | null;
}>;

type TurnList = Readonly<{
  items: readonly Readonly<{
    id: string;
    turn_status: string;
    user_message: Readonly<{ content: string }>;
    final_message: Readonly<{ content: string | null }> | null;
  }>[];
}>;

test.beforeEach(async ({ request }) => {
  const response = await request.post("/_test/e2e/reset");
  expect(response.ok()).toBe(true);
});

test("refresh resumes the tool loop via per-turn SSE after=0-0 without sessionStorage and converges to PostgreSQL facts", async ({
  page,
}) => {
  await page.goto("/");
  await registerAccount(page);
  const request = page.context().request;
  await expect(page.getByTestId("desktop-layout")).toBeVisible();
  await page.getByTestId("new-conversation").click();
  await expect(page).toHaveURL(/\/$/u);

  const postConversationRequests: string[] = [];
  page.on("request", (req) => {
    const url = new URL(req.url());
    if (req.method() === "POST" && url.pathname === "/api/v1/conversations") {
      postConversationRequests.push(url.pathname);
    }
  });

  const composer = page.getByTestId("composer");
  const editor = composer.getByRole("textbox", {
    name: "输入经营问题，开始新对话",
  });
  const sendButton = composer.getByRole("button", { name: "发送消息" });
  await expect(sendButton).toBeVisible();
  await editor.fill("Use the browser tool");
  await expect(sendButton).toBeEnabled();
  await sendButton.click();
  await expect(page).toHaveURL(/\/c\/[1-9][0-9]*$/u);
  const conversationId = conversationIdFrom(page);
  expect(postConversationRequests).toHaveLength(1);

  const toolCard = page.getByTestId("tool-card");
  await expect(toolCard).toBeVisible();
  await expect(toolCard).toContainText("已完成");
  await expect(page.getByTestId("agent-loop")).toHaveCount(1);
  const toolGroupToggle = page.getByRole("button", { name: "已执行 1 个步骤" });
  await expect(toolGroupToggle).toBeVisible();
  await page.setViewportSize({ width: 390, height: 844 });
  await toolGroupToggle.click();
  await toolCard.getByText("查看详情", { exact: true }).click();
  const layout = await page.evaluate(() => {
    const messageList = document.querySelector<HTMLElement>(".message-list");
    const card = document.querySelector<HTMLElement>(".tool-card");
    const result = document.querySelector<HTMLElement>(
      ".tool-card__section:last-of-type pre",
    );
    if (messageList === null || card === null || result === null) {
      throw new Error("Expected the expanded Tool card layout");
    }
    return {
      messageListClientWidth: messageList.clientWidth,
      messageListScrollWidth: messageList.scrollWidth,
      cardClientWidth: card.clientWidth,
      cardScrollWidth: card.scrollWidth,
      resultClientWidth: result.clientWidth,
      resultScrollWidth: result.scrollWidth,
    };
  });
  expect(layout.messageListScrollWidth).toBeLessThanOrEqual(
    layout.messageListClientWidth,
  );
  expect(layout.cardScrollWidth).toBeLessThanOrEqual(layout.cardClientWidth);
  expect(layout.resultScrollWidth).toBeLessThanOrEqual(layout.resultClientWidth);
  await expect(page.getByText("Final answer", { exact: false })).toBeVisible();
  await expect(
    page.locator(".app-markdown--streaming > .x-md-renderer"),
  ).toBeVisible();
  await expect(page.locator(".x-md-animated-word").first()).toBeVisible();
  await expect
    .poll(async () => readScenarioStatus(request))
    .toMatchObject({
      final_chunk_paused: true,
      tool_completed: true,
      tool_call_count: 1,
      model_call_count: 2,
    });

  // Zero sessionStorage streaming snapshots in F8.
  expect(await streamSnapshotKeys(page)).toEqual([]);

  const turnsBeforeReload = await readTurns(request, conversationId);
  const turnId = turnsBeforeReload.items[0]?.id;
  expect(turnId).toBeDefined();

  const resumedRequest = page.waitForRequest((candidate) => {
    const url = new URL(candidate.url());
    return (
      url.pathname === `/api/v1/conversations/${conversationId}/turns/${turnId}/events` &&
      url.searchParams.get("after") === "0-0"
    );
  });
  await page.reload();
  await resumedRequest;
  await expect(page.getByText("Final answer", { exact: false })).toBeVisible();
  await expect(page.getByTestId("agent-loop")).toHaveCount(1);
  await expect(page.getByTestId("tool-card")).toHaveCount(1);

  const turnsRequestsAfterRelease: string[] = [];
  page.on("request", (req) => {
    const url = new URL(req.url());
    if (
      req.method() === "GET" &&
      (url.pathname === `/api/v1/conversations/${conversationId}/turns` ||
        url.pathname === `/api/v1/conversations/${conversationId}/messages`)
    ) {
      turnsRequestsAfterRelease.push(url.pathname);
    }
  });

  const released = await request.post("/_test/e2e/release");
  expect(released.ok()).toBe(true);
  await expect(page.getByText("Final answer after refresh.", { exact: false })).toBeVisible();
  await expect
    .poll(async () => {
      const response = await request.get(`/api/v1/conversations/${conversationId}`);
      expect(response.ok()).toBe(true);
      const value: unknown = await response.json();
      return readAgentStatus(value);
    })
    .toBe("idle");

  // Completing a turn settles in-place with zero full-conversation reload requests.
  expect(turnsRequestsAfterRelease).toEqual([]);

  const status = await readScenarioStatus(request);
  expect(status).toMatchObject({
    final_chunk_paused: true,
    final_chunk_released: true,
    tool_completed: true,
    tool_call_count: 1,
    model_call_count: 2,
  });

  const stepMessages = await readStepMessages(request, conversationId, turnId!);
  expect(stepMessages.map((message) => message.role)).toEqual([
    "assistant",
    "tool",
    "assistant",
  ]);
  expect(stepMessages[1]?.tool_call_id).toBe("call-e2e-echo");

  const replay = await request.get(
    `/api/v1/conversations/${conversationId}/turns/${turnId}/events?after=0-0`,
  );
  expect(replay.ok()).toBe(true);
  const replayBody = await replay.text();
  expect(replayBody.match(/data: \[DONE\]/gu)).toHaveLength(1);
  expect(replayBody).not.toContain("provider_state");
  expect(replayBody).not.toContain("request_message_id");

  await page.reload();
  await expect(page.getByTestId("message")).toHaveCount(1);
  await expect(page.getByTestId("agent-loop")).toHaveCount(1);
  await expect(page.getByTestId("tool-card")).toHaveCount(1);
  await expect(page.getByText("Final answer after refresh.", { exact: false })).toBeVisible();
  expect(await streamSnapshotKeys(page)).toEqual([]);
});

async function registerAccount(page: Page): Promise<void> {
  const email = `phase1-${crypto.randomUUID()}@example.com`;
  const password = `Mera-${crypto.randomUUID()}-credential`;
  await expect(page).toHaveURL(/\/login(?:\?|$)/u);
  await page.getByRole("link", { name: "创建账号" }).click();
  await page.getByLabel("显示名称").fill("Playwright User");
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

async function readScenarioStatus(request: APIRequestContext): Promise<ScenarioStatus> {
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

async function streamSnapshotKeys(page: Page): Promise<readonly string[]> {
  return page.evaluate(() =>
    Object.keys(window.sessionStorage).filter((candidate) =>
      candidate.startsWith("mera:stream:"),
    ),
  );
}

async function readTurns(
  request: APIRequestContext,
  conversationId: string,
): Promise<TurnList> {
  const response = await request.get(`/api/v1/conversations/${conversationId}/turns`);
  expect(response.ok()).toBe(true);
  const value: unknown = await response.json();
  if (!isRecord(value) || !Array.isArray(value.items)) {
    throw new Error("The Turns API response is invalid.");
  }
  return {
    items: value.items.map((item) => {
      if (
        !isRecord(item) ||
        typeof item.id !== "string" ||
        typeof item.turn_status !== "string" ||
        !isRecord(item.user_message) ||
        typeof item.user_message.content !== "string"
      ) {
        throw new Error("The Turns API returned an invalid item.");
      }
      const finalMsg =
        item.final_message === null
          ? null
          : isRecord(item.final_message) &&
              (item.final_message.content === null ||
                typeof item.final_message.content === "string")
            ? { content: item.final_message.content }
            : (() => {
                throw new Error("Invalid final_message.");
              })();
      return {
        id: item.id,
        turn_status: item.turn_status,
        user_message: { content: item.user_message.content },
        final_message: finalMsg,
      };
    }),
  };
}

async function readStepMessages(
  request: APIRequestContext,
  conversationId: string,
  turnId: string,
): Promise<readonly StepMessageItem[]> {
  const response = await request.get(
    `/api/v1/conversations/${conversationId}/messages?turn_id=${encodeURIComponent(turnId)}`,
  );
  expect(response.ok()).toBe(true);
  const body = await response.text();
  expect(body).not.toContain("provider_state");
  const value: unknown = JSON.parse(body);
  if (!isRecord(value) || !Array.isArray(value.items)) {
    throw new Error("The Message API response is invalid.");
  }
  return value.items.map((item) => {
    if (!isRecord(item) || typeof item.turn_id !== "string") {
      throw new Error("The Message API returned an invalid step item.");
    }
    const role = item.role;
    if (role !== "assistant" && role !== "tool") {
      throw new Error("The Message API returned an invalid step role.");
    }
    const content = item.content;
    const toolCallId = item.tool_call_id;
    if (content !== null && typeof content !== "string") {
      throw new Error("The Message API returned invalid content.");
    }
    if (toolCallId !== null && typeof toolCallId !== "string") {
      throw new Error("The Message API returned invalid tool_call_id.");
    }
    return {
      turn_id: item.turn_id,
      role,
      content,
      tool_call_id: toolCallId,
    };
  });
}

function readAgentStatus(value: unknown): string {
  if (!isRecord(value) || typeof value.agent_status !== "string") {
    throw new Error("The Conversation API response has no agent_status.");
  }
  return value.agent_status;
}

function readBoolean(record: Readonly<Record<string, unknown>>, key: string): boolean {
  const value = record[key];
  if (typeof value !== "boolean") {
    throw new Error(`Expected ${key} to be a boolean.`);
  }
  return value;
}

function readNumber(record: Readonly<Record<string, unknown>>, key: string): number {
  const value = record[key];
  if (typeof value !== "number") {
    throw new Error(`Expected ${key} to be a number.`);
  }
  return value;
}

function isRecord(value: unknown): value is Readonly<Record<string, unknown>> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}
