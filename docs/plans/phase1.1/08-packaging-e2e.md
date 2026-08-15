# Phase 1.1 / Plan 08：打包、纵向回归与完整 E2E

## 状态与依赖

- 状态：`completed`
- 前置：P05、P07 completed，所有前置Plan targeted验证通过并交接。
- 本Plan是Phase最后集成，不得并行修改Compose/Docker/E2E support或Phase状态。

## 独占路径

```text
compose.yaml
Dockerfile
backend/tests/e2e_support/**
frontend/e2e/**
docs/plans/phase1.1/08-packaging-e2e.md
docs/plans/phase1.1/00-overview.md
docs/plans/overview.md
docs/specs/phase1.1/SPEC.md
```

允许只为修复集成缺陷最小修改前置Plan路径；必须在交接中列出并重跑其targeted tests。不得借机扩scope或改contracts；协议缺陷先受控修订。

## 冻结输入

- 全部SPEC/contracts/golden fixtures。
- P01–P07实际交接、migration head、config keys、route/store APIs。
- Phase1单镜像和E2E基线必须保持。

## 交付物

1. Compose local默认运行统一密码认证，并可完整运行PG+Redis+app。
2. staging/production示例拒绝默认/示例secret、HTTP/non-Secure/dev模式；镜像仍单一生产artifact。
3. E2E support提供隔离账号/数据和可控Fake LLM，不添加生产后门。
4. Playwright覆盖注册→刷新→对话→退出→受保护拒绝→重新登录，以及多用户/CSRF/401/503关键安全路径。
5. 全后端/前端/构建/E2E回归通过；OpenAPI/golden fixture一致。
6. Phase交接记录实际命令；仅在全部完成后更新状态为Completed。

## 实施步骤

1. `docker compose config`检查所有mode/secrets/cookie/base URL注入；secret不进入镜像层/日志。
2. 运行fresh migration和已有Phase1数据upgrade；检查只有一个Alembic head。
3. 构建镜像并在production-like HTTPS-header配置下确认正式Cookie属性；local确认dev cookie不会误用`__Host-`。
4. 扩展E2E fixture，通过公开register/login API建账号；测试数据隔离使用随机邮箱，不直接写DB绕业务契约。
5. Happy path：匿名guard→register→workspace→发送Fake LLM消息→reload bootstrap→logout→401/redirect→login→数据仍在。
6. Isolation：两个账号不能访问对方Conversation/Message/SSE，均为404；退出一方不取消后台loop且不影响另一方Session。
7. Security：缺/错Origin、same-site、缺/错CSRF均403无写入；Cookie HttpOnly/SameSite/Path/Secure属性；Storage无token；恶意redirect被拒。
8. Lifecycle：活动SSE logout后一个heartbeat内结束；全局并发401单次清理；Redis故障503不登出，恢复后可继续；Redis flush导致401重新登录。
9. 运行完整统一验证；修复回归后重跑受影响targeted + full。
10. 把各Plan状态/命令/结果写入交接，SPEC/总览/路线图改Completed；若任一门槛未过保持In progress。

## 禁止项

- 不硬编码生产secret，不提交测试账号密码/真实email，不访问真实LLM/外部服务。
- 不用固定sleep等待SSE/任务；用页面条件、event或可控heartbeat/barrier。
- 不通过禁用CSRF或secure校验让E2E通过。
- 不清空共享Redis/PostgreSQL；清理只针对测试创建的精确资源。
- 不在未全通过时标记Phase完成。

## Targeted 与完整验证

```text
docker compose config
uv run alembic -c backend/alembic.ini heads
uv run ruff check backend
uv run mypy backend/app
uv run pytest
pnpm --dir frontend typecheck
pnpm --dir frontend test
pnpm --dir frontend build
pnpm --dir frontend exec playwright test --config=e2e/playwright.config.ts
docker build -t pilot:phase1-1 .
```

Alembic命令若仓库实际入口为不同cwd形式，以现有唯一合法命令执行并在交接记录，不能复制第二套配置。E2E失败必须保存trace/screenshot但不得包含输入密码/token；必要时在artifact上传前脱敏。

## 完成定义与最终交接

- SPEC第14节所有验收项和所有golden cases均有自动化证据。
- Phase1对话/SSE/刷新/打包回归无破坏；多用户隔离真实成立。
- 列出实际镜像、migration、Redis版本、验证命令/时长/结果和已知非阻塞限制。
- 只有无必需剩余工作时，将P01–P08、Phase总览、SPEC和仓库路线图标记Completed。

## 完成交接

- Compose 与单镜像运行统一密码认证；production-like 配置校验会拒绝 HTTP、非 Secure Cookie及示例
  secret。镜像以非 root `app` 用户运行，启动时先迁移，不初始化开发用户。
- E2E support 使用独立 PostgreSQL/Redis、随机测试邮箱和 Fake LLM；生产应用未增加测试路由或测试后门。
- Playwright 新增注册、刷新、持久数据、退出、受保护路由回跳、重新登录、Redis Session 丢失、跨用户
  404 隔离和 Origin/CSRF 无副作用拒绝，并保留 Phase 1 流式恢复纵向回归。
- 集成修复最小更新了 `backend/tests/integration/phase1_backend/test_vertical.py` 和
  `backend/tests/integration/test_spa_routing.py`：旧 Phase 1 写请求现在先注册账号并取得 Session/CSRF；
  Redis 整体不可用时按 Phase 1.1 冻结协议验证 `503 auth_service_unavailable` 且 PostgreSQL 无副作用。
- 实际验证结果：
  - `docker compose config --quiet`：通过；另以 password/local 与 production-like HTTPS + `__Host-`
    Secure Cookie 配置验证通过。
  - `uv run alembic -c backend/alembic.ini heads`：单一 head
    `20260809_0002_phase15_auth`。
  - `uv run ruff check backend`：通过。
  - `uv run mypy backend/app`：82 个源码文件无错误。
  - `NO_PROXY='*' no_proxy='*' uv run pytest`：229 passed；清除代理变量是为隔离宿主机 SOCKS 代理，
    测试未访问真实 LLM。
  - `pnpm --dir frontend typecheck`：通过；`pnpm --dir frontend test`：69 passed；
    `pnpm --dir frontend build`：通过。
  - 使用本机 Chrome 执行 `pnpm --dir frontend exec playwright test --config=e2e/playwright.config.ts`：
    3 passed。
  - `docker build -t pilot:phase1-1 .`：通过；镜像 runtime import 验证通过。
- 验证基础设施版本：PostgreSQL 17.10、Redis 7.4.10。
- 已知非阻塞限制：Vite 仍报告既有主 bundle 大于 500 kB 的拆包建议；不影响本 Phase 的正确性或安全验收。
- P01–P08、SPEC、Phase 总览与仓库路线图均已更新为 Completed；无必需遗留工作。

### 受控修订（2026-08-15）

- 按产品“不面向真实生产环境”的裁决，完整删除认证限流 Port/Adapter/Lua、第三个 secret、客户端 IP/代理
  配置、HTTP 429/Retry-After、前端错误分支与相关测试；Redis 仅保留 Session/CSRF 职责。
- 修订后验证：后端 229 passed，前端 69 passed，Ruff、mypy、typecheck、build 均通过，Playwright 3 passed。
- 按产品裁决删除 development 自动认证模式：移除模式开关、开发用户初始化、bootstrap 自动 Session、
  `auth_mode` 响应字段和前端模式分支；local Cookie 改为 `pilot_session`，历史 NULL email/hash User 保留但不可认证。
- 单一认证模式修订验证：`uv run pytest -q` 229 passed；前端 69 passed；Ruff、mypy（80 个源码文件）、
  typecheck、production build 与 Compose config 均通过；使用本机 Chrome 的 Playwright 3 passed。
- 按产品裁决删除本地常见/泄露密码黑名单资产、加载校验和拒绝逻辑；保留长度、NUL 与 Argon2id 规则。
- 黑名单删除后验证：密码/认证 targeted 16 passed，完整后端 228 passed，Ruff 与 mypy（80 个源码文件）通过。
- 按产品裁决将注册/登录密码长度统一调整为 8–32 Unicode code points，并同步前后端输入边界与测试。
- 长度调整后验证：密码/认证 targeted 22 passed，完整后端 234 passed，前端 69 passed；Ruff、mypy、
  typecheck、production build 均通过，使用本机 Chrome 的 Playwright 3 passed。
- 本地账号认证阶段由 Phase 1.5 重命名为 Phase 1.1；文档命名空间、路线图、Compose 镜像名和测试说明已同步。
- 重命名验证：`docker compose config --quiet` 通过，contracts golden JSON 均可解析，旧文档路径无残留；
  Alembic revision 按数据库历史保持不变，镜像构建与 Compose 标识统一使用 Phase 1.1 命名。
