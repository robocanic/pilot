# Phase 1.2 / Plan 01：Web Fetch Tool

> 状态：Completed（0.2 amendment，2026-08-15）
> 前置：Phase 1.2 SPEC 0.1 与 `docs/contracts/phase1.2/web-fetch.md`
> 修改范围：`backend/app/agent/tools/**`、`backend/app/common/config.py`、`backend/app/main.py`、配置示例、对应后端测试和 Phase 1.2 文档

## 交付

1. 新增 `WebFetchSettings`，冻结 enabled、精确 allowed hosts、request timeout 和 response byte limit。
2. 新增 `create_web_fetch_tool(...)`，使用 HTTPX AsyncClient 和可注入 DNS/transport 测试边界。
3. 实现 URL/host/IP/redirect/media type/stream size 安全检查与稳定输出。
4. 默认 Runtime 仅在 enabled 时注册 Tool。
5. 在开发配置启用 `example.com`、`www.example.com` 和 `httpbin.org` 作为测试白名单。

## 禁止项

- 不访问真实外网进行自动化测试。
- 不允许模型控制 Header、Cookie、认证、method、body、proxy、redirect 或 TLS。
- 不回传响应 headers、原异常、DNS 详情、二进制正文或超限正文。
- 不修改 Tool Executor 现有安全/错误语义，不添加数据库或前端能力。

## 验证

```bash
uv run pytest backend/tests/agent/tools/test_web_fetch.py -q
uv run pytest backend/tests/unit/common/test_config.py backend/tests/smoke/test_app.py -q
uv run ruff check backend
uv run mypy backend/app
uv run pytest
```

必须用 Fake DNS、MockTransport 和 event/barrier 覆盖安全与并发路径。

## 完成交接

实现入口：

- `backend/app/agent/tools/web_fetch.py`：ToolDefinition、异步 DNS、HTTPX Adapter 与策略输出。
- `backend/app/common/config.py`：`WebFetchSettings` 及精确 IDNA host 规范化。
- `backend/app/main.py`：默认 Runtime 的条件注册。
- `backend/tests/agent/tools/test_web_fetch.py`：全无网的行为、安全与并发验证。

实际验证（2026-08-15）：

```text
uv run pytest backend/tests/agent/tools/test_web_fetch.py backend/tests/unit/common/test_config.py backend/tests/smoke/test_app.py -q
43 passed

uv run ruff check backend
All checks passed!

uv run mypy backend/app
Success: no issues found in 82 source files

env -u ALL_PROXY -u HTTPS_PROXY -u HTTP_PROXY -u all_proxy -u http_proxy -u https_proxy uv run pytest
253 passed
```

已知部署边界：应用层 DNS 校验与实际连接之间仍存在 DNS rebinding 的 TOCTOU 窗口；生产环境必须继续使用网络层 egress policy 限制私网、metadata endpoint 和非授权目的地。

## 0.2 修订（2026-08-15）

- 新增 `allow_all_public_hosts`，默认关闭；开启后只跳过精确 hostname allowlist。
- staging/production 禁止开启；原有 DNS 公网检查及其他安全边界保持不变。
- 补充配置、任意公网 host 成功和任意 host 私网解析仍被拒绝的测试。

0.2 实际验证：

```text
uv run pytest backend/tests/agent/tools/test_web_fetch.py backend/tests/unit/common/test_config.py backend/tests/smoke/test_app.py -q
47 passed

uv run ruff check backend
All checks passed!

uv run mypy backend/app
Success: no issues found in 82 source files

env -u ALL_PROXY -u HTTPS_PROXY -u HTTP_PROXY -u all_proxy -u http_proxy -u https_proxy uv run pytest
257 passed
```

## 0.3 修订（2026-08-17）

- Web Fetch 配置从根级 `web_fetch` 迁移至 `agent.tools.web_fetch`。
- 不保留旧配置别名；旧 key 由 Settings 的 `extra="forbid"` 拒绝。
- Tool Definition、出站安全策略和运行时执行协议均不变。
