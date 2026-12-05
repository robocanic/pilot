# 麦芽（Mera） Phase 1.2：Web Fetch Tool 规范

> 状态：Completed（0.3 amendment，2026-08-17）
> 规范版本：0.3
> 前置：Phase 1 Tool 基础设施与并行执行、Phase 1.1 本地账号认证

## 1. 目标

Phase 1.2 新增一个显式注册的 `web_fetch` Tool，允许 Agent 对配置白名单中的公开
HTTP(S) 主机发起无认证 GET，返回受限的文本/JSON/XML 正文。该 Tool 同时作为并行
Tool Handler 的可观察测试能力，但不得为测试向生产代码加入后门或 Fake 分支。

## 2. 范围

- 生产路径提供 `web_fetch` ToolDefinition，并由默认 Agent Runtime 在配置启用时注册。
- 输入只包含 `url`；不允许模型提供 method、headers、cookies、body、proxy 或 TLS 选项。
- 输出包含 `ok`、规范化 URL、HTTP status、media type 和受限 content；可预期策略拒绝返回结构化安全错误。
- 使用 HTTPX AsyncClient，流式读取解压后字节，同时应用 HTTP 超时和 Tool Executor 总超时。
- 自动化测试使用 Fake DNS 和 `httpx.MockTransport`，不访问真实外网。

## 3. 安全约束

- 仅允许 `http` / `https`，且分别仅允许端口 80 / 443；拒绝 userinfo 和 fragment。
- 默认情况下 hostname 必须与 Settings 中的精确 `allowed_hosts` 之一匹配，不支持 wildcard 或后缀匹配。
- development/local/test 可显式设置 `allow_all_public_hosts=true` 跳过 hostname allowlist；staging/production 必须拒绝启用该模式。
- 请求前异步解析全部 IPv4/IPv6 结果，任一地址 `is_global=False` 即拒绝；部署仍必须以网络层 egress policy 作为 DNS rebinding 的第二层防护。
- `follow_redirects=False`；3xx 作为结构化 `redirect_not_followed` 结果返回，不请求 Location。
- `trust_env=False`，不从运行环境继承 HTTP proxy、`NO_PROXY` 或认证信息。
- 发出固定 User-Agent/Accept，不转发用户、Provider 或应用请求 Header。
- 只接受 `text/*`、JSON 和 XML 类 media type；在累计超过 `max_response_bytes` 时立即停止读取。
- Tool Result 和日志不包含原始异常、DNS 细节、响应 headers 或未受限正文。

## 4. 非目标

- 不执行 JavaScript，不提供 DOM、截图、搜索、爬虫、robots 调度或浏览器会话。
- 不支持 POST/PUT/DELETE、上传、认证、Cookie、自定义 Header、代理、客户端证书或自定义 CA。
- 不将正文持久化为 Artifact，不新增数据库表或 HTTP API。
- 不在单元/集成测试中访问真实站点。

## 5. 完成定义

- `agent.tools.web_fetch` 能显式启用/关闭 Tool；启用时必须有非空精确主机白名单，或在非生产环境显式设置 `allow_all_public_hosts=true`。
- 默认 Runtime 在启用时只注册一个 `web_fetch`，关闭时不暴露该 Tool。
- 成功、HTTP 非 2xx、redirect、非白名单、非公网 DNS、非文本 media type、过大响应、timeout 与网络异常均有无网测试。
- 两个 `web_fetch` 调用可被现有 ParallelToolBatch 并行调度，结果仍按 Tool Call index 提交。
- `uv run ruff check backend`、`uv run mypy backend/app`、`uv run pytest` 通过。
