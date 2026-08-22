# Phase 1.2 Web Fetch 冻结契约

## Tool Definition

```text
name: web_fetch
description: Fetch one allowlisted public HTTP(S) text resource with a GET request.
arguments: {"url": "https://example.com/path?query=value"}
```

arguments 为 `extra="forbid"` 的 Pydantic Model，`url` 长度上限 2048。

## Host policy 配置

配置路径固定为 `agent.tools.web_fetch`。

- `allow_all_public_hosts=false`（默认）：hostname 必须精确匹配 `allowed_hosts`。
- `allow_all_public_hosts=true`：跳过 hostname allowlist，但仍必须通过协议、端口、全部 DNS 地址公网性、redirect、media type、timeout 和大小检查。
- `allow_all_public_hosts=true` 只允许 development/local/test；staging/production 配置校验必须失败。
- allow-all 模式启用时 `allowed_hosts` 可以为空；若同时提供，allow-all 优先。

## 成功输出

```json
{
  "ok": true,
  "url": "https://example.com/path?query=value",
  "status_code": 200,
  "media_type": "text/html",
  "content": "..."
}
```

HTTP 4xx/5xx 代表“请求已完成”，仍以 `ok=true` 返回状态和受限正文，不调用
`raise_for_status()`。

## 可预期拒绝输出

```json
{
  "ok": false,
  "error": {
    "code": "target_not_allowed",
    "message": "The requested URL is not allowed."
  }
}
```

稳定 code：

- `invalid_url`
- `target_not_allowed`
- `target_not_public`
- `redirect_not_followed`
- `unsupported_content_type`
- `response_too_large`

HTTPX timeout 转换为 `TimeoutError`，由现有 Tool Executor 输出 `tool_timeout`。其他网络/基础设施异常
交由 Tool Executor 输出 `tool_execution_failed`，不暴露原异常。

## 框架与安全裁决

- HTTPX 官方支持 AsyncClient timeout、streaming 和 MockTransport；实现使用它们分别控制 I/O、解压后大小和无网测试。
- HTTPX 默认不跟随 redirect，本 Tool 仍显式设置 `follow_redirects=False`。
- OWASP SSRF 指南建议协议/主机 allowlist、禁止自动 redirect、检查所有 DNS 结果并配合网络层防护；本 Tool 按此冻结。

参考：

- https://www.python-httpx.org/advanced/timeouts/
- https://www.python-httpx.org/quickstart/#streaming-responses
- https://www.python-httpx.org/advanced/transports/
- https://cheatsheetseries.owasp.org/cheatsheets/Server_Side_Request_Forgery_Prevention_Cheat_Sheet.html
- https://docs.python.org/3/library/ipaddress.html
- https://docs.python.org/3/library/asyncio-eventloop.html#asyncio.loop.getaddrinfo
