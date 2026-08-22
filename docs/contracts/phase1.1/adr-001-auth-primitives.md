# ADR-001：本地认证 primitives 与版本行为

> 状态：Accepted
>
> 日期：2026-08-09

## 1. 决策

| 能力 | 依赖/来源 | Manifest 范围 | Spike 锁定版本 |
| --- | --- | --- | --- |
| 密码哈希 | `argon2-cffi` | `>=25.1,<26` | `25.1.0` |
| 邮箱语法/规范化 | `email-validator` | `>=2.3,<3` | `2.3.0` |
| Session | 项目现有 async Redis client + Redis Lua | 项目 lock | Redis `7.4.10` Spike |

`uv.lock` 是实际可复现版本来源。升级上述 major/minor 边界前必须重新执行 golden tests 并修订本 ADR。

## 2. 密码输入语义

- 输入按 Python Unicode code point 计数，范围 8–32。
- 不 trim，不进行 NFC/NFKC 或其他 Unicode normalization；用户输入的原始 Unicode string 就是哈希输入。
- 允许空格、Unicode 和粘贴；拒绝任何 `U+0000`。
- schema/请求大小、长度与 NUL 校验必须在 Argon2 工作前完成。

## 3. Argon2id 参数

实现必须显式构造 `PasswordHasher`，不得依赖库默认值：

| 参数 | 固定值 |
| --- | --- |
| type/version | Argon2id / v=19 |
| `memory_cost` | 19456 KiB |
| `time_cost` | 2 |
| `parallelism` | 1 |
| `hash_len` | 32 byte |
| `salt_len` | 16 byte，真实 hash 由 CSPRNG 随机生成 |

预期 PHC 前缀为 `$argon2id$v=19$m=19456,t=2,p=1$`。成功 verify 后调用 `check_needs_rehash()`。

不存在账号的固定 dummy PHC：

```text
$argon2id$v=19$m=19456,t=2,p=1$MDEyMzQ1Njc4OWFiY2RlZg$gGBk7BXwfeWssjmkdJWL1lFuVMDIh8yDDlEF3FuC4zo
```

它只用于 timing equalization，固定 salt 可以接受；真实密码绝不使用固定 salt。`VerifyMismatchError` 是普通无效凭据；`InvalidHashError` 进入相同客户端错误路径并产生脱敏告警。

## 4. 有界执行器

默认值与生产安全下限：

| 配置 | 默认 | 校验 |
| --- | --- | --- |
| workers | 2 | 1–8 |
| queued jobs | 8 | 0–64 |
| queue wait timeout | 250 ms | 50–5000 ms |
| operation timeout | 10 s | 1–30 s |

- 使用应用拥有的固定大小 executor + 有界 admission semaphore；禁止默认全局 executor 和无界 `to_thread`。
- 排队超时或容量耗尽立即映射 `auth_service_unavailable`。
- async timeout 不能杀死已运行线程；adapter 必须保持 job ownership，在线程完成前不释放并发 permit，并在 lifespan shutdown 有界等待/收集异常。
- 取消等待方不等于取消正在执行的 hash；清理后继续传播 `CancelledError`。

## 5. 邮箱规范化

顺序固定：

1. 去除输入首尾 Unicode whitespace。
2. 调用锁定版本 `validate_email(value, check_deliverability=False)`。
3. 使用返回对象 `.normalized` 作为写入与认证查询值。
4. 以 PostgreSQL `lower(email)` 执行产品级大小写不敏感唯一和查找。

不执行 DNS/SMTP deliverability 检查。产品明确把 local part 也视为大小写不敏感；这是账号标识策略，不声称所有邮件系统都如此。

Spike 观察：`User@Example.COM → User@example.com`；Unicode domain 会转为 IDNA 规范形式；语法错误抛 `EmailSyntaxError`。实现测试不得依赖完整异常文本，只依赖本地稳定错误码。

## 6. Spike 记录

2026-08-09 在临时隔离环境验证：

- `argon2-cffi==25.1.0` 按固定参数生成 Argon2id v19 PHC，正确密码 verify 成功且 `check_needs_rehash=False`；错误密码为 `VerifyMismatchError`，损坏 PHC 为 `InvalidHashError`。
- `email-validator==2.3.0` 的 `.normalized` 行为符合第 5 节。
- Redis `7.4.10` Lua 支持在同一 script 中读取 `TIME` 后执行 hash/expiry 写入；create collision 不覆盖、passive check 不续期、active touch 续期、logout 后 touch 不复活。

## 7. 被拒绝方案

- bcrypt/PBKDF2：不作为新系统默认密码方案；Argon2id 提供明确 memory-hard 参数。
- 自行用 regex 解析邮箱：国际化和边界行为不稳定。
- 在事件循环直接 hash 或使用无界线程池：会阻塞请求或允许资源耗尽。

## 8. 一手资料

- [argon2-cffi 25.1.0 API](https://argon2-cffi.readthedocs.io/en/25.1.0/api.html)
- [email-validator 2.3.0 package documentation](https://pypi.org/project/email-validator/)
- [Redis Lua atomic execution](https://redis.io/docs/latest/develop/programmability/eval-intro/)

## 9. 受控修订

### 2026-08-15

- 按产品裁决删除常见/泄露密码 denylist，不再 vendor、加载或匹配密码列表。
- 保留长度、NUL、Argon2id 和有界执行器规则。
- 按产品裁决将注册和登录密码长度从 15–128 调整为 8–32 Unicode code points。

### 2026-08-17

- 认证配置按 `auth.secrets`、`auth.cookie`、`auth.session`、`auth.password.argon2` 和
  `auth.password.executor` 聚合；参数默认值、安全下限和运行时行为不变。
