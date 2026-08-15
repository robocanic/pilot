# Phase 1.1 实施计划总览

> 状态：Completed
>
> SPEC：`docs/specs/phase1.1/SPEC.md` 0.4
>
> contracts：`docs/contracts/phase1.1/`

## 1. 开始任何 Plan 前

实施者必须依次阅读 `AGENTS.md`、仓库 `docs/plans/overview.md`、Phase 1.1 SPEC、全部 Phase 1.1 contracts、本总览、当前 Plan，以及已完成前置 Plan 的交接。SPEC 与 contracts 冲突时停止实施并受控修订；Plan 不得自行发明第二套协议。

## 2. Plans

| Plan | 名称 | 主要产物 | 前置 |
| --- | --- | --- | --- |
| P01 | [认证基础](01-auth-foundation.md) | 依赖、配置、密码/邮箱、有界执行器、Auth Ports | 无 |
| P02 | [PostgreSQL User 认证](02-postgres-user-auth.md) | migration、统一 UserRecord/Repository、hash CAS | P01 |
| P03 | [Redis 认证状态](03-redis-auth-state.md) | Session Lua、token/CSRF 与 TTL | P01 |
| P04 | [AuthenticationService](04-authentication-service.md) | register/login/logout/authenticate、补偿与 Fakes | P02、P03 |
| P05 | [HTTP 安全与应用装配](05-http-security-integration.md) | Auth API、Cookie/CSRF/provider、SSE、恢复、OpenAPI | P04 |
| P06 | [前端认证状态](06-frontend-auth-state.md) | runtime parser、transport、状态机、401 清理 | P01 |
| P07 | [认证 UI 与路由](07-auth-ui-routing.md) | login/register、guard、logout UI、可访问交互 | P06 |
| P08 | [打包、回归与 E2E](08-packaging-e2e.md) | Compose/镜像、真实纵向/E2E、安全回归、Phase 交接 | P05、P07 |

## 3. 依赖和波次

```mermaid
flowchart TD
    P01["P01 认证基础"] --> P02["P02 PostgreSQL"]
    P01 --> P03["P03 Redis"]
    P01 --> P06["P06 前端认证状态"]
    P02 --> P04["P04 AuthenticationService"]
    P03 --> P04
    P04 --> P05["P05 HTTP 安全与装配"]
    P06 --> P07["P07 认证 UI 与路由"]
    P05 --> P08["P08 打包与 E2E"]
    P07 --> P08
```

推荐波次：P01；P02/P03/P06；P04/P07；P05；P08。并行只在独占路径不相交时进行。Alembic、依赖锁文件、应用装配和前端共享入口分别只有一个 Plan 所有者。

## 4. 文件所有权

- P01：`pyproject.toml`、`uv.lock`、auth 基础模块、Settings 与后端 auth unit tests。
- P02：User ORM/entities/mappers/repositories、唯一 migration、DB auth tests。
- P03：Redis Session adapter、Lua 与真实 Redis tests。
- P04：AuthenticationService、服务 Fakes 与 service tests。
- P05：后端 schemas/router/dependencies/errors/main、streaming/recovery 集成与 HTTP tests。
- P06：前端 API/types/session/snapshot/auth lifecycle 与对应 tests。
- P07：前端 router/views/components/styles 与 UI tests。
- P08：Compose/Docker、E2E support/spec、最终文档状态。

公共 `__init__.py` 由首次需要的所有者最小修改；后续 Plan只追加自己的导出，不借机重排。发现用户已有改动时保留并围绕工作，无法安全合并才停止请求方向。

## 5. 统一验证

每个 Plan 先跑 targeted tests，再跑与变更语言相关的已有回归和静态检查。最终 P08 必须运行：

```text
uv run ruff check backend
uv run mypy backend/app
uv run pytest
pnpm --dir frontend typecheck
pnpm --dir frontend test
pnpm --dir frontend build
pnpm --dir frontend exec playwright test --config=e2e/playwright.config.ts
```

PostgreSQL/Redis contract 必须用真实服务验证；不得仅用 SQLite/mock。测试不访问真实 LLM、邮件、密码泄露服务或外部网络。异步同步使用 event/barrier，不用固定 sleep 猜测。

## 6. 完成交接格式

每个 Plan 完成后记录：验收项、修改文件、迁移/协议/配置变化、实际命令和结果、遗留风险、下一可启动 Plan。P08 全部通过后才把 SPEC/路线图/本总览标记 Completed。
