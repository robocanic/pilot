# Phase 1.1 / Plan 07：登录注册 UI、路由守卫与退出交互

## 状态与依赖

- 状态：`completed`
- 前置：P06 completed，session store/HTTP errors/safe redirect API已交接。
- 可与P04/P05并行；P08等待本Plan完成。

## 独占路径

```text
frontend/src/router/index.ts
frontend/src/views/LoginView.vue
frontend/src/views/RegisterView.vue
frontend/src/views/index.ts
frontend/src/components/AppAuthLayout.vue
frontend/src/components/AppLoginForm.vue
frontend/src/components/AppRegisterForm.vue
frontend/src/components/AppShell.vue
frontend/src/components/index.ts
frontend/src/App.vue
frontend/src/styles/global.css
frontend/src/styles/tokens.css
frontend/tests/ui/auth-*.test.ts
frontend/tests/ui/router.test.ts
frontend/tests/ui/workspace.test.ts
frontend/tests/ui/component-interactions.test.ts
```

不修改stores/API/types、后端、依赖、E2E或Docker。

## 冻结输入

- SPEC 12/13的页面、可访问性和错误体验。
- `frontend-auth-golden.json` redirect/state规则。
- `http.md`字段限制和stable error code；客户端不得复刻email语法作为权威。

## 交付物

1. `/login`、`/register`匿名页面；authenticated访问跳`/`。
2. protected route guard在unknown时等待single-flight bootstrap；anonymous带safe redirect去login。
3. labels、autocomplete（email/current-password/new-password/name）、paste支持和可访问错误摘要。
4. 提交pending、防重复、stable error映射；invalid credentials不指示email是否存在。
5. AppShell用户菜单/退出；已认证用户始终显示账号与退出入口。
6. logout成功/全局401回login，403/503保留workspace并显示可重试错误。
7. 响应式/键盘/焦点/对比度符合现有token体系。

## 实施步骤

1. 先写route guard和UI行为tests，使用P06 store Fake/真实Pinia，不裸fetch。
2. auth layout复用语义tokens/Element Plus；不得散落裸颜色。
3. login form trim email仅为体验，password原样传递且允许paste；register显示8–32提示，不要求组合规则。
4. 服务端422 details映射字段；401/409/503提供不泄露且可操作文案。
5. 提交后仅在成功时清password model；失败后也应避免日志/DOM属性暴露，卸载时清表单状态。
6. route redirect消费P06 sanitizer，不直接信任query；登录后跳安全目标或`/`。
7. logout先停当前SSE展示或由lifecycle协调，但服务失败能恢复/保留authenticated workspace状态。
8. 增加keyboard tab、Enter提交、pending禁用、错误焦点/aria-live节流测试。

## 禁止项

- 组件不调用fetch/EventSource、不解析外部JSON、不持久化密码/CSRF。
- 不增加remember-me、改密、忘记密码、邮箱验证或社交登录占位。
- 不在UI暴露admin入口或跨用户能力。
- 不用颜色作为唯一状态，不禁用密码粘贴，不自动规范化密码。
- 不为测试在生产组件添加后门/data；testid只做最小兜底。

## Targeted 验证

```text
pnpm --dir frontend test -- tests/ui/auth-login.test.ts tests/ui/auth-register.test.ts tests/ui/auth-logout.test.ts tests/ui/router.test.ts tests/ui/workspace.test.ts tests/ui/component-interactions.test.ts
pnpm --dir frontend typecheck
pnpm --dir frontend build
```

还运行全部 `pnpm --dir frontend test -- tests/ui`。测试以role/name定位，覆盖unknown loading、anonymous/authenticated guards、safe redirect、pending重复提交、所有stable errors、dev隐藏UI、logout失败保留和键盘焦点。

## 验收与交接

- 报告新增路由/组件/public store调用和可访问性验证。
- 证明页面刷新不闪现受保护内容，且登录/注册成功后状态无需第二次bootstrap。
- P08只补真实浏览器E2E，不在E2E支撑代码绕过认证。

## 实施交接（2026-08-09）

- 新增`/login`与`/register`，router guard在unknown状态等待single-flight bootstrap；anonymous安全跳登录，authenticated访问认证页回到安全redirect或根路径。
- 登录/注册表单使用语义label、email/name/current-password/new-password autocomplete、原样password提交、paste友好、pending防重和可聚焦`role=alert`错误摘要。
- AppShell对所有已认证用户显示账号/退出入口；logout 204/401走P06全局清理，403/503/network保留工作区并给出可重试错误。
- `App.vue`在unknown/503时阻止工作区内容显示并提供bootstrap重试；无有效Session时路由进入login。
- 前端全量`69 passed`且typecheck通过；production build已通过。P08可直接增加真实浏览器纵向场景。
