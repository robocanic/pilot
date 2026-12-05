import {
  expect,
  request as playwrightRequest,
  test,
  type APIRequestContext,
  type Page,
} from "@playwright/test";

type Account = Readonly<{
  email: string;
  password: string;
}>;

test("register, refresh, logout, protected redirect, and login preserve user data", async ({
  page,
  baseURL,
}) => {
  const account = newAccount("primary");
  await page.goto("/c/999?view=latest");
  await expect(page).toHaveURL(/\/login\?redirect=/u);
  await page.getByRole("link", { name: "创建账号" }).click();
  await registerThroughUi(page, account, "Primary User");
  await expect(page).toHaveURL((url) =>
    url.pathname === "/c/999" && url.search === "?view=latest"
  );
  await expect(page.getByTestId("desktop-layout")).toBeVisible();

  const bootstrap = await browserBootstrap(page);
  const conversationId = await browserCreateConversation(
    page,
    bootstrap.csrfToken,
    "Persistent conversation",
  );
  await page.goto(`/c/${conversationId}`);
  await expect(
    page.getByRole("heading", { name: "Persistent conversation" }),
  ).toBeVisible();
  await page.reload();
  await expect(page.getByTestId("desktop-layout")).toBeVisible();

  const cookies = await page.context().cookies();
  const sessionCookie = cookies.find((cookie) => cookie.name === "mera_session");
  expect(sessionCookie).toMatchObject({
    httpOnly: true,
    sameSite: "Strict",
    secure: false,
    path: "/",
  });
  const storedKeys = await page.evaluate(() => [
    ...Object.keys(window.localStorage),
    ...Object.keys(window.sessionStorage).filter((key) =>
      key.includes("auth"),
    ),
  ]);
  expect(storedKeys).toEqual([]);

  await page.getByLabel(/账号菜单/u).click();
  await page.getByRole("menuitem", { name: "退出登录" }).click();
  await expect(page).toHaveURL(/\/login$/u);
  expect(
    (await page.context().cookies()).some(
      (cookie) => cookie.name === "mera_session",
    ),
  ).toBe(false);

  await page.goto(`/c/${conversationId}`);
  await expect(page).toHaveURL(/\/login\?redirect=/u);
  await loginThroughUi(page, account);
  await expect(page).toHaveURL((url) =>
    url.pathname === `/c/${conversationId}` && url.search === ""
  );
  await expect(
    page.getByRole("heading", { name: "Persistent conversation" }),
  ).toBeVisible();

  const revoke = await page.context().request.post("/_test/e2e/revoke-sessions");
  expect(revoke.status()).toBe(204);
  await page.reload();
  await expect(page).toHaveURL(/\/login\?redirect=/u);

  if (baseURL === undefined) {
    throw new Error("Playwright baseURL is required.");
  }
  await verifyApiIsolation(baseURL, conversationId);
});

test("same-origin and CSRF failures do not create data", async ({ baseURL }) => {
  if (baseURL === undefined) {
    throw new Error("Playwright baseURL is required.");
  }
  const noOrigin = await playwrightRequest.newContext({ baseURL });
  const denied = await noOrigin.post("/api/v1/auth/register", {
    data: {
      email: newAccount("origin").email,
      display_name: "Origin Test",
      password: newAccount("origin-password").password,
    },
  });
  expect(denied.status()).toBe(403);
  await noOrigin.dispose();

  const account = newAccount("csrf");
  const context = await authenticatedApiContext(baseURL, account);
  const missing = await context.api.post("/api/v1/conversations", { data: {} });
  const wrong = await context.api.post("/api/v1/conversations", {
    data: {},
    headers: { "X-CSRF-Token": "B".repeat(43) },
  });
  expect(missing.status()).toBe(403);
  expect(wrong.status()).toBe(403);
  const list = await context.api.get("/api/v1/conversations");
  expect(readItems(await list.json())).toHaveLength(0);
  await context.api.dispose();
});

test("login form blocks invalid client submission and unknown routes enforce auth and 404", async ({
  page,
}) => {
  await page.goto("/unknown/path");
  await expect(page).toHaveURL(/\/login\?redirect=/u);

  let loginRequests = 0;
  page.on("request", (req) => {
    if (req.method() === "POST" && new URL(req.url()).pathname === "/api/v1/auth/login") {
      loginRequests += 1;
    }
  });

  await page.getByRole("button", { name: "登录" }).click();
  await expect(page.getByText("请输入邮箱地址。")).toBeVisible();
  await expect(page.getByText("请输入密码。")).toBeVisible();
  expect(loginRequests).toBe(0);

  await page.getByRole("link", { name: "创建账号" }).click();
  const account = newAccount("notfound");
  await registerThroughUi(page, account, "Route Guard User");
  await expect(page).toHaveURL(/\/unknown\/path$/u);
  await expect(page.getByTestId("not-found-page")).toBeVisible();
  await expect(page.getByRole("heading", { name: "页面不存在" })).toBeVisible();

  await page.goto("/c/abc");
  await expect(page.getByTestId("not-found-page")).toBeVisible();
  await page.getByRole("button", { name: "返回首页" }).click();
  await expect(page).toHaveURL(/\/$/u);
  await expect(page.getByTestId("desktop-layout")).toBeVisible();
});

async function registerThroughUi(
  page: Page,
  account: Account,
  displayName: string,
): Promise<void> {
  await page.getByLabel("显示名称").fill(displayName);
  await page.getByLabel("邮箱").fill(account.email);
  await page.getByLabel("密码", { exact: true }).fill(account.password);
  await page.getByRole("button", { name: "创建账号" }).click();
}

async function loginThroughUi(page: Page, account: Account): Promise<void> {
  await page.getByLabel("邮箱").fill(account.email);
  await page.getByLabel("密码", { exact: true }).fill(account.password);
  await page.getByRole("button", { name: "登录" }).click();
}

async function browserBootstrap(
  page: Page,
): Promise<Readonly<{ csrfToken: string }>> {
  const value: unknown = await page.evaluate(async () => {
    const response = await fetch("/api/v1/bootstrap");
    return await response.json() as unknown;
  });
  if (!isRecord(value) || typeof value.csrf_token !== "string") {
    throw new Error("Bootstrap contract is invalid.");
  }
  return { csrfToken: value.csrf_token };
}

async function browserCreateConversation(
  page: Page,
  csrfToken: string,
  title: string,
): Promise<string> {
  const value: unknown = await page.evaluate(async ({ token, valueTitle }) => {
    const response = await fetch("/api/v1/conversations", {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-CSRF-Token": token,
      },
      body: JSON.stringify({
        title: valueTitle,
        content: "no-usage",
        client_message_id: crypto.randomUUID(),
      }),
    });
    return await response.json() as unknown;
  }, {
    token: csrfToken,
    valueTitle: title,
  });
  if (
    !isRecord(value) ||
    !isRecord(value.conversation) ||
    typeof value.conversation.id !== "string"
  ) {
    throw new Error("Conversation submission response is invalid.");
  }
  return value.conversation.id;
}

async function verifyApiIsolation(
  baseURL: string,
  firstConversationId: string,
): Promise<void> {
  const second = await authenticatedApiContext(baseURL, newAccount("secondary"));
  const own = await second.api.post("/api/v1/conversations", {
    data: {
      title: "Second user",
      content: "no-usage",
      client_message_id: crypto.randomUUID(),
    },
    headers: { "X-CSRF-Token": second.csrfToken },
  });
  expect(own.status()).toBe(202);
  const hidden = await second.api.get(
    `/api/v1/conversations/${firstConversationId}`,
  );
  expect(hidden.status()).toBe(404);
  await second.api.dispose();
}

async function authenticatedApiContext(
  baseURL: string,
  account: Account,
): Promise<Readonly<{ api: APIRequestContext; csrfToken: string }>> {
  const api = await playwrightRequest.newContext({
    baseURL,
    extraHTTPHeaders: { Origin: baseURL },
  });
  const response = await api.post("/api/v1/auth/register", {
    data: {
      email: account.email,
      display_name: "API User",
      password: account.password,
    },
  });
  expect(response.status()).toBe(201);
  const value: unknown = await response.json();
  if (!isRecord(value) || typeof value.csrf_token !== "string") {
    throw new Error("Authentication response is invalid.");
  }
  return { api, csrfToken: value.csrf_token };
}

function readItems(value: unknown): readonly unknown[] {
  if (!isRecord(value) || !Array.isArray(value.items)) {
    throw new Error("Conversation list response is invalid.");
  }
  return value.items;
}

function newAccount(label: string): Account {
  const unique = crypto.randomUUID();
  return {
    email: `${label}-${unique}@example.com`,
    password: `Mera-${unique.slice(0, 16)}`,
  };
}

function isRecord(value: unknown): value is Readonly<Record<string, unknown>> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}
