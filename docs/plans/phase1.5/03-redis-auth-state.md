# Phase 1.5 / Plan 03：Redis Session 与 CSRF

## 状态与依赖

- 状态：`completed`
- 前置：P01 completed，Settings/Auth Ports已冻结。
- 可与 P02、P06 并行；独占 auth Redis adapters和对应tests。

## 独占路径

```text
backend/app/auth/sessions.py
backend/app/auth/lua/**
backend/tests/unit/auth/test_tokens.py
backend/tests/integration/auth/test_redis_sessions.py
backend/tests/integration/auth/conftest.py
```

不修改 DB、Service、HTTP、main、frontend、Compose、依赖或 P01 contracts/models，除非受控回到P01。

## 冻结输入

- `redis.md` 和 `redis-golden.json`。
- `cookie-golden.json` 的 token shape。
- `decisions.md` D02–D05、D08。

## 交付物

1. canonical session token codec、HMAC key digest和CSRF derivation；2 secrets用途不混用。
2. Redis Hash Pydantic边界与 create/rotate、active touch、passive check、revoke Lua adapters。
3. Fake ports用于P04纯service tests；Fake放测试目录。
4. 真实Redis原子性、TTL、故障和并发测试。

## 实施步骤

1. 实现严格43字符codec；非canonical输入在Redis前拒绝。HMAC消息含冻结domain separators。
2. 实现CSRF派生/恒定时间校验，不把CSRF字段写入Redis。
3. 将Lua保存为包内静态资源或常量并用SHA/script cache安全加载；NOSCRIPT可重载一次。
4. 实现Redis server `TIME`基础的schema/TTL状态；missing/logout后绝不复活。
5. 实现create collision最多3次重试所需adapter结果，old key仅在new key成功后删除。
6. 以真实Redis并发触发collision/touch/logout；通过barrier证明原子结果。
7. 注入Redis连接错误/timeout，确认内部 unavailable与missing分类不同。

## 禁止项

- 不保存原始session/CSRF；不记录完整key/value。
- 不以应用时间裁决Session expiry；不使用非原子GET后SET续期。
- 不在passive SSE check刷新TTL。
- 不支持Redis Cluster或多session管理。
- 不用mock替代最终Redis行为测试。

## Targeted 验证

```text
uv run pytest backend/tests/unit/auth/test_tokens.py backend/tests/integration/auth -q
uv run ruff check backend/app/auth/sessions.py backend/tests/integration/auth
uv run mypy backend/app
```

真实 Redis测试至少覆盖golden全部状态、TTL上限、last-seen节流、passive不变、绝对过期删除、corrupt删除、collision保旧与rotate删旧。

## 验收与交接

- 报告Redis版本、script返回shape、key namespace和故障映射。
- P04只通过Ports使用adapter，不复制Lua/token逻辑。
- Redis flush后只导致401重新登录；Redis断连必须是503，这两个场景均有测试。

## 实施交接（2026-08-09）

- Redis `7.4.10`验证通过；Session key namespace为 `pilot:auth:session:v1:`，Hash fields与Lua返回shape严格遵循contract。
- `HmacTokenCodec`冻结43字符token、session HMAC和CSRF derivation；`RedisSessionStore`使用Redis script cache自动处理NOSCRIPT。
- 真实Redis与token targeted suite通过；Ruff及全后端mypy通过。连接故障映射unavailable，missing/expired保持独立状态。

### 受控修订（2026-08-15）

- 按产品裁决删除认证限流 adapter、Lua、可信客户端 IP helper、配置与对应测试；P03仅保留 Redis Session/CSRF。
