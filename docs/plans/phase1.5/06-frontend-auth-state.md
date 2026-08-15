# Phase 1.5 / Plan 06：前端认证协议、状态机与全局失效处理

## 状态与依赖

- 状态：`completed`
- 前置：P01 completed（bootstrap schema字段已冻结）；只消费contracts，可用Fake HTTP独立开发。
- 可与P02/P03并行；P07等待本Plan接口交接。

## 独占路径

```text
frontend/src/types/api.ts
frontend/src/types/validation.ts
frontend/src/types/index.ts
frontend/src/api/http.ts
frontend/src/api/index.ts
frontend/src/stores/session.ts
frontend/src/stores/snapshot.ts
frontend/src/stores/conversation-stream.ts
frontend/src/stores/conversations.ts
frontend/src/stores/messages.ts
frontend/src/stores/index.ts
frontend/src/composables/useAuthLifecycle.ts
frontend/src/composables/index.ts
frontend/tests/auth/**
frontend/tests/streaming/snapshot.test.ts
frontend/tests/ui/conversations-store.test.ts
```

不修改router/views/components/styles、依赖/lock、后端或E2E。

## 冻结输入

- `frontend-auth-golden.json`全部状态/redirect cases。
- `http-golden.json` success/error shape，`http.md` 401/503/CSRF规则。
- CSRF只在内存；session只由HttpOnly cookie管理。

## 交付物

1. AuthenticatedBootstrap/User运行时parser；外部JSON从unknown收窄。
2. HTTP client固定same-origin credentials，authenticated unsafe请求自动加内存CSRF header。
3. session store三态 `unknown/anonymous/authenticated`，原子 user/config/csrf更新。
4. bootstrap/login/register/logout actions及并发single-flight。
5. 全局401 lifecycle：停SSE、清业务stores、清前用户所有snapshot、清auth、safe redirect。
6. 503/network错误保留状态；可重试错误交给UI呈现。
7. safe redirect parser和跨用户snapshot防残留。

## 实施步骤

1. 扩展现有bootstrap parser，不用类型断言替代runtime validation；已认证email必须非空。
2. 重构http transport为typed error，保留现有message/conversation callers；`credentials:"same-origin"`。
3. 从method判断unsafe，只有authenticated且有csrf时加header；login/register不加伪token。
4. session store的bootstrap single-flight避免route并发重复；成功一次性commit，parse/503失败不产生半状态。
5. logout先请求后清理；204清理，401走global流程，403/503/network保持authenticated。
6. 将现有SSE stop/store reset/snapshot API组合为一个幂等auth lifecycle；多个同时401只运行一次并只导航一次。
7. snapshot清理按captured previous user ID扫描Phase1命名空间，不能清其他用户或全站storage。
8. safe redirect只接受单个`/`开头且无`//`、backslash、scheme/control char的站内路径；其余`/`。
9. 用Fake fetch/EventSource与调用序列断言全部golden transitions，不访问真实网络。

## 禁止项

- 禁止 `any`/双重断言/未验证response.json。
- 不把csrf/session/password/full request持久化到Storage/URL/Pinia插件。
- 不在503时登出，不在logout请求前不可逆清状态。
- 不让各业务store分别实现401跳转，必须单一幂等lifecycle。
- 不修改UI/route guard；P07只消费这里的API。

## Targeted 验证

```text
pnpm --dir frontend test -- tests/auth tests/streaming/snapshot.test.ts tests/ui/conversations-store.test.ts
pnpm --dir frontend typecheck
pnpm --dir frontend build
```

测试至少覆盖每个golden transition、parser额外/缺失/错误字段、CSRF header method矩阵、并发bootstrap/401、logout 204/401/403/503/network、snapshot用户隔离和所有redirect fixtures。

## 验收与交接

- 冻结Store public actions/getters和typed HTTP error给P07。
- 报告Phase1调用方适配，无Streaming reducer行为回归。
- 确认所有secret只在允许内存/Cookie边界，无Storage测试残留。

## 实施交接（2026-08-09）

- `ApiClient`现支持bootstrap/register/login/logout，固定same-origin credentials，并只给authenticated unsafe请求附加内存CSRF；401可进入单一全局handler，network/503保持可重试。
- `useSessionStore`冻结为`unknown/anonymous/authenticated`三态，bootstrap single-flight，user/config/csrf原子提交；logout在204后清理，403/503/network保留认证状态。
- `createAuthLifecycle`负责幂等停止SSE、清Conversation/Message/stream状态、按previous user ID清snapshot及安全跳转；safe redirect golden全部覆盖。
- Phase 1调用方已适配新增email/csrf字段；2026-08-15 受控修订后删除auth_mode；前端全量验证通过。
- P07可消费：`session.bootstrap/login/register/logout`、`session.status/isAuthenticated`、`installAuthLifecycle`与`sanitizeRedirect`。
