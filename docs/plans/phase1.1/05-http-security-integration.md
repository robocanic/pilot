# Phase 1.1 / Plan 05：HTTP 安全边界与后端应用装配

## 状态与依赖

- 状态：`completed`
- 前置：P04 completed；Service/API结果和errors已交接。
- P07可并行；P08必须等待本Plan完成。

## 独占路径

```text
backend/app/schemas/auth.py
backend/app/schemas/system.py
backend/app/schemas/__init__.py
backend/app/api/v1/auth.py
backend/app/api/v1/system.py
backend/app/api/v1/events.py
backend/app/api/v1/conversations.py
backend/app/api/v1/messages.py
backend/app/api/dependencies.py
backend/app/api/errors.py
backend/app/api/router.py
backend/app/services/streaming.py
backend/app/services/loop_recovery.py
backend/app/db/repositories/conversations.py
backend/app/main.py
backend/tests/unit/api/**
backend/tests/integration/http/**
backend/tests/integration/test_sse_redis.py
backend/tests/services/test_loop_recovery.py
backend/tests/smoke/test_app.py
```

若实现需要小型 `backend/app/api/security.py` 或 `current_user.py`，属于本Plan。不得改DB/Redis/AuthenticationService内部、frontend、Docker/Compose。

## 冻结输入

- `http.md` 及 HTTP/Cookie/CSRF golden fixtures。
- `frontend-auth-golden.json` 所依赖401/503差异。
- `decisions.md` D06、D12–D15。

## 交付物

1. strict request/response schemas、auth router、no-store和稳定错误映射。
2. Cookie set/clear policy；Origin/Referer、Fetch Metadata、JSON content-type和CSRF统一guard。
3. Session-backed CurrentUserProvider替换开发身份；bootstrap 只接受既有有效 Session。
4. 保护所有现有Conversation/Message/SSE接口；unsafe资源操作要求CSRF。
5. SSE每heartbeat/passive边界重校验，不续Session；revoke后最多一个heartbeat结束。
6. lifespan恢复改为all-users内部流程，不授予HTTP跨用户权。
7. 完整OpenAPI/HTTP integration tests。

## 实施步骤

1. 先为所有golden fixtures建立schema/parameterized contract tests，确认现有error envelope形状。
2. 实现body上限、content type和same-origin guard；使用结构化URL origin比较，不能字符串prefix。
3. 实现cookie parser/set/clear。只接收唯一配置cookie名；malformed不送Redis。
4. 装配AuthenticationService results到201/200/204和稳定errors；所有auth响应no-store。
5. logout按HTTP决策表：valid Session才需CSRF；403不delete/clear；Redis failure 503不clear。
6. 将CurrentUserProvider替为Session实现。401可clear invalid cookie；503不clear。
7. 给Conversation/Message unsafe routes统一加入origin+CSRF依赖，验证依赖顺序早于业务写。
8. SSE捕获原始token的受控opaque handle，heartbeat调用passive authenticate；401/revoke后结束连接，Redis failure按现有SSE稳定终止策略脱敏处理。
9. 所有环境暴露 auth routes；无 Session bootstrap 返回401，写操作统一执行同源与CSRF规则。
10. 把loop recovery改为全局扫描/修复；保留Repository tenant filters。
11. 更新DI/lifespan/main并测试shutdown取消/资源所有权。生成OpenAPI并断言security endpoints/schema无hash/token字段。

## 禁止项

- Router不写SQL/Redis或密码逻辑；Service不接触Response。
- 不添加header选user、wildcard CORS、Bearer/JWT/localStorage token。
- 不因Redis故障清Cookie或返回401；不因logout取消Agent任务。
- SSE passive check不touch TTL；admin不获得跨用户权限。
- 不在日志/error/OpenAPI example暴露password/hash/session token/full email。

## Targeted 验证

```text
uv run pytest backend/tests/unit/api backend/tests/integration/http backend/tests/integration/test_sse_redis.py backend/tests/services/test_loop_recovery.py backend/tests/smoke/test_app.py -q
uv run ruff check backend/app/api backend/app/schemas backend/app/main.py backend/tests/unit/api backend/tests/integration/http
uv run mypy backend/app
```

再跑 `uv run pytest backend/tests/integration/phase1_backend -q`。必须覆盖所有CSRF golden、set/clear cookie exact attributes、401/403/409/422/503、multi-user isolation、logout幂等、SSE revoke边界和all-user recovery。

## 验收与交接

- 输出OpenAPI变化摘要、路由认证分类、heartbeat上限和实际cookie headers。
- 证明同源/CSRF在业务写前失败，403无副作用，503不清理客户端状态。
- P08可消费真实API做E2E，不在P08重新定义协议。

## 实施交接（2026-08-09）

- 已交付 register/login/logout/bootstrap、严格schema、4 KiB认证body上限、同源/Fetch Metadata/JSON/CSRF guard、精确set/clear Cookie以及401/403/409/422/429/503稳定映射；认证响应统一`Cache-Control: no-store`。
- CurrentUser已替换为Redis Session-backed provider；2026-08-15 受控修订后bootstrap不再自动签发Session，受保护unsafe接口统一校验CSRF。
- SSE在每个读取/heartbeat边界调用passive authenticate，不刷新Session TTL；Session撤销或认证依赖故障均稳定终止连接。
- lifespan启动恢复改为内部all-users扫描，不新增跨用户HTTP能力；为此在本Plan路径清单中显式追加了`ConversationRepository`内部恢复查询。
- Targeted验收：`53 passed`；`uv run ruff check`（P05范围）与`uv run mypy backend/app`均通过。P08可直接消费冻结HTTP协议做真实纵向E2E。
