# 麦芽（Mera）路线图与需求工作方式

> 状态：Active  
> 产品定名：麦芽（Mera，原工程代号 麦芽（Mera）；历史 Phase 归档文档保留原代号）  
> 文档职责：仓库级入口、阶段路线和新需求工作流  
> 当前基线：Phase 1 已完成建设，后续改动按所属 Phase 维护

## 1. 文档职责

本文档是麦芽（Mera）仓库处理新需求时的第一入口，只负责：

- 说明产品按哪些 Phase 演进，以及每个 Phase 的目标和状态。
- 帮助新需求定位到已有 Phase，或决定是否需要新增 Phase。
- 规定从需求到 SPEC、contracts、可执行 Plan、实现和验收的工作顺序。

本文档不定义具体 API、数据库字段、SSE 结构、组件实现或任务文件所有权。这些内容必须进入对应 Phase 的 SPEC、contracts 和 plans，不能直接从路线图进入代码实现。

## 2. 文档层级与事实来源

| 层级 | 路径 | 职责 |
| --- | --- | --- |
| 仓库协作规则 | `AGENTS.md` | 全仓强制工程规范与红线 |
| 仓库路线图 | `docs/plans/overview.md` | 阶段划分、状态、需求定位和工作流 |
| Phase SPEC | `docs/specs/phaseN/SPEC.md` | 当前 Phase 的范围、架构决策、非目标和完成定义 |
| Phase contracts | `docs/contracts/phaseN/` | 已冻结的 HTTP/SSE/数据/框架契约、golden fixtures 和裁决 |
| Phase 计划总览 | `docs/plans/phaseN/00-overview.md` | Plan 列表、依赖关系、执行波次、文件所有权和统一验证 |
| 可执行 Plan | `docs/plans/phaseN/NN-*.md` | 单个可实施、验证和交接的工作单元 |
| 代码与迁移 | `backend/`、`frontend/` 等 | 按冻结输入完成的实现 |

同一 Phase 内，Plan 必须同时满足该 Phase 的 SPEC 和已冻结 contracts。二者冲突时不得自行选择其一，应停止实现并进行受控修订。

## 3. 新需求标准工作流

```mermaid
flowchart TD
    R["收到新需求"] --> O["阅读仓库 overview"]
    O --> L{"定位到已有 Phase?"}
    L -->|是| S["阅读或修订该 Phase SPEC"]
    L -->|否| N["在 overview 中新增 Phase"]
    N --> S2["创建新 Phase SPEC"]
    S --> G{"SPEC 是否足以冻结边界?"}
    S2 --> G
    G -->|否| S
    G -->|是| C["研究并冻结 contracts / fixtures / ADR"]
    C --> P["编写 Phase 计划总览和可执行 Plans"]
    P --> I["按依赖顺序实现"]
    I --> V["Targeted tests、回归、lint、typecheck、E2E"]
    V --> U["更新交接和 Phase 状态"]
```

具体规则：

1. **先定位 Phase**：任何新需求先阅读本文件，判断它属于现有 Phase 的补强、尚未启动的规划 Phase，还是一个新的跨阶段方向。
2. **先 SPEC，后实现**：没有对应 Phase SPEC，或 SPEC 尚未明确范围、非目标、架构约束和完成定义时，不得直接编写实现代码。
3. **冻结 contracts**：涉及跨层协议、数据库结构、外部框架真实行为或共享 fixture 时，先完成必要 Spike/ADR，并在 `docs/contracts/phaseN/` 固化结果。
4. **再拆可执行 Plan**：根据 SPEC 和 contracts 编写 `00-overview.md` 及 `NN-*.md`。每个 Plan 必须声明前置、冻结输入、独占路径、交付物、禁止项、验证和交接。
5. **最后实现**：实现只能消费已确认的 SPEC、contracts 和 Plan；发现冲突时停止并回到对应文档层修订。
6. **完成后回写状态**：Phase 完成或范围发生变化时，更新本 overview 的状态与链接；不得让路线图长期落后于实际实现。

维护类需求如果只修复既有 Phase 的缺陷，可以沿用该 Phase 的 SPEC 和 contracts，但仍需形成与风险相称的实施 Plan 或明确变更记录。涉及公共契约、架构边界或完成定义的维护，不得以“只是修复”为由绕过文档修订。

## 4. Phase 路线图

### Phase 1：对话脚手架

> 状态：已完成建设，进入维护  
> SPEC：[Phase 1 SPEC](../specs/phase1/SPEC.md)  
> contracts：[Phase 1 contracts](../contracts/phase1/)  
> plans：[Phase 1 计划总览](phase1/00-overview.md)

建立可运行的对话闭环：Conversation/Message 持久化、LangChain Agent Loop、通用 Tool 基础设施、Redis Streams SSE 续接、开发身份、Vue 对话界面和单镜像交付。Phase 1 不交付右侧待办/产物面板、业务 Tool、对象存储、OpenSandbox 或正式认证。

### Phase 1.1：本地账号认证

> 状态：已完成建设，进入维护；SPEC、contracts、P01–P08 与完整交付门禁均已验收
>
> SPEC：[Phase 1.1 SPEC](../specs/phase1.1/SPEC.md)
>
> contracts：[Phase 1.1 contracts](../contracts/phase1.1/)
>
> plans：[Phase 1.1 计划总览](phase1.1/00-overview.md)

在 Phase 1 已完成的用户隔离基础上补齐本地账号认证：邮箱注册、邮箱密码登录、服务端会话、
同源 Cookie、CSRF 防护、退出登录，以及登录/注册页面。Phase 1.1 位于已完成的 Phase 1 与规划中的
Phase 2 之间；实际实施以 Phase 1 代码为前置，并保持 Conversation/Message 已有 `user_id` 隔离协议不变。

Phase 1.1 不包含邮箱验证、找回或修改密码、MFA、OIDC/OAuth、账号删除、管理员后台或复杂
RBAC。具体数据模型、安全边界、HTTP 协议和完成定义以 Phase 1.1 SPEC 为准。

### Phase 1.2：Web Fetch Tool

> 状态：已完成（2026-08-15）
>
> SPEC：[Phase 1.2 SPEC](../specs/phase1.2/SPEC.md)
>
> contracts：[Phase 1.2 contracts](../contracts/phase1.2/)
>
> plans：[Phase 1.2 计划总览](phase1.2/00-overview.md)

在 Phase 1 通用 Tool Registry/Executor 和 Phase 1.1 身份基线上，新增显式配置的
`web_fetch` Tool，供 Agent 以 HTTP GET 读取小型公开文本资源并验证同批 Tool 并行执行。
Phase 1.2 不提供通用浏览器、JavaScript 执行、认证请求、任意重定向、二进制下载或绕过出站安全策略。

### Phase 1 维护修复（`fix-phase1`）：Turn 模型、主 Loop 竞态修复、Turn-First 协议重构与前端工程治理

> 状态：已完成（2026-12-05，v1.0 P01–P07、v2.0 F8 P08–P12、v3.0 F9 P13–P16 与 v4.0 F10 后端加固全部通过）
>
> SPEC：[fix-phase1 SPEC](../specs/fix-phase1/SPEC.md)
>
> contracts：[Phase 1 contracts](../contracts/phase1/)（随 v1.0 / v2.0 完成受控修订；v3.0 F9 为纯前端治理，不改动公共契约）
>
> plans：[fix-phase1 计划总览](fix-phase1/00-overview.md)

在进入 Phase 2 前，针对主 Agent Loop、前后端对话链路与前端工程基线做三轮加固：
- **v1.0（F0–F7 / P01–P07，已完成）**：引入无物理外键的 `Turn` 模型（拆除全库 4 个存量物理外键）、Token 采集与展示、收口主 Loop 冷启动/终态/畸形工具调用/日志/优雅退出等竞态缺陷。
- **v2.0（F8 / P08–P12，已完成）**：彻底收口为 Turn-First 协议与前端模型——统一 `POST /api/v1/conversations` 取消空会话、`GET /turns` 倒序分页（仅带 `user_message` + `final_message`，不含 `total_usage`）+ 紧接单次批量 `GET /messages?turn_id=...`、`GET .../turns/{turn_id}/events` 按轮 SSE 与终态零全量重载、前端合并为单一 `useTurnStore`、删除 `sessionStorage` 快照、错误内联到失败轮次卡片。
- **v3.0（F9 / P13–P16，已完成）**：纯前端工程规范与架构治理——建立统一中文错误翻译层与 5 级错误展示载体规范（Toast / 独立 `#banner` 槽 / 404 状态页 / 消除双报与静默吞错）、HTTP/SSE 封装超时/取消/领域拆分与断连鉴权探测、抽离高频复用组件并修复流式 `O(1)` `watch` 性能与表单校验拦截、收口 Store 与 Router 边界（兜底路由、参数正则、重试跳转闭环、移出连接句柄、LRU 淘汰）。
- **v4.0（F10，已完成）**：后端全维度工程加固与多 Worker 租约——新增 `turns` 租约列/心跳与分批过期回收以支持多 Worker 滚动发布，修复 SSE 回放空洞/每 Token 鉴权放大/TTL 续期、`AgentRunner` 缺失 `aclose()` 与双终态、`web_fetch` DNS Rebinding 与同步 CA 读取、认证事务跨 Redis I/O（修订 Phase 1.1 D07/D08）、请求体无界缓冲、`REPEATABLE READ` 只读快照、资源池与超时上限及跨层代码去重。

### Phase 2：Agent 待办

> 状态：规划中；启动前必须创建 `docs/specs/phase2/SPEC.md`

增加 Agent Tool，例如 `set_todos`：

- 复用 Phase 1 的 Tool Registry、执行器和 assistant/Tool Message 持久化结构。
- Tool 接收某个对话的完整待办快照。
- Tool 调用及结果作为 Agent 轨迹持久化。
- 当前待办以结构化数据持久化到对话。
- 新一轮 Agent Loop 构建上下文时注入当前待办。
- 右侧增加只读待办列表。
- 待办状态至少包含 `pending`、`in_progress`、`completed` 和 `cancelled`。
- 是否允许用户手工编辑待办，由 Phase 2 SPEC 决策。

### Phase 3：产物与对象存储

> 状态：规划中；启动前必须创建 `docs/specs/phase3/SPEC.md`

增加 Agent Tool，例如 `persist_artifact`：

- Agent 只有显式调用该 Tool，文件才会成为永久产物。
- 未调用 Tool 的临时文件不进入产物列表。
- 文件正文存入 S3 兼容对象存储，数据库只保存元数据。
- PostgreSQL 保存归属、文件名、MIME、大小、哈希、对象 Key 和来源 Message。
- 右侧增加产物列表、下载及按 MIME 类型提供的安全预览。
- 本地开发默认使用 MinIO；生产通过 S3-compatible 配置切换实现。

### Phase 4：OpenSandbox

> 状态：规划中；启动前必须创建 `docs/specs/phase4/SPEC.md` 和独立 ADR

增加命令和代码执行能力：

- 引入 OpenSandbox SDK 和应用侧 `SandboxService` 抽象。
- 明确 Sandbox 与 Conversation 的绑定关系。
- 明确 TTL、资源配额、出网策略、密钥注入和文件回收策略。
- Sandbox 中的文件只有通过 `persist_artifact` 才能进入永久对象存储。
- 本地使用 Docker runtime；生产预留 Kubernetes runtime。

### Phase 5：生产能力扩展

> 状态：候选能力池；启动时可以按内聚边界拆成多个 Phase，而不是一次性交付

- MFA、OIDC/OAuth、邮箱验证、密码找回等 Phase 1.1 之外的身份能力。
- 管理员能力和可扩展 RBAC。
- Anthropic-compatible Provider。
- Gemini-compatible Provider。
- OpenAI Responses-compatible Provider；可供原生支持 `/responses` 的 OpenAI、Qwen 等服务使用。
- 用户级模型配置或 BYOK。
- 多副本下 Conversation Agent Loop 的所有权和租约策略。
- OpenTelemetry 等完整可观测性。
- Permission Mode，包括 Tool 可见性过滤、执行前授权以及需要用户确认时的中断和恢复。
- 应用级 Hook 系统，并通过 Adapter 映射到 LangChain Agent Middleware 生命周期。
- 用户级长期 Memory，以及与 Conversation Message、Agent 工作状态相互独立的存储边界。
- 上下文压缩和派生摘要；原始 PostgreSQL Message 不因压缩而删除或覆盖。
- 如未来确有需求，再评估独立 Worker；它不是当前架构的默认方向。

## 5. Phase 启动与完成门槛

一个 Phase 可以进入实现前，至少应具备：

- 已在本 overview 中明确目标、状态和与前置 Phase 的关系。
- 已创建对应 Phase SPEC，并明确范围、非目标、核心架构和完成定义。
- 对公共协议和高风险框架行为完成必要研究，contracts/fixtures/ADR 已冻结。
- 已创建 Phase 计划总览和可执行 Plans，依赖关系与文件所有权无冲突。
- 每个 Plan 都有可实际运行的验证命令。

一个 Phase 只有在 SPEC 的完成定义、contracts 一致性、所有 Plans 验收和必要 E2E 均通过后，才能在本 overview 中标记为完成。
