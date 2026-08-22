# Phase 1 / Plan 15：配置层级重构

> 状态：Completed（2026-08-17）
> 前置：Phase 1 P01/P05/P07/P11、Phase 1.1、Phase 1.2 已完成
> 冻结输入：Phase 1 SPEC 0.7、Phase 1.1 SPEC 0.5、Phase 1.2 SPEC 0.3、对应 contracts

## 目标

将平铺在根级或单个大分组中的配置按实际职责聚合，同时保持全部运行时默认值、安全校验和业务行为不变。

## 修改范围

- `backend/app/common/config.py`、`backend/config*.yaml`
- 配置消费者、Compose 环境变量和对应后端测试
- Phase 1/1.1/1.2 中描述配置契约的文档

## 交付

1. 根节点固定为 `application`、`database`、`redis`、`auth`、`logging`、`llm`、`agent`、`events`。
2. `auth` 按 secrets、cookie、session、password 分组。
3. Agent loop/message limits、Tool defaults 和 Web Fetch 配置统一收敛到 `agent`。
4. SSE heartbeat 与 Redis Stream retention 从原 `sse` 混合组拆入 `events`。
5. 环境变量同步使用完整嵌套路径；不提供旧 key 的隐式兼容分支。

## 禁止项

- 不改变默认值、数值边界、生产安全校验和 Secret 脱敏。
- 不改变 HTTP/SSE wire format、数据库 schema、Tool Definition 或 Agent 行为。
- 不读取真实外部服务，不在测试中使用真实 LLM。

## 验证

```bash
uv run pytest backend/tests/unit/common/test_config.py backend/tests/smoke/test_app.py -q
uv run ruff check backend
uv run mypy backend/app
uv run pytest
docker compose config --quiet
```

## 交接

已完成 Settings、YAML、Compose、Docker 启动命令、应用装配、认证 Adapter 和测试 fixture 的
统一迁移。本地 `backend/config.yaml` 同步更新但继续由 `.gitignore` 排除。旧根级 `tool`、
`web_fetch`、`sse` 和旧环境变量不会被兼容；部署时至少需要迁移：

- `PILOT_LLM__API_KEY` → `PILOT_LLM__CONNECTION__API_KEY`
- `PILOT_AUTH__SESSION_DIGEST_SECRET` → `PILOT_AUTH__SECRETS__SESSION_DIGEST_SECRET`
- `PILOT_AUTH__CSRF_DERIVATION_SECRET` → `PILOT_AUTH__SECRETS__CSRF_DERIVATION_SECRET`
- `PILOT_AUTH__COOKIE_NAME` → `PILOT_AUTH__COOKIE__NAME`
- `PILOT_AUTH__COOKIE_SECURE` → `PILOT_AUTH__COOKIE__SECURE`

实际验证：

```text
uv run pytest backend/tests/unit/common/test_config.py backend/tests/smoke/test_app.py -q
33 passed

uv run ruff check backend
All checks passed!

uv run mypy backend/app
Success: no issues found in 82 source files

env -u ALL_PROXY -u HTTPS_PROXY -u HTTP_PROXY -u all_proxy -u https_proxy -u http_proxy uv run pytest
260 passed

docker compose config --quiet
passed

git diff --check
passed
```
