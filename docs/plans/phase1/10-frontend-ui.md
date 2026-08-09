# Plan 10：Vue 对话脚手架 UI

## 状态与边界

- **状态**：Completed
- **依赖**：
  - Vue 3、TypeScript、Vue Router、Pinia、Element Plus、Element-Plus-X、markdown-it、DOMPurify 和前端测试依赖已由前端基础/Plan 09 安装。
  - Plan 09 已完成 targeted tests，并冻结 Store 公共接口、Fake Stores 和前端依赖。
  - HTTP/SSE 共享 fixtures 已冻结。
- **可并行项**：
  - Store 接口冻结后，可与 Redis/SSE 后端和 Agent 实现并行。
  - 本 Plan 使用 P09 交付的 Fake Stores 开发；不得反向修改 P09 独占的 Store、Transport 或依赖文件。
- **独占路径**：
  - `frontend/src/components/**`
  - `frontend/src/views/**`
  - `frontend/src/router/**`
  - `frontend/src/styles/**`
  - `frontend/src/App.vue`
  - `frontend/src/main.ts`
  - `frontend/tests/ui/**`
- **只读路径**：
  - `frontend/src/api/**`
  - `frontend/src/stores/**`
  - `frontend/src/composables/**`
  - `docs/contracts/phase1/**`
  - 前端依赖与锁文件

## 目标

实现 Phase 1 可用的 Vue 对话界面：

- 左侧 Conversation 列表。
- 中间 Message 流和输入框。
- 桌面双栏布局，移动端左侧列表折叠为 Drawer。
- 展示 user、assistant、tool Message，以及临时流式 assistant 和 Tool 生命周期状态。
- 支持创建、切换、改名、软删除 Conversation。
- 展示 running、reconnecting、failed 状态，并正确控制 Composer。

Phase 1 不渲染空的右侧栏，不实现待办、产物、上传、登录或沙箱 UI。

## 输入与冻结契约

UI 只消费 Plan 09 冻结的 Store 接口，不解析原始 SSE：

- `sessionStore` 提供当前开发用户和前端配置。
- `conversationStore` 提供 Conversation 列表、当前项、分页和 CRUD actions。
- `messageStore` 提供当前 Conversation 的正式 Message。
- `conversationStreamStore` 提供：
  - streaming assistant 列表
  - Tool 展示状态
  - reconnecting/error/terminal 状态
  - send/connect/disconnect/recover actions
- 所有实体 ID 都是字符串，UI 不做数值运算。
- `agent_status` 至少按冻结 Schema处理 `idle/running/failed`。
- 正式 Message 与临时 streaming Message 是不同来源；UI 可以合并展示，但不得回写或伪造正式 Message。
- 共享 fixtures 仅用于 Fake Store/组件场景，不由组件直接读取和解析 SSE。
- 路由冻结为：
  - `/`：新对话或最近对话。
  - `/c/:conversationId`：指定对话。
- 组件库隔离层至少包含：
  - `AppMessageBubble`
  - `AppMessageList`
  - `AppChatComposer`
  - `AppConversationItem`
  - `AppToolCallCard`
  - `AppMarkdown`

若 Store 接口缺少 UI 所需状态，先向 Plan 09 提出最小接口需求；禁止在组件内直接访问 EventSource 或复制一份 Store。

## 明确交付物

1. 应用入口、路由和两栏应用壳。
2. Conversation 列表：
   - 加载与空状态。
   - 新建、切换、改名、软删除。
   - running Conversation 的可见状态。
3. Message 流：
   - user、assistant、tool 正式 Message。
   - 多个 Completion ID 对应的临时 assistant。
   - Tool Call 卡片的 started/completed/failed。
   - 自动滚动策略，且不强行抢走用户正在阅读的位置。
4. Composer：
   - 非空校验。
   - 发送后立即显示 Store 中的 user Message。
   - running、提交中和配额/冲突错误时的状态。
   - 失败后恢复可用。
5. Markdown 封装：
   - `markdown-it` 渲染。
   - DOMPurify 清理生成 HTML。
   - 外链安全属性。
6. 移动端 Conversation Drawer。
7. 组件测试和页面级测试。

## 实施步骤

1. **建立组件库隔离层**
   - 页面只能依赖 `App*` 包装组件。
   - Element-Plus-X 的 Bubble、Sender 等类型不得扩散进 Store 或 API。
2. **实现 Router 和应用壳**
   - `/` 根据 Store 状态展示空白新会话或跳转最近会话。
   - `/c/:conversationId` 加载 Conversation 和正式 Message，并按 running 状态恢复流。
   - 路由切换时通过 Store action 关闭旧 Conversation 连接。
3. **实现 Conversation 列表**
   - 使用字符串 ID 作为 key。
   - CRUD 成功后与路由同步。
   - 删除 running Conversation 的 `409` 显示可理解错误，不乐观移除。
4. **实现 Message List**
   - 用 Store 提供的排序/展示模型合并正式与临时项。
   - Tool Card 必须能区分执行中、成功和可恢复失败。
   - `finish_reason=tool_calls` 后继续保留当前 Loop 的运行态。
5. **实现 Composer**
   - 调用 Store send action，不直接 POST。
   - 防止同 Conversation 重复发送。
   - 新消息成功创建后清空输入；请求校验失败保留用户输入。
6. **实现 Markdown 安全层**
   - 默认不信任模型 HTML。
   - 通过 DOMPurify 清理。
   - 不执行脚本、事件属性或危险 URL。
7. **实现响应式布局**
   - 桌面左侧固定/可调宽度，中间自适应。
   - 移动端左侧变 Drawer。
   - Phase 1 不保留右侧空白栏。
8. **使用 Fake Stores 测试**
   - 通过共享 fixture 派生的最终 Store states 构造场景。
   - 不在组件测试中模拟 Redis 或真实网络。
9. **与真实 Store 做一次组件集成测试**
   - 使用 Plan 09 Fake EventSource 推进事件，验证 DOM 随 Store 更新。

## 禁止越界

- 不解析 SSE、维护 Cursor、写 sessionStorage 或实现 HTTP Client。
- 不直接调用全局 EventSource。
- 不修改 Store 内部状态机来迁就组件。
- 不把 Element-Plus-X 请求 Hook 当成后端协议。
- 不新增右侧待办/产物面板、Artifact、Sandbox、Permission、Memory 或登录界面。
- 不加入文件上传、图片/视频/文档预览。
- 不修改后端、Docker、FastAPI SPA fallback 或 Playwright 配置。
- 不直接渲染未清理的模型 HTML。
- 不修改共享 fixtures 或前端锁文件；依赖缺失时通过交接请求统一处理。

## 自动化验证

### Targeted

```powershell
pnpm --dir frontend test:unit -- tests/ui
pnpm --dir frontend typecheck
pnpm --dir frontend build
```

必须覆盖：

- `/` 和 `/c/:conversationId`。
- 创建、切换、改名、软删除 Conversation。
- 发送后立即展示 user Message。
- 正式与临时 assistant 的展示和替换。
- 多个 Completion ID 不互相覆盖。
- Tool Card 的 started/completed/failed。
- running 时禁止重复发送。
- reconnecting/failed 状态可见，失败后输入恢复。
- Markdown XSS 样本被清理。
- 移动端 Drawer 和桌面双栏的关键结构。
- 不存在右侧空占位栏。

### Full regression

```powershell
pnpm --dir frontend test
pnpm --dir frontend typecheck
pnpm --dir frontend build
```

不得要求真实 LLM、PostgreSQL 或 Redis 才能完成 UI targeted tests。

## 验收清单

- [x] 左侧 Conversation 列表和中间对话流可用。
- [x] 页面只依赖 Store 与 `App*` 包装组件。
- [x] 正式 Message、临时 assistant 和 Tool 状态展示关系明确。
- [x] running、reconnecting、failed 状态对用户可见。
- [x] Composer 不会触发同 Conversation 的并发 Agent Loop。
- [x] Markdown 输出经过 DOMPurify。
- [x] 桌面和移动端布局符合 Phase 1。
- [x] 无右侧栏、上传、Artifact、Sandbox 或登录功能。
- [x] targeted、typecheck 和 build 全部通过。
- [x] 未修改独占路径之外的业务文件。

## 交接说明

交接给打包/E2E Plan 时必须提供：

- 路由入口和应用启动方式。
- 用于 E2E 的稳定 `data-testid` 清单；只给关键交互和状态增加标识。
- Conversation、Composer、Message、Tool Card 的可观察状态说明。
- Targeted/full regression 命令和结果。
- 使用 Fake Stores 和 Plan 09 Fake EventSource 的示例。
- 任何 Store 接口缺口或组件库兼容问题。
- 不得把 UI 未完成项留给 P12 以“接线”名义实现。

## 实施结果与交接

> 完成日期：2026-07-26
> 结果：P10 targeted、完整前端回归、严格类型检查和生产构建均通过

### 路由与启动

- `frontend/src/main.ts` 创建 Vue 应用并安装 Pinia、Vue Router、Element Plus 与
  Element-Plus-X；应用入口为 `App.vue`。
- `createAppRouter()` 注册 `/` 与 `/c/:conversationId`。`/` 在初始化 Store 后跳转到
  最近 Conversation；没有历史时保留新会话空状态。
- `ConversationWorkspaceView` 只消费 P09 Store/Composable，并通过 `App*` wrapper
  呈现。路由切换和组件卸载都会关闭旧 Conversation 流。

### UI 行为

- 桌面使用左侧 Conversation 列表与中间消息流双栏；移动端通过 Element Plus Drawer
  显示同一 Conversation 导航，不存在右侧空栏。
- Conversation 支持创建、切换、内联改名、软删除和分页加载。删除运行中的
  Conversation 保留原列表项并显示服务端可理解错误。
- 正式 user/assistant/tool Message 与按 Completion ID 分组的临时 assistant 分开消费；
  Tool trace 按 assistant `tool_calls` 声明顺序合并，并以 `tool_call_id` 将正式结果和实时状态
  收敛为单张卡片；实时状态覆盖同一调用的正式状态。`content=null` 的纯 Tool Call
  assistant 不生成空消息气泡，有实际正文时仍保留 assistant 气泡。
- Tool 卡片显示 requested、running、completed、failed 文本状态。刷新后仅将精确匹配
  `{"error":{"code":"…","message":"…"}}` 的正式 Tool 内容恢复为失败，其余业务输出按成功展示。
- Composer 通过 `useConversationStreaming().send()` 提交，空值和最大长度在 UI
  边界校验；成功后清空，失败时保留草稿；running/提交中禁止重复发送。
- `AppMarkdown` 使用 `markdown-it`（关闭模型原始 HTML）渲染，再由 DOMPurify 清理；
  外链统一增加 `target="_blank"` 与 `rel="noopener noreferrer"`。
- 自动滚动只在用户仍处于列表底部附近时跟随，不抢走向上阅读时的位置；流式正文不放入
  `aria-live`。

### E2E 稳定标识

- `desktop-layout`
- `mobile-menu`
- `mobile-drawer`
- `sidebar`
- `new-conversation`
- `conversation-item`
- `status-banner`
- `message-list`
- `message`
- `tool-card`
- `composer`

### 测试与 Fake 使用

- `frontend/tests/ui/workspace.test.ts` 使用 P09 `createFakeStoreHarness()` 验证 CRUD、
  运行中删除、发送后正式 user Message 立即进入 Store、失败后输入恢复，以及快速 A→B
  路由切换时旧请求不能覆盖最终 B 状态且旧流会断开。
- `frontend/tests/ui/rendering.test.ts` 使用 P09 `FakeEventSourceFactory` 和共享 fixture
  派生事件，推进多个 Completion ID 及 Tool completed/failed 状态并验证 SSR DOM；另验证
  persisted + live Tool trace 的顺序、去重和刷新失败恢复。
- `frontend/tests/ui/component-interactions.test.ts` 用 Vue custom renderer 挂载真实 SFC
  `setup`，覆盖 Composer 输入与 Enter 提交（成功清空、失败保留）、ConversationItem
  键盘改名/删除、移动 Drawer model 和不抢阅读位置的自动滚动。
- Markdown、Router 和 Tool trace 纯模型均有独立测试；测试不访问真实 LLM、PostgreSQL、
  Redis 或网络。

### 实际验证

```text
pnpm --dir frontend test:unit -- tests/ui
# 12 test files passed; 46 tests passed（包含 P09 回归）

pnpm --dir frontend test
# 12 test files passed; 46 tests passed

pnpm --dir frontend typecheck
# vue-tsc app + tsc tests + tsc node configs passed

pnpm --dir frontend build
# Vite production build passed; 1737 modules transformed
```

构建仅报告单个前端 chunk 超过 500 kB 的非阻断提示。P10 未修改 P09 Store、Transport、
共享 fixture、依赖或锁文件，也未修改后端。P09 的 Vitest 配置需要加载已安装的
`@vitejs/plugin-vue` 才能编译组件测试；该最小前置修正由 P09 所有者处理，不属于 P10
提交。当前无 Store 接口缺口或组件库兼容 blocker。Vite `/api` 开发代理和生产 SPA
装配仍由 P12 按既定边界完成。
