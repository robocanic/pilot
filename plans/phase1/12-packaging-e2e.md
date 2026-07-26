# Plan 12：SPA 接线、单镜像打包与 Playwright 验收

## 状态与边界

- **状态**：Completed
- **依赖**：
  - 后端 System、Conversation、Message、SSE Router 均已通过各自 targeted tests。
  - Agent Runner、Fake Streaming `BaseChatModel`、Fake LangChain Tool 和测试专用暂停门闩已交付。
  - Plan 09、Plan 10 已通过前端 tests、typecheck 和 build。
  - PostgreSQL migration、开发用户初始化和 Redis 配置已经可运行。
- **可并行项**：
  - Dockerfile、SPA fallback 路由矩阵测试和 Playwright 用例骨架可以并行准备。
  - 最终接线和端到端验收必须在所有上游 Plan 完成后串行执行。
- **独占路径**：
  - `Dockerfile`
  - `.dockerignore`
  - `compose.yaml`
  - `frontend/vite.config.*`
  - `frontend/e2e/**`
  - `backend/app/web/**`
  - `backend/tests/e2e_support/**`
  - `backend/tests/integration/test_spa_routing*.py`
  - 最终接线期间可独占修改 `backend/app/main.py` 和 API 总 Router；只允许 include router、依赖注入和 SPA/static 路由顺序调整。
- **只读路径**：
  - 所有领域 Service、Repository、Agent、Provider、Tool、前端 Store、组件和共享 fixtures。

## 目标

完成 Phase 1 的最终接线和交付形态：

- 开发环境由 Vite 提供 HMR，并把 `/api` 代理到 FastAPI。
- 生产使用多阶段 Dockerfile 构建 Vue SPA 和 Python 后端。
- 最终只有一个应用镜像，由 FastAPI 提供静态资源与 SPA fallback。
- 所有 `/api/*` 保持 JSON API，绝不回退 `index.html`。
- Uvicorn 单进程、单 worker。
- 通过 Playwright 使用可控 Fake Model/Fake Tool 验证完整 Tool Call、SSE 刷新续接和 PostgreSQL 最终事实。

本 Plan **只负责接线、打包、smoke test 和 E2E**，不新增或修复业务功能。

## 输入与冻结契约

### SPA 与路由

- Vite 开发代理：`/api` → FastAPI。
- 生产路由顺序：
  1. `/api/*` 先进入 FastAPI API Router。
  2. 已存在静态文件由 StaticFiles 返回。
  3. 其他非 `/api/*` GET 返回 `index.html`。
  4. 未匹配 `/api/*` 返回 JSON `404`。
- Swagger UI：`/api/docs`。
- OpenAPI：`/api/openapi.json`。
- 前端路由至少为 `/` 和 `/c/:conversationId`。

### 运行形态

- 多阶段构建：
  1. Node 阶段按锁文件安装并执行 `pnpm build`。
  2. Python 阶段按锁文件安装后端依赖。
  3. 复制 `frontend/dist` 到后端静态目录。
  4. 最终镜像不包含 Node runtime。
- FastAPI 只以单 Uvicorn worker 运行。
- Compose 只包含 Phase 1 所需 PostgreSQL、Redis 和应用；不包含 MinIO、OpenSandbox、Worker 或任务队列。

### E2E

- 使用共享 happy-path fixture 对应的 Fake Streaming `BaseChatModel`：
  - 第一轮流式产生分片 Function Tool Call。
  - Fake Tool 执行一次。
  - 第二轮流式产生最终 assistant 文本。
- Fake Model 必须支持确定性暂停门闩。测试在观察到指定 chunk 后主动刷新，再显式释放门闩。
- 禁止以固定 `sleep` 推测事件时序。
- 测试专用控制端点只能存在于 `backend/tests/e2e_support` 创建的测试应用中，且生产应用/镜像不得注册。
- 最终 PostgreSQL/HTTP Message 顺序固定为：

```text
user
→ assistant(tool_calls)
→ tool
→ final assistant
```

- Tool 不得因 SSE 重连重复执行。

如果上游业务行为未满足契约，本 Plan 记录失败并退回对应负责人；不得在打包或 Playwright helper 中重新实现一套业务逻辑。

## 明确交付物

1. Vite 开发代理配置。
2. FastAPI static mount 和 SPA fallback 接线。
3. `/api/*` JSON 404 路由矩阵测试。
4. 多阶段生产 Dockerfile 和 `.dockerignore`。
5. Phase 1 Compose 与健康检查。
6. 单 worker 生产启动命令。
7. E2E 测试应用：
   - 覆盖生产 app wiring。
   - 注入 Fake Model、Fake Tool 和开发用户。
   - 提供测试专用 barrier release/状态接口。
   - 生产配置下完全不存在测试路由。
8. Playwright 测试：
   - 创建 Conversation。
   - 发送 Message。
   - Tool Call 与 Tool 展示。
   - 中途刷新和 Cursor 续接。
   - 最终 HTTP Message 顺序。
9. 一条完整验收命令或脚本说明。

## 实施步骤

1. **先运行所有上游回归**
   - 后端、前端测试未通过时不进入最终接线。
   - 记录失败归属，不在 P12 越界修改。
2. **接入 API Routers**
   - 只做 `include_router` 和依赖注入。
   - 确认 SSE Router 位于 `/api/v1`。
   - 确认 docs/openapi 路径位于 `/api/*`。
3. **实现 SPA fallback**
   - 静态资源先精确匹配。
   - 非 API GET 才回退 `index.html`。
   - API 404 始终保持 JSON。
4. **配置 Vite**
   - 开发环境只代理 `/api`。
   - 前端生产资源使用可由 FastAPI 正确提供的 base path。
5. **完成多阶段 Dockerfile**
   - 使用锁文件的 frozen install。
   - 只复制运行所需 Python、migration 和 SPA dist。
   - 最终镜像不启动 Node/Vite。
6. **完成 Compose**
   - PostgreSQL、Redis、应用健康检查和依赖。
   - 单 worker。
   - 不加入 Phase 1 外服务。
7. **建立测试专用 E2E App**
   - 通过 dependency override 注入 Fake Model/Tool。
   - 在测试目录中增加 barrier 控制 router。
   - 验证生产 app 没有 `/_test` 或类似路由。
8. **实现 Playwright happy path**
   - 用 UI 的稳定 `data-testid` 定位。
   - 等待第一轮 Tool Call 的可观察 DOM 状态。
   - 等待最终 assistant 的指定前缀出现。
   - 查询测试 barrier 状态，确认模型已暂停。
   - 读取/确认 sessionStorage 中存在 Cursor 后刷新。
   - 等待页面恢复临时内容和重新建立 SSE。
   - 显式调用 release barrier。
   - 等待 `loop.completed` 对应 UI 终态，而不是等待固定时间。
9. **校验只执行一次**
   - 从测试 Fake Tool 计数器或可靠测试状态读取调用次数。
   - 同时通过 HTTP 检查只有一个 Tool Message。
10. **校验最终事实**
    - 再次刷新。
    - 通过 HTTP/页面断言只加载一组严格有序的四段 Message。
    - Conversation 为 `idle`。
    - 不存在临时重复 assistant、Tool Card 或 `provider_state`。
11. **生产镜像 smoke**
    - 测试 `/`、深链、静态资源、API health 和 API 404。
    - 检查启动命令没有多 worker。

## 禁止越界

- 不新增或修改 Conversation、Message、Agent、Tool、Provider、SSE reducer、UI 业务行为。
- 不为通过 E2E 而在 Playwright 中复制业务状态机。
- 不用固定 `sleep`、任意超长 timeout 或脆弱的“第 N 个 DOM 节点”推测完成。
- 不访问真实外部 LLM。
- 不把测试控制端点注册到生产 app 或生产镜像。
- 不增加 Worker、Celery、任务队列、多副本或 Agent 重启恢复。
- 不增加 S3、MinIO、OpenSandbox、Anthropic、Gemini 或 Responses SDK。
- 不把 `/api/*` 回退到 SPA。
- 不在最终镜像运行 Vite 或保留 Node runtime。
- 上游测试失败时不得在本 Plan 独占路径之外“顺手修复”；必须交回对应 Plan。

## 自动化验证

### Targeted：SPA 路由与构建

```powershell
pnpm --dir frontend build
uv run pytest backend/tests/integration/test_spa_routing*.py
docker build -t pilot-phase1:test .
```

路由矩阵至少覆盖：

- `/` 返回 SPA HTML。
- `/c/123` 返回同一 SPA HTML。
- 构建出的 hashed asset 正常返回且 Content-Type 正确。
- `/api/v1/health/live` 返回 JSON。
- `/api/does-not-exist` 返回 JSON `404`，正文不是 `index.html`。
- `/api/docs` 和 `/api/openapi.json` 位于 API namespace。

### Targeted：Playwright

启动真实 PostgreSQL、真实 Redis 和测试应用后：

```powershell
pnpm --dir frontend exec playwright test e2e
```

Playwright 必须使用自动重试 locator/assertion、HTTP health readiness 和显式 Fake Model barrier；不得出现固定 `sleep`。

### Full regression

```powershell
uv run pytest backend/tests
pnpm --dir frontend test
pnpm --dir frontend typecheck
pnpm --dir frontend build
pnpm --dir frontend exec playwright test e2e
docker build -t pilot-phase1:test .
```

随后对构建镜像执行 smoke：

- `/`
- `/c/<id>`
- 一个实际 hashed asset
- `/api/v1/health/live`
- `/api/v1/health/ready`
- `/api/does-not-exist`

## 验收清单

- [x] Vite 开发环境仅代理 `/api`。
- [x] FastAPI 正确提供 SPA、深链和静态资源。
- [x] 任意未知 `/api/*` 都是 JSON `404`。
- [x] 最终产物只有一个应用镜像，且不包含 Node runtime。
- [x] Uvicorn 明确为单 worker。
- [x] Compose 仅包含 Phase 1 依赖。
- [x] E2E 使用 Fake Model/Fake Tool，不访问真实 LLM。
- [x] 刷新发生在可控暂停点，不使用固定 sleep。
- [x] 刷新后从最后 Redis ID 继续，Fake Tool 仅执行一次。
- [x] 收到 Loop 成功终态和唯一 `[DONE]`。
- [x] 再刷新后只从 PostgreSQL 加载严格有序的一组 Message。
- [x] 生产应用不存在测试控制路由。
- [x] 未以接线名义新增业务功能。

## 交接说明

最终交接必须提供：

- Docker build、Compose 启动和生产启动命令。
- SPA/API 路由矩阵测试结果。
- Playwright 场景、barrier 工作方式和无固定 sleep 的证据。
- Full regression 和镜像 smoke 结果。
- 最终镜像名称、健康检查 URL 和单 worker 说明。
- 所有 dependency override 与生产隔离方式。
- 若仍有失败，按文件所有权明确退回具体上游 Plan；P12 不接管业务缺陷。

## 实施结果

> 完成日期：2026-07-26
> 镜像：`pilot-phase1:test`
> 运行形态：单 FastAPI/Uvicorn 进程，`workers=1`

### 生产接线与打包

- `frontend/vite.config.ts` 的开发服务器只代理 `/api`，生产资源基址为 `/`。
- FastAPI 先注册 API Router 和 `/api` JSON fallback，再挂载 SPA。`/`、`/c/:id` 和
  hashed asset 正常返回；缺失资源保持 `404`；未知 `/api/*` 的 GET、POST、TRACE 均为
  JSON `404`，已知 API 的错误方法保持统一 JSON `405`。
- `python -m backend.app.web.initialize` 在 migration 后通过
  `UserRepository.ensure_dev_user()` 幂等初始化开发身份；应用启动本身不隐式创建用户。
- Dockerfile 使用 Node/pnpm frozen 前端构建、uv frozen Python 依赖构建和 Python-only
  runtime。最终容器以 UID 10001 运行，不包含 Node/npm，默认 CMD 依次执行 migration、
  开发用户初始化和单 worker Uvicorn。
- Compose 仅包含 app、PostgreSQL、Redis，三者均有 healthcheck；应用 readiness 检查使用
  `/api/v1/health/ready`。

### E2E 与隔离

- 测试应用只在 `backend/tests/e2e_support` 中通过显式
  `AgentRuntimeComponents` 注入 Fake Streaming Model 和 Fake Tool。生产
  `create_app()` 的路由表没有任何 `/_test` 路由。
- Model 在最终回复首个 chunk 后通过 `asyncio.Event` 暂停。Playwright 观察到临时文本和
  sessionStorage Redis cursor 后刷新，确认新 SSE 请求携带该 cursor，再调用测试专用
  release 端点；没有 fixed sleep 或 `waitForTimeout`。
- 实测刷新续接 cursor 为真实 Redis Stream ID；Fake Tool 调用次数为 1，Model 调用次数为
  2，最终 HTTP Message 角色严格为 `user → assistant → tool → assistant`，SSE 只有一个
  `[DONE]`，公开响应不含 `provider_state`，再次刷新后没有重复临时消息或 Tool 卡片。

### 实际验证

```text
uv run pytest -q
# 176 passed in 34.63s

pnpm --dir frontend test
# 12 files, 46 tests passed

pnpm --dir frontend typecheck
# passed

pnpm --dir frontend build
# passed, 1737 modules

playwright test --config frontend/e2e/playwright.config.ts
# 1 passed in 5.0s（主 Agent 复跑）

docker compose config --quiet
# passed

docker build \
  --build-arg NODE_IMAGE=public.ecr.aws/docker/library/node:22-alpine \
  --build-arg PYTHON_IMAGE=public.ecr.aws/docker/library/python:3.12-slim \
  -t pilot-phase1:test .
# passed
```

镜像 smoke 实测 `/`、`/c/123`、hashed JavaScript asset、
`/api/v1/health/live`、`/api/v1/health/ready` 均为 `200`，
`/api/does-not-exist` 为 JSON `404`。容器验证 Node/npm 不存在，且临时 smoke 容器已删除。

本机 Docker daemon 配置的 `registry.docker-cn.com` 对默认 Docker Hub 镜像返回 EOF。
Dockerfile 默认仍使用官方 `node`/`python` 镜像；本次通过等价的 Public ECR 官方镜像缓存
覆盖构建参数完成真实构建、容器检查和 smoke，没有修改用户的 Docker daemon 配置。
