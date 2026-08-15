# Phase 1.5 冻结契约索引

> 状态：Frozen for implementation
>
> 冻结日期：2026-08-09
>
> 输入：`docs/specs/phase1.5/SPEC.md`

本目录把 Phase 1.5 的安全边界和跨层行为冻结为实现输入。SPEC 定义范围和完成定义；本目录定义精确算法、字段、状态与 golden fixtures。发生冲突时必须停止实现并受控修订，不能在代码中形成第二套协议。

## 契约文件

| 文件 | 冻结内容 |
| --- | --- |
| `decisions.md` | 研究结论、开发模式、失败语义和跨存储裁决 |
| `adr-001-auth-primitives.md` | 依赖版本、密码参数、邮箱规则与有界执行器 |
| `database.md` | User 迁移、索引、投影、Repository 与事务协议 |
| `redis.md` | Session、token、Lua 与 TTL 协议 |
| `http.md` | 路由、schema、Cookie、CSRF、错误和缓存协议 |
| `http-golden.json` | HTTP request/response/error fixtures |
| `cookie-golden.json` | Cookie set/clear fixtures |
| `csrf-golden.json` | 同源、Fetch Metadata、content type 与 token 决策表 |
| `redis-golden.json` | Redis Session key/value 与 Lua 状态 fixtures |
| `frontend-auth-golden.json` | 前端认证状态机、跳转与全局 401 fixtures |

## 解释优先级

1. `SPEC.md` 的范围、非目标和安全下限。
2. 本目录 Markdown 中的精确协议。
3. 本目录 golden JSON 中的示例与测试向量。
4. Plan 只拆工作，不得改写协议。

如果 Markdown 与 JSON 不一致，视为 contract 缺陷，必须同时修订后才能继续。所有 JSON fixture 必须通过 `python3 -m json.tool`。

## 实现门槛

- 必须锁定 ADR 中的依赖版本范围，并由 `uv.lock` 固定实际版本。
- PostgreSQL 原生约束和 Redis Lua 行为必须用真实服务验证。
- 所有外部 JSON 继续使用 `extra="forbid"` 的 Pydantic v2 schema；ORM 不进入 API。
- session、CSRF、密码和哈希不得进入日志、Tracing 或错误。
- 任何降低密码、Cookie、CSRF、Origin、TTL 或 secret 分离要求的变更都必须先修订 SPEC 与 contracts。
