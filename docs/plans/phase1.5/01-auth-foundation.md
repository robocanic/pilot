# Phase 1.5 / Plan 01：认证基础、依赖与密码 primitives

## 状态与依赖

- 状态：`completed`
- 前置：无；以 Phase 1 完成代码为基线。
- 可与其他工作并行：否。P02/P03/P06 等本 Plan 验证并交接后再开始。

## 独占路径

```text
pyproject.toml
uv.lock
backend/config.example.yaml
backend/app/common/config.py
backend/app/auth/__init__.py
backend/app/auth/contracts.py
backend/app/auth/models.py
backend/app/auth/email.py
backend/app/auth/passwords.py
backend/tests/unit/auth/**
backend/tests/unit/common/test_config.py
```

不修改 DB、migration、Redis、Router、Service、前端、Compose 或 SPEC/contracts。

## 冻结输入

- `adr-001-auth-primitives.md` 全部参数和版本。
- `decisions.md` D01/D03/D06/D09。
- password规则：8–32 code points、不 trim/normalization、拒绝 NUL。
- 两个 secret 独立；production HTTPS/secure host Cookie 与 local HTTP Cookie 边界。

## 交付物

1. 加入 `argon2-cffi>=25.1,<26`、`email-validator>=2.3,<3` 并更新 lock；不得升级无关依赖。
2. 新建强类型 auth models/Ports：PasswordHasher、SessionStore、TokenCodec 所需输入输出和稳定内部错误；Port 不依赖 FastAPI/SQLAlchemy/Redis。
3. EmailNormalizer adapter，严格使用 `.normalized`/`check_deliverability=False`。
4. PasswordPolicy 执行长度与 NUL 校验。
5. 显式参数 Argon2id adapter与 dummy verify；PHC不进入 repr/log。
6. 应用拥有的有界 hash executor，具备 admission、queue timeout、operation timeout、shutdown/cancellation所有权。
7. `AuthSettings` 及嵌套配置：mode、2 secrets、cookie、TTL、Argon2、executor；跨字段环境校验。

## 实施步骤

1. `rg` 现有 Settings/provider/error 模式，扩展而不复制。
2. 更新依赖和 lock，确认解析出的版本仍满足 ADR；记录实际版本。
3. 定义无 `Any` 的 Pydantic models/Protocols；敏感值使用 `SecretStr` 或自定义 redacted repr。
4. 实现 email/password纯规则并为每个边界写表驱动测试。
5. 实现 Argon2 adapter和 bounded executor；用 event/barrier证明排队、超时、取消和 shutdown，不使用 sleep。
6. 扩展 Settings。测试 production拒绝 HTTP/non-Secure/example/equal secrets及不安全 Argon2/TTL；所有环境统一密码认证。
7. 运行验证并写交接，给 P02/P03冻结 import paths。

## 禁止项

- 不实现注册/login/router。
- 不记录明文、PHC、email或 secret；不使用默认 executor/无界 `to_thread`。
- 不为以后改密、MFA/OIDC添加字段或 Port。
- 不弱化 mypy/Ruff或用裸 ignore。

## Targeted 验证

```text
uv run pytest backend/tests/unit/auth backend/tests/unit/common/test_config.py -q
uv run ruff check backend/app/auth backend/app/common/config.py backend/tests/unit/auth backend/tests/unit/common/test_config.py
uv run mypy backend/app
```

还必须执行 `uv run pytest backend/tests/unit/common -q`。测试至少覆盖正确/错误/损坏 PHC、dummy路径、rehash判定、Unicode/space/NUL/长度、email规范化、executor容量/取消、所有配置矩阵和 sensitive repr。

## 验收与交接

- lock/依赖可复现；无外部网络运行依赖。
- event loop不直接执行 hash；executor shutdown无泄漏任务。
- Settings错误在启动时失败并不回显 secret。
- 报告 auth Port/import path和实际版本后，P02/P03/P06可开始。

## 实施交接（2026-08-09）

- 锁定 `argon2-cffi==25.1.0`、`email-validator==2.3.0`；2026-08-15 受控修订后删除 vendored denylist。
- 冻结 import 边界：`backend.app.auth` 导出 PasswordHasher/SessionStore/TokenCodec Ports与认证值；P02只消费认证值，P03实现Session Port。
- `AuthSettings` 已加入 Settings；2026-08-15 受控修订后删除旧 development 字段与 `auth.mode`。
- 实际验证：`uv run pytest backend/tests/unit/auth backend/tests/unit/common -q`（46 passed）；P01 Ruff通过；`uv run mypy backend/app`通过。
