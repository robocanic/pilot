# Phase 1.2 实施计划总览

> 状态：Completed（2026-08-15）
> 适用规范：`docs/specs/phase1.2/SPEC.md` 0.1

Phase 1.2 只有一个可执行 Plan：

| Plan | 名称 | 产物 | 前置 |
| --- | --- | --- | --- |
| P01 | [Web Fetch Tool](01-web-fetch.md) | Settings、ToolDefinition、HTTPX Adapter、默认 Registry 装配、无网测试 | Phase 1 P13、Phase 1.1 |

不修改数据库、HTTP/SSE wire format、前端或 LangChain 版本。验证使用全仓统一命令。

## 完成交接

- `web_fetch` 已按冻结契约接入默认 Tool Registry，并由 `agent.tools.web_fetch.enabled` 控制是否暴露给模型。
- Handler 使用异步 HTTPX、精确 IDNA host allowlist、全部 DNS 地址公网校验、禁重定向和解压后流式大小限制。
- 无网测试覆盖安全拒绝、HTTP/network 结果、配置装配和两个 Fetch Handler 并行、按 index 提交。
- 本地开发配置已启用 `example.com`、`www.example.com`、`httpbin.org`；提交用示例配置保持默认关闭。
- 2026-08-15 0.2 修订新增非生产环境 `allow_all_public_hosts`；Ruff、mypy strict、47 项定向测试和 257 项后端全量测试全部通过。
- 2026-08-17 0.3 修订将配置迁移至 `agent.tools.web_fetch`，Tool 安全和执行协议不变。
