# Plan 14：Agent Loop 分组与打字渲染

## 状态与边界

- **状态**：Completed（2026-08-16）
- **前置**：P09 前端 Streaming 与 P10 Vue 对话 UI 已完成。
- **冻结输入**：Phase 1 SPEC 0.6、`docs/contracts/phase1/decisions.md`、已有 HTTP/SSE schema。
- **修改范围**：`frontend/package.json`、`frontend/pnpm-lock.yaml`、`frontend/src/components/**`、`frontend/src/views/**`、`frontend/src/styles/**`、`frontend/tests/ui/**`、必要 E2E 断言和本 Plan 交接。

## 目标

- user Message 保持独立气泡。
- 按 `request_message_id` 将一次 Agent Loop 中的 assistant 正文、Tool Call 和 Tool Result 收敛为一个连续 麦芽（Mera） 回复组。
- 同组连续 Tool 轨迹用可折叠步骤组展示，保留状态与详情。
- 对实时 assistant 正文使用 Element-Plus-X v2 推荐的 `x-markdown-vue` `enable-animate` 渲染，历史正文不重放动画。

## 实施约束

- 分组是纯前端派生视图，不新增 Run/Execution 业务实体。
- 已持久化项必须保持 `sequence_no` 顺序；临时项必须使用当前 Stream State 的 `requestMessageId`。
- Tool 去重仍以真实 `tool_call_id` 为准，chunk 与 `agent.tool.*` 不得渲染两份。
- 组件不解析 SSE，不修改 snapshot schema，不引入组件库请求 Hook。
- 新渲染器只用于动画中的 assistant Markdown；已有历史 Markdown 安全层继续保留。
- 长参数、长结果和移动端不得产生页面横向滚动。

## 交付物

1. 包含 user 气泡与 Agent Loop 组的稳定展示模型。
2. 单个 麦芽（Mera） 回复组组件和可折叠 Tool 步骤组。
3. `MarkdownRenderer` 打字动画适配，仅对 streaming 内容启用。
4. 分组、顺序、去重、状态、打字适配和宽度的自动化回归。

## 验证

```text
pnpm --dir frontend test:unit -- tests/ui
pnpm --dir frontend typecheck
pnpm --dir frontend test
pnpm --dir frontend build
```

E2E 环境可用时，还应验证真实流式内容、Tool 步骤折叠和移动端无横向溢出。

## 交接

完成后记录实际修改、依赖选择、测试命令与结果，并将状态更新为 Completed。

## 实施结果

- `message-list-model` 现输出独立 user 项与按 `request_message_id` 分组的 `agent-loop`
  项；当前 Stream State 的 `requestMessageId` 显式传入展示模型，临时 Completion 与
  Tool 状态会进入正确的本轮回复。
- 新增 `AppAgentLoop` 和 `AppToolStepGroup`：一轮内的 assistant 正文与 Tool 步骤连续展示，
  连续 Tool 以默认展开、可折叠的步骤组呈现，原 Tool 状态和参数/结果详情保留。
- 新增 `x-markdown-vue@0.0.202`。由于 `vue-element-plus-x@2.0.3` 已移除内置
  Typewriter，按 v2 官方方案在 `Bubble` wrapper 内对实时正文启用
  `MarkdownRenderer.enableAnimate`；渲染器仅在浏览器挂载后异步载入，保持 Node SSR 组件测试兼容。
- 实时 Markdown 同时设置 `allowHtml=false` 和 `sanitize=true`，只额外允许固定
  `span.x-md-animated-word` 以保留打字动画；外链继续添加
  `target="_blank"` 与 `rel="noopener noreferrer"`。历史正文继续使用已有
  `markdown-it + DOMPurify` 安全层，不重放动画。
- 样式将 麦芽（Mera） Loop 改为无独立卡片边框的连续回复面，Tool 改为紧凑步骤行；
  保留长内容宽度约束，并在 `prefers-reduced-motion` 下禁用动画。

### 实际验证

```text
pnpm --dir frontend typecheck
# passed

pnpm --dir frontend test:unit -- tests/ui
# 19 files passed; 71 tests passed

pnpm --dir frontend test
# 19 files passed; 71 tests passed

pnpm --dir frontend build
# passed; 1765 modules transformed

MERA_E2E_CHROME_EXECUTABLE="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" \
  pnpm --dir frontend exec playwright test \
  --config=e2e/playwright.config.ts e2e/phase1-happy-path.spec.ts
# 1 passed in 1.8s
```

生产构建仍有已知的大 chunk 非阻断警告；`x-markdown-vue` 自带 CSS 中的
`:deep(svg)` 还会触发 Lightning CSS 的第三方样式警告，不影响构建成功或本次使用的
Markdown/Tool 路径。E2E 已验证实时渲染器与动画 class、单一 Loop 分组、Tool
去重、刷新续接、最终持久化收敛，以及 390px 视口下的长 Tool 结果无横向溢出。
