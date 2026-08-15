# Phase 1.5 HTTP、Cookie 与 CSRF 契约

> 状态：Frozen for implementation
>
> Prefix：`/api/v1`

## 1. 路由

| Method/path | Auth | CSRF | Success |
| --- | --- | --- | --- |
| `POST /auth/register` | anonymous | origin + JSON | `201` body + set Cookie |
| `POST /auth/login` | anonymous | origin + JSON | `200` body + set Cookie |
| `POST /auth/logout` | conditional | origin；valid Session再验 token | `204` empty + clear Cookie |
| `GET /bootstrap` | required | none | `200` body |

现有 Conversation/Message/SSE 路由全部要求 Session。所有受保护 unsafe API增加 origin + CSRF；SSE 使用 passive session validation。

所有环境都暴露 register/login/logout；health live/ready 保持匿名。

## 2. Request schema

所有 body schema `extra="forbid"`：

```text
RegisterRequest(email: str, display_name: str, password: str)
LoginRequest(email: str, password: str)
```

- JSON request body 上限 4 KiB，在解析/哈希前执行。
- email 原始输入最多 320 code points；规范化后必须满足 validator 结果。
- display name trim 后 1–200 code points。
- password 规则由 ADR-001 冻结。
- logout 无 body；携带非空 body 或 Content-Type 不合约返回 `422 request_validation_failed`。

## 3. Success response

register/login/bootstrap 共用 `AuthenticatedBootstrapResponse`：

```json
{
  "user": {
    "id": "42",
    "email": "user@example.com",
    "display_name": "Pilot User",
    "role": "user"
  },
  "csrf_token": "43-char-base64url-token",
  "config": {
    "max_message_length": 32768
  }
}
```

`user.id` 是十进制字符串，已认证用户的 `email` 必须非空。响应不得含 status、password hash、session token/expiry、Redis key或内部 role policy。

## 4. Error envelope

沿用项目统一 envelope/request ID，只冻结 code/status/message：

| Status | code | message |
| --- | --- | --- |
| 401 | `auth_required` | `Authentication is required.` |
| 401 | `invalid_credentials` | `The email or password is invalid.` |
| 403 | `csrf_failed` | `The request could not be verified.` |
| 409 | `email_unavailable` | `This email address is unavailable.` |
| 422 | `request_validation_failed` | 沿用现有通用文案和字段 details |
| 503 | `auth_service_unavailable` | `Authentication is temporarily unavailable.` |

错误不区分账号/session/CSRF失败细节，不回显 email/password/token/IP/Redis异常。认证错误也携带现有 request ID。

## 5. Cookie policy

### Production HTTPS

```text
Set-Cookie: __Host-pilot_session=<43-char-token>; Path=/; Secure; HttpOnly; SameSite=Strict
```

### Local HTTP

```text
Set-Cookie: pilot_session=<43-char-token>; Path=/; HttpOnly; SameSite=Strict
```

两者都是 browser-session cookie，不设置 Domain/Max-Age/Expires。clear 响应使用同名同 Path/Secure/HttpOnly/SameSite，并设置 `Max-Age=0; Expires=Thu, 01 Jan 1970 00:00:00 GMT`。生产配置强制 `__Host-` + Secure + HTTPS base URL。

## 6. CSRF / same-origin pipeline

unsafe method固定为 POST/PUT/PATCH/DELETE，按以下顺序失败关闭：

1. 若有 body，Content-Type 必须精确解析为 `application/json`（参数只允许 charset=utf-8）；logout/现有 bodyless DELETE 不要求 Content-Type。
2. `Sec-Fetch-Site` 若存在只接受 `same-origin`；`same-site`、`cross-site`、`none`、未知值拒绝。缺失进入下一步而非自动失败。
3. `Origin` 存在时必须是单一、合法 origin，并与 `application.base_url` 的 `(scheme,host,effective-port)` 精确相等；`null` 拒绝。
4. Origin 缺失时解析 `Referer` 并比较 origin；两者都缺失拒绝。Origin 存在但错误时不得用 Referer兜底。
5. register/login 到此通过。其他 valid authenticated Session 的 unsafe 请求还要求恰好一个 `X-CSRF-Token`，canonical 43-char base64url，恒定时间等于派生 token。

该 pipeline在业务 handler 前执行。所有失败统一 `403 csrf_failed`，不执行 hash/数据库/Redis业务写入；必要的 session lookup 仅用于 logout 的条件规则。

## 7. Logout 决策

| Cookie/session | Origin | CSRF | 结果 |
| --- | --- | --- | --- |
| missing/malformed/missing key/expired | valid | ignored | `204` + clear |
| valid | invalid | any | `403`，不 delete、不 clear |
| valid | valid | missing/wrong | `403`，不 delete、不 clear |
| valid | valid | valid | revoke → `204` + clear |
| Redis unavailable | valid | any | `503`，不 clear |

## 8. Cache/headers

- register/login/logout/bootstrap 的所有成功与错误响应设置 `Cache-Control: no-store`。
- 受保护 user-specific API继续设置合适的私有/不缓存策略；认证响应不设置 `Vary: Cookie` 来替代 no-store。
- 不向前端暴露 session token或 Redis expiry。CSRF token允许在 bootstrap成功 body 中出现。
- CORS不新增 wildcard或 credentialed跨源配置。

## 9. Global authentication failure

普通受保护 route的 missing/malformed/expired/revoked/deleted session 返回 `401 auth_required` 并附 clear Cookie。Redis/数据库认证依赖故障返回 `503`，不 clear。旧/非法 Cookie可以在 `401` 清理；Infrastructure failure 不得把可能有效的客户端状态删除。
