# 麦芽（Mera）

麦芽（Mera） 是一个基于 FastAPI、LangChain、LangGraph 和 Vue 3 构建的通用 Agent 应用。

当前已经支持本地账号认证、多轮对话、Tool Calling、Redis Streams SSE 续接、并行 Tool 执行、Web Fetch Tool，以及 assistant / Tool 消息的统一回复组展示。

## 本地运行

下面的方式适合日常开发：PostgreSQL 和 Redis 运行在 Docker 中，FastAPI 与 Vue 开发服务器运行在本机。

### 1. 环境要求

- Python 3.12
- [uv](https://docs.astral.sh/uv/)
- Node.js 22
- pnpm 11
- Docker 与 Docker Compose
- 一个 OpenAI-compatible Chat Completions API

可以先检查本地版本：

```bash
python3 --version
uv --version
node --version
pnpm --version
docker compose version
```

### 2. 创建本地配置

在仓库根目录执行：

```bash
cp backend/config.example.yaml backend/config.yaml
```

编辑 `backend/config.yaml`，至少配置应用地址和模型连接：

```yaml
application:
  environment: development
  debug: true
  base_url: http://localhost:5173
  web:
    spa_dist_dir: backend/app/web/static

llm:
  provider: openai_chat_completions
  compatibility_profile: custom
  model: your-model-name
  connection:
    base_url: https://your-provider.example/v1
    api_key: replace-with-your-api-key
    request_timeout_seconds: 60
    max_retries: 2
```

其他配置可以保留示例文件中的默认值。

`backend/config.yaml` 已被 Git 忽略。不要把真实 API Key 或认证 Secret 写入 `backend/config.example.yaml`。

### 3. 安装依赖

安装后端依赖：

```bash
uv sync
```

安装前端依赖：

```bash
pnpm --dir frontend install --frozen-lockfile
```

### 4. 启动 PostgreSQL 和 Redis

```bash
docker compose up -d postgres redis
docker compose ps
```

两个服务都应进入 healthy 状态。

### 5. 执行数据库迁移

```bash
uv run alembic -c backend/alembic.ini upgrade head
```

### 6. 启动后端

打开一个终端，在仓库根目录执行：

```bash
uv run uvicorn backend.app.main:create_app \
  --factory \
  --reload \
  --host 127.0.0.1 \
  --port 8000
```

检查后端状态：

```bash
curl http://127.0.0.1:8000/api/v1/health/live
curl http://127.0.0.1:8000/api/v1/health/ready
```

接口文档地址：

```text
http://127.0.0.1:8000/api/docs
```

### 7. 启动前端

再打开一个终端，在仓库根目录执行：

```bash
pnpm --dir frontend dev --host localhost --port 5173
```

浏览器访问：

```text
http://localhost:5173
```

Vite 会把 `/api` 请求代理到 `http://127.0.0.1:8000`。

### 8. 注册并开始对话

首次进入应用后：

1. 打开注册页面创建本地账号。
2. 登录并进入对话工作区。
3. 创建对话并发送第一条消息。

模型回复、Tool 生命周期和错误通过 SSE 实时返回；完整的 user、assistant 和 tool Message 保存到 PostgreSQL。

## 启用 Web Fetch Tool

默认配置不会启用 `web_fetch`。如需在本地测试，在 `backend/config.yaml` 中修改：

```yaml
agent:
  tools:
    defaults:
      timeout_seconds: 60
      max_output_bytes: 1048576
    web_fetch:
      enabled: true
      allow_all_public_hosts: false
      allowed_hosts:
        - example.com
      request_timeout_seconds: 10
      max_response_bytes: 262144
```

修改后重启后端，再让 Agent 抓取 `https://example.com`。

`allowed_hosts` 使用精确主机名匹配，不支持通配符。如果目标不在白名单中，会返回 `target_not_allowed`。

开发、local 和 test 环境可以显式设置：

```yaml
allow_all_public_hosts: true
```

这只会跳过 hostname 白名单，公网地址、端口、重定向、媒体类型和响应大小等安全校验仍然有效。staging 和 production 禁止启用该配置。

## 常见问题

### 登录返回 `csrf_failed`

确保浏览器地址和 `application.base_url` 完全一致。本地开发推荐统一使用：

```text
application.base_url: http://localhost:5173
浏览器地址:           http://localhost:5173
```

不要混用下面这些地址：

```text
localhost 与 127.0.0.1
http://localhost:5173 与 http://localhost:8000
```

它们在浏览器 Cookie 和 Origin 校验中不是同一个来源。

### 后端提示找不到 `backend/config.yaml`

确认命令从仓库根目录执行，并已经复制配置文件：

```bash
cp backend/config.example.yaml backend/config.yaml
```

也可以使用环境变量指定其他配置文件：

```bash
MERA_CONFIG_FILE=/absolute/path/to/config.yaml \
  uv run uvicorn backend.app.main:create_app --factory
```

### Readiness 返回 503

`/api/v1/health/ready` 会同时检查 PostgreSQL 和 Redis。先查看容器状态和日志：

```bash
docker compose ps
docker compose logs postgres redis
```

### 模型请求失败

依次检查 `backend/config.yaml` 中的：

- `llm.model`
- `llm.connection.base_url`
- `llm.connection.api_key`
- `llm.compatibility_profile`

修改配置后需要重启后端。

## 停止本地服务

使用 `Ctrl+C` 停止前端和后端开发服务器。

停止 PostgreSQL 与 Redis 容器：

```bash
docker compose stop postgres redis
```

该命令不会删除数据库和 Redis Volume 中的数据。

## 质量检查

后端：

```bash
uv run ruff check backend
uv run mypy backend/app
uv run pytest
```

前端：

```bash
pnpm --dir frontend typecheck
pnpm --dir frontend test
pnpm --dir frontend build
```

完整 E2E：

```bash
pnpm --dir frontend exec playwright test --config=e2e/playwright.config.ts
```

项目路线、阶段状态和工程规范请阅读：

- [仓库协作规范](AGENTS.md)
- [项目路线图](docs/plans/overview.md)
- [Phase 1 SPEC](docs/specs/phase1/SPEC.md)

