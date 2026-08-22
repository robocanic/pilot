# Phase 1 / Plan 01：工程骨架与配置基线

## 状态

- 状态：`completed`
- 实施角色：单一 subagent
- 依据：`docs/specs/phase1/SPEC.md`，以当前版本为唯一产品与架构事实来源
- 完成后更新为：`completed`，并在交接说明中记录实际命令和结果

## 依赖

- 无前置代码依赖。
- 开始前必须确认工作区中不存在与本 Plan 独占路径冲突的未提交修改。
- 本 Plan 是 Phase 1 后端、前端和镜像工作的共同前置，不依赖真实 LLM、S3、OpenSandbox 或正式认证。

## 可并行项

- 本 Plan 执行期间，不得并行执行会修改根目录依赖、Compose、后端应用工厂或核心配置的 Plan。
- 产品视觉稿、纯文档评审等不写入本 Plan 独占路径的工作可以并行。
- Plan 02 必须等本 Plan 的依赖版本、配置、包结构、应用工厂和测试命令冻结后再开始；Plan 03–P10 还必须遵守 P02 Review Gate。

## 独占路径

实施期间，本 Plan 独占以下路径：

```text
pyproject.toml
uv.lock
config.example.yaml
.gitignore
compose.yaml
backend/app/__init__.py
backend/app/main.py
backend/app/common/**
backend/app/api/__init__.py
backend/app/api/router.py
backend/tests/conftest.py
backend/tests/unit/common/**
backend/tests/smoke/**
```
.

说明：

- `backend/app/api/router.py` 在本 Plan 中只建立稳定的 Router 装配接缝和最小 live 路由。Plan 04 开始后，该文件所有权移交给 Plan 04。
- 不得创建 Plan 03 独占的 `backend/app/db/**`，也不得创建 Plan 04 的业务 Schema、Service 或业务 Router。
- Python 项目元数据固定使用根目录 `pyproject.toml` 和 `uv.lock`；不得自行形成第二套 Python 工程。

## 目标

建立一个可重复安装、可导入、可测试、可启动基础 FastAPI 应用的工程基线，并冻结后续 Plan 共同依赖的：

- Python、uv 和依赖管理方式；
- Pydantic Settings 分组与环境变量名称；
- FastAPI 应用工厂、lifespan 和 Router 装配方式；
- `/api/*` API 命名空间以及文档路径；
- PostgreSQL、Redis 本地开发依赖；
- 统一代码质量和测试命令；
- 禁止提前引入的依赖边界。

本 Plan 不交付对话业务功能。

## 输入与冻结契约

### 技术栈

- Python 使用 3.12；只有在本 Plan 中实际验证更高版本兼容后才允许提高下限。
- 使用 uv 管理 Python 依赖和锁文件。
- Phase 1 生产依赖只包含 SPEC 已批准的基础依赖：
  - FastAPI、Uvicorn；
  - Pydantic、Pydantic Settings；
  - SQLAlchemy 2.x Async、asyncpg、Alembic；
  - LangChain、LangGraph runtime、`langchain-openai`；
  - redis-py asyncio 客户端；
  - 模型集成实际需要的 HTTP 客户端。
- 开发依赖至少包含 pytest、pytest-asyncio、Ruff、mypy。
- 所有依赖必须锁定；后续 Plan 不得静默升级 LangChain/LangGraph 或数据库依赖。

### 禁止依赖

Phase 1 基线不得加入：

- OpenSandbox SDK；
- boto3、MinIO 或其他 S3 SDK；
- Anthropic SDK；
- Gemini SDK；
- OpenAI Responses 专用 SDK 或封装；
- `langgraph-checkpoint-postgres` 或其他外部 Checkpointer；
- Celery、ARQ、Dramatiq 或其他 Worker/Queue；
- OpenTelemetry SDK。

### 配置契约

使用 Pydantic Settings 读取 YAML。2026-08-17 P15 受控修订后，根级按 Application、Database、
Redis、Auth、Logging、LLM、Agent、Events 分组，并在领域内部继续嵌套。默认文件为
`config.yaml`，`PILOT_CONFIG_FILE` 可选择其他文件，
`PILOT_<分组>__<子分组>__<字段>` 可覆盖单个配置值。

冻结规则：

- `LLM_PROVIDER` 在 Phase 1 只允许 `openai_chat_completions`。
- `LLM_COMPATIBILITY_PROFILE` 只允许 `openai`、`deepseek`、`qwen`、`custom`。
- `config.example.yaml` 使用明显的非真实占位值，不包含可用密钥。
- Secret 类型不得出现在配置 repr、日志、HTTP 或测试快照中。
- Logging 分组定义格式、级别、控制台颜色和 `console` / `file` 输出；文件写入通过日志队列
  与异步业务协程隔离，并按大小轮转。
- 必填项、数值上下限和环境相关启动限制必须在 Settings 构造时校验，不把错误延迟到第一次请求。
- 测试通过显式配置数据或临时 YAML 构造 Settings，不读取开发者个人 `config.yaml`。
- 不得出现 S3、OpenSandbox、Anthropic、Gemini、Worker 或 Checkpointer 配置项。

### 应用工厂与路由契约

- 提供无导入副作用的 FastAPI 应用工厂；不得在模块 import 时连接数据库、Redis 或外部服务。
- lifespan 是资源初始化和释放的唯一入口。
- API Router 前缀为 `/api/v1`。
- Swagger UI 固定为 `/api/docs`。
- OpenAPI JSON 固定为 `/api/openapi.json`。
- 本 Plan 只提供 `GET /api/v1/health/live`，用于确认进程和应用可用；ready、bootstrap 和业务 API 由 Plan 04 接管。
- `backend/app/main.py` 只做应用装配，不承载 Conversation、Message、Agent 或 Redis Stream 业务逻辑。
- 为 Plan 04 暴露稳定的 `api_router` 或 `build_api_router()` 接缝；Plan 04 不应为增加业务路由而重写应用工厂。

### 基础错误与日志契约

- `common/errors.py` 可以定义与 HTTP 无关的 `AppError` 基类，至少携带稳定 `code`、安全 `message` 和可选 HTTP 状态提示。
- HTTP 异常处理器和最终错误 Envelope 由 Plan 04 实现。
- 日志默认不记录完整消息正文、模型响应、API Key 或 Secret。
- 日志配置不得依赖 OpenTelemetry。

### Compose 契约

- `compose.yaml` 只启动 PostgreSQL 和 Redis，并设置健康检查。
- 不启动应用容器、MinIO、OpenSandbox、Worker 或真实 LLM mock server。
- 服务端口、数据库名和开发凭据必须是本地开发值，并与 `config.example.yaml` 对齐。
- 数据卷必须具名，不能绑定或删除工作区外路径。

## 明确交付物

1. 可由 uv 安装且有锁文件的 Python 工程。
2. 可导入的 `backend.app` 包和 FastAPI 应用工厂。
3. 分组、校验、可测试的 Settings。
4. 安全的 `config.example.yaml`。
5. PostgreSQL/Redis 本地 Compose。
6. Ruff、mypy、pytest 配置和最小测试基线。
7. `/api/v1/health/live`、`/api/docs` 和 `/api/openapi.json`。
8. 给 Plan 03/04 使用的稳定 Router、lifespan、Settings 接缝。
9. 一份实际执行结果，包含依赖安装、静态检查和测试命令。

## 实施步骤

1. 阅读完整 `docs/specs/phase1/SPEC.md`，确认 Phase 1 依赖、配置、目录和禁止项。
2. 检查工作树；不得覆盖用户已有修改。
3. 初始化唯一 Python 工程，声明 Python 版本和批准的生产/开发依赖。
4. 生成并提交 `uv.lock`；检查锁文件中没有禁止依赖。
5. 创建后端包、应用工厂、lifespan 和最小 API Router 接缝。
6. 实现分组 Settings、校验器和安全 Secret 表示。
7. 创建 `config.example.yaml`，所有配置项都有说明或安全示例。
8. 创建只包含 PostgreSQL/Redis 的 Compose 和健康检查。
9. 配置 Ruff、mypy、pytest、asyncio 测试模式。
10. 添加配置、导入、应用工厂、live/docs/openapi 的测试。
11. 执行 targeted 验证，再执行当前仓库全部可用 regression。
12. 在交接中记录冻结的版本、命令、已知限制和 Plan 03/04 的接入点。

## 禁止越界

- 不创建任何 PostgreSQL 表、ORM Model、Alembic revision 或 Repository。
- 不实现用户、Conversation、Message、SSE、TaskRegistry、Agent、Tool 或 Provider。
- 不调用真实 LLM，不在测试中要求网络。
- 不实现登录、JWT、OIDC、Cookie 或 RBAC。
- 不创建前端源码、Dockerfile 或生产 SPA fallback。
- 不把应用启动配置成多 Uvicorn worker；最终 Phase 1 固定 `workers=1`。
- 不为了“未来可能使用”添加 SDK、配置或抽象。
- 不修改 `docs/specs/phase1/SPEC.md`。

## 自动化验证

### Targeted

在仓库根目录执行，具体包路径以本 Plan 冻结的唯一工程布局为准：

```text
uv sync --locked --all-groups
uv run ruff check backend/app/common backend/app/main.py backend/tests/unit/common backend/tests/smoke
uv run mypy backend/app/common backend/app/main.py
uv run pytest backend/tests/unit/common backend/tests/smoke -q
docker compose config
docker compose up -d postgres redis
docker compose ps
```

Targeted 测试至少断言：

- Settings 对合法配置解析成功；
- 缺少必填项、未知 Provider/Profile、非法限制值会明确失败；
- Secret 不进入 repr；
- `config.example.yaml` 不包含真实或看似真实的密钥；
- import 应用不会连接外部服务；
- `/api/v1/health/live` 返回成功；
- `/api/docs` 和 `/api/openapi.json` 可访问；
- 未知 `/api/*` 不返回 SPA HTML；
- Compose 只有 PostgreSQL 和 Redis，且二者健康。

### Full regression

```text
uv run ruff check .
uv run mypy backend/app
uv run pytest -q
```

- 若仓库在此时已有前端，额外执行其既有 lint/typecheck/test 命令，但本 Plan 不修改前端。
- 全部测试禁止访问真实 LLM；应通过测试环境变量和依赖覆盖证明没有外部模型请求。
- 完成后可以停止 Compose 服务，但不得删除用户已有数据卷。

## 验收清单

- [x] Python 工程只有一套依赖与锁文件。
- [x] `uv sync --locked` 成功。
- [x] Settings 覆盖 SPEC 的全部 Phase 1 配置且分组清晰。
- [x] Secret 不泄露。
- [x] Compose 仅包含健康的 PostgreSQL 和 Redis。
- [x] FastAPI 应用可无副作用导入。
- [x] API 前缀及文档路径符合 SPEC。
- [x] live、配置、应用工厂测试通过。
- [x] Ruff、mypy、pytest 全量通过。
- [x] 未加入任何禁止依赖或未来阶段配置。
- [x] 未修改 SPEC、数据库、业务 API、Agent 或前端。

## 交接说明

交给 Plan 03：

- Python/SQLAlchemy/Alembic/asyncpg 的锁定版本；
- Settings 中 Database 配置的导入路径；
- lifespan 资源接入方式；
- PostgreSQL Compose 服务名、端口和测试连接方式；
- pytest fixture 扩展位置。

交给 Plan 04：

- 应用工厂和 Router 装配接口；
- `AppError` 基类及 request context 接缝；
- Settings 和依赖覆盖方式；
- `backend/app/api/router.py` 的所有权移交；
- PostgreSQL/Redis readiness probe 的接入位置。

最终报告必须列出：

- 新增和修改的文件；
- 锁定版本；
- 实际运行的全部验证命令及结果；
- 未完成项或阻塞项；
- 工作树中原有、未触碰的用户修改。

## 实施结果与交接

> 完成日期：2026-07-25  
> Python：CPython 3.12.8  
> uv：0.11.32  
> 结果：P01 验收通过，无未完成项或阻塞项

### 交付物

- 根级唯一 Python 工程：`pyproject.toml`、`uv.lock`。
- 安全配置示例：`config.example.yaml`；本地 `config.yaml` 由 `.gitignore` 排除。
- 分组 Settings：`backend.app.common.config.Settings`；2026-08-17 P15 修订后包含 Application、
  Database、Redis、Auth、Logging、LLM、Agent、Events 八个根级领域配置。
- FastAPI 工厂：`backend.app.main.create_app`；启动方式为
  `uv run uvicorn backend.app.main:create_app --factory --workers 1`。
- lifespan 接缝：`backend.app.main.application_lifespan`；导入模块不会读取 Settings、连接数据库、Redis 或 Provider。
- Router 接缝：`backend.app.api.router.api_router` / `build_api_router()`；当前只注册
  `GET /api/v1/health/live`。
- 文档路径：`/api/docs`、`/api/openapi.json`。
- 基础错误：`backend.app.common.errors.AppError`。
- PostgreSQL/Redis 本地基础设施：`compose.yaml`；服务名分别为 `postgres` 和 `redis`。
- P01 共 21 项配置、错误和应用 smoke tests；后续 pytest fixture 扩展入口为
  `backend/tests/conftest.py`。

### 锁定的关键版本

| 依赖 | 版本 |
| --- | --- |
| FastAPI | 0.140.0 |
| Pydantic | 2.13.4 |
| Pydantic Settings | 2.14.2 |
| SQLAlchemy | 2.0.51 |
| asyncpg | 0.31.0 |
| Alembic | 1.18.5 |
| LangChain | 1.3.14 |
| LangGraph | 1.2.9 |
| langchain-openai | 1.4.1 |
| redis-py | 7.4.1 |
| HTTPX | 0.28.1 |
| Uvicorn | 0.51.0 |
| pytest | 9.1.1 |
| pytest-asyncio | 1.4.0 |
| Ruff | 0.16.0 |
| mypy | 1.20.2 |

`uv.lock` 共解析 71 个包。审计未发现 OpenSandbox、S3、Anthropic、Gemini、
`langgraph-checkpoint-postgres`、Worker/Queue 或 OpenTelemetry 依赖。LangGraph 自身依赖的核心
`langgraph-checkpoint` 包存在，但 Phase 1 未配置或启用任何 Checkpointer。

### 基础设施交接

- PostgreSQL Compose 镜像：`postgres:17-alpine`。
- 开发连接：
  `postgresql+asyncpg://pilot:pilot@127.0.0.1:5432/pilot`。
- Redis Compose 镜像：`redis:7.4-alpine`。
- 开发连接：`redis://127.0.0.1:6379/0`。
- PostgreSQL 实际查询返回 `pilot|pilot`；Redis 实际命令返回 `PONG`。
- 验证后已停止两个容器；具名数据卷
  `pilot_pilot_postgres_data` 和
  `pilot_pilot_redis_data` 保留。
- P03 在 `backend/app/db/**` 内实现数据库资源；P11 最终在应用装配阶段接入 lifespan。
- P04 接管 `backend/app/api/router.py`，通过现有 `api_router` 增加业务 Router，无需重写应用工厂。

### 实际验证命令与结果

```text
uv lock
# Resolved 71 packages

uv sync --locked --all-groups
# Checked 69 installed packages

uv run ruff check backend/app/common backend/app/main.py backend/tests/unit/common backend/tests/smoke
# All checks passed

uv run mypy backend/app/common backend/app/main.py
# Success: no issues found in 5 source files

uv run pytest backend/tests/unit/common backend/tests/smoke -q
# 21 passed

uv run ruff check .
# All checks passed

uv run mypy backend/app
# Success: no issues found in 8 source files

uv run pytest -q
# 21 passed

docker compose config
# 仅包含 postgres、redis

docker compose up -d postgres redis
docker compose ps
# postgres healthy；redis healthy

uv run uvicorn backend.app.main:create_app --factory --host 127.0.0.1 --port 8099
# GET /api/v1/health/live -> 200 {"status":"ok"}
# GET /api/openapi.json -> 200
```

执行最终 `uv` 回归时临时将 `UV_CACHE_DIR` 指向仓库内被忽略的 `.uv-cache`，用于隔离 Codex
沙箱和用户级 uv 缓存的 ACL；该变量不是应用配置，也不进入 `config.example.yaml`。

### 文件与原有内容

新增或修改：

- `pyproject.toml`
- `uv.lock`
- `config.example.yaml`
- `.gitignore`
- `compose.yaml`
- `backend/app/__init__.py`
- `backend/app/api/__init__.py`
- `backend/app/api/router.py`
- `backend/app/common/__init__.py`
- `backend/app/common/config.py`
- `backend/app/common/errors.py`
- `backend/app/common/logging.py`
- `backend/app/main.py`
- `backend/tests/conftest.py`
- `backend/tests/unit/common/test_config.py`
- `backend/tests/unit/common/test_errors.py`
- `backend/tests/smoke/test_app.py`
- `docs/plans/phase1/01-foundation.md`

仓库在实施前不是 Git 工作树，只有 `AGENTS.md`、`docs/specs/phase1/SPEC.md` 和 `docs/plans/phase1/**` 文档；
除更新本 Plan 状态和本交接外，这些原有文档均未修改。
