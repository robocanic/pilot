# Phase 1.1 Redis 契约

> 状态：Frozen for implementation
>
> 支持基线：单 Redis endpoint；Phase 1.1 不声明 Redis Cluster 支持

## 1. Token 与 Key

- session token：`secrets.token_bytes(32)`，无 padding base64url 编码，Cookie 字符串固定 43 ASCII 字符。
- 解码只接受 canonical 43 字符 base64url alphabet；错误长度、字符、padding 或解码后非 32 byte 均视为无效 cookie，不访问 Redis。
- session digest：`HMAC-SHA256(session_digest_secret, b"mera-session-v1\0" + raw_token)`，lowercase 64-char hex。
- Session key：`mera:auth:session:v1:<digest_hex>`。
- 原始 token 或 CSRF token 不得成为 Redis key/value 或日志内容。

## 2. Session Hash schema

Redis type 固定 Hash，字段和值均为 ASCII：

| Field | Value |
| --- | --- |
| `schema_version` | `1` |
| `user_id` | positive decimal integer string |
| `created_at_ms` | Redis UTC Unix milliseconds |
| `last_seen_at_ms` | Redis UTC Unix milliseconds |
| `absolute_expires_at_ms` | `created_at_ms + absolute_ttl_ms` |

任何缺字段、额外字段、非 canonical integer、schema 不支持、时间关系非法都视为 corrupt：best-effort `DEL`，返回 invalid session，并记录不含 key/value 的计数型告警。

## 3. Session Lua API

所有 script 用 Redis `TIME` 获取 `now_ms`，使用 `PEXPIRE`。返回稳定数组，首项为状态字符串。

### `create_or_rotate(new_key, old_key_or_empty, user_id, idle_ms, absolute_ms)`

1. 校验 TTL 参数正整数且 `absolute_ms >= idle_ms`（应用配置也先校验）。
2. 若 `EXISTS new_key`，返回 `{"collision"}`，不删除 old key。
3. 写入完整 hash；`ttl=min(idle_ms, absolute_expires_at_ms-now_ms)`，若非正则不写入并返回 `{"expired"}`。
4. 设置 PEXPIRE；若设置失败，删除 new key并返回 script error。
5. new key完成后，若 old key非空且不同，`DEL old_key`。
6. 返回 `{"created", ttl_ms_string}`。

调用方 collision 最多重新生成 token 3 次，仍冲突则 `503`。registration 传空 old key。

### `active_touch` / `passive_check`（2026-12-05 F10 合并为参数化校验脚本 `check_session.lua`）

- 两种模式共享同一套 Hash 结构、TTL 与时间关系校验，消除脚本漂移；对有界 NTP 壁钟回拨（`0 < last_seen_at_ms - now_ms <= 5000` ms）将有效时间钳位至 `last_seen_at_ms`，仅对超出容忍阈值的异常未来时间判为 `corrupt` 并删除。
- **active 模式**：
  - key 不存在：`{"missing"}`；corrupt：删除后 `{"corrupt"}`；`effective_now >= absolute_expires_at_ms`：删除后 `{"expired"}`。
  - `remaining=min(idle_ms, absolute-effective_now)`；原子 `PEXPIRE`。
  - 仅当 `effective_now-last_seen >= write_interval_ms` 才更新 `last_seen_at_ms`，但每次合法 active touch 都可以续 TTL。
  - 返回 `{"valid", user_id, remaining_ms, last_seen_updated_0_or_1}`；fixture 所列公开 adapter 状态必须一致。
- **passive 模式**：
  - 执行同样 schema/absolute 校验，但绝不 HSET/PEXPIRE。返回 `valid/missing/corrupt/expired` 与 user ID/当前 PTTL。用于 SSE；PTTL<=0 视为 invalid。

### `revoke(key)`

使用 `DEL`；返回 deleted count。key 不存在仍是成功。Redis command error 才是 `503`。

## 4. TTL 默认值

| 参数 | 值 |
| --- | --- |
| idle | 43,200,000 ms（12h） |
| absolute | 604,800,000 ms（7d） |
| last-seen write interval | 300,000 ms（5m） |

Redis key eviction/flush 等同 revoked/expired，不从 Cookie 重建。部署需使用避免主动淘汰有效 Session 的容量和 maxmemory policy；所有写入必须有 TTL。

## 5. Timeout/故障

所有 Redis Session 调用有配置的连接/operation timeout。RedisError、timeout、取消之外的 adapter failure映射
内部 unavailable；取消在清理后继续抛出。`missing/expired/revoked` 是 `401`，`corrupt` 是 `401` + 安全告警，
连接故障是 `503` 且浏览器不得被要求清 Cookie。
