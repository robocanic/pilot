# Phase 1.5 / Plan 04：AuthenticationService 业务编排

## 状态与依赖

- 状态：`completed`
- 前置：P02、P03 completed；Repository/Ports/Lua结果已交接。
- 可与已启动的P07前端UI并行；不与P05后端集成并行修改Service。

## 独占路径

```text
backend/app/services/authentication.py
backend/tests/services/test_authentication.py
backend/tests/fakes/auth.py
backend/tests/integration/auth/test_authentication_service.py
```

不修改 Router/schema/cookie、DB/Redis adapter实现、main、frontend。

## 冻结输入

- `database.md`事务状态机、`redis.md` Session Lua。
- `http.md`业务结果和错误分类（Service返回内部typed result/error，不依赖HTTP）。
- `decisions.md` D06–D13。

## 交付物

1. 强类型 `AuthenticationService`：register、login、logout、active authenticate、passive authenticate。
2. register跨store次序与补偿；login dummy路径、二次recheck、rotation、optional CAS rehash。
3. logout条件语义和normal User复核/deleted Session清理。
4. 可控Fake与失败矩阵unit tests；真实PG+Redis service integration tests。

## 实施步骤

1. 定义Service输入/输出，不接受Request/Response/Cookie对象；token是仅限边界的redacted value。
2. register先policy/hash，再短PG transaction + Redis create + commit；逐点注入失败验证rollback/DEL。
3. login先lookup/dummy verify；正确密码二次事务读取hash/status，原子rotate。
4. 正确登录若needs rehash，生成新hash并CAS；失败只告警，不改变登录结果。不得在DB transaction内verify。
5. active authenticate调用active touch再normal User加载；passive版本不touch。deleted/missing User best-effort revoke并auth_required。
6. logout区分missing/malformed/missing Redis、valid和Redis failure；CSRF/Origin由P05边界处理，但Service暴露验证所需session结果。
7. 用脚本化Fake覆盖每个操作顺序和调用次数；用events验证并发/取消，不用sleep。
8. 真实integration证明注册/登录/旋转/退出/过期/邮箱并发闭环，不启动HTTP。

## 禁止项

- Service不得依赖FastAPI、Request/Response或Set-Cookie。
- 不吞补偿错误；主错误保留异常链，补偿错误仅脱敏记录。
- 不将Redis failure映射invalid_credentials/auth_required。
- 不在账号不存在时跳过Argon2；不对失败密码rehash。
- 不取消Agent loop，不清Conversation/Message。

## Targeted 验证

```text
uv run pytest backend/tests/services/test_authentication.py backend/tests/integration/auth/test_authentication_service.py -q
uv run ruff check backend/app/services/authentication.py backend/tests/services/test_authentication.py backend/tests/fakes/auth.py
uv run mypy backend/app
```

另跑P01–P03 auth/DB/Redis tests。失败矩阵至少包括hash admission/timeout、unique conflict、Redis create、PG commit、recheck mismatch、rotation collision、rehash CAS false/error、Redis unavailable、deleted User、logout missing/valid。

## 验收与交接

- 报告每个公开method、transaction ownership、内部error taxonomy和补偿结果。
- Service tests证明日志/repr不含password/email/hash/token。
- P05只做HTTP/security映射和DI，不重写业务顺序。

## 实施交接（2026-08-09）

- `AuthenticationService`已实现register/login/logout与active/passive authenticate；2026-08-15 受控修订后删除development Session；不依赖FastAPI。
- register按hash→PG flush→Redis issue→commit执行，commit/后续失败补偿revoke；login包含dummy verify、二次PHC复核、原子rotation和optional CAS rehash。
- HTTP adapter可映射typed failures：`InvalidCredentials`、`AuthenticationRequired`、`RegistrationEmailUnavailable`、`DisplayNameInvalid`，infra继续使用`AuthServiceUnavailable`。

### 受控修订（2026-08-15）

- `AuthenticationService.register/login` 不再接受 client identifier，也不调用认证限流 Port。
- P01–P04后端认证/DB/Redis回归64 passed；P04 Ruff和全后端mypy通过。
