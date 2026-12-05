# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

- **Primary users:** 电商商家（店铺运营、商品/选品、客服话术、营销与日常经营决策者）。
- **Situation & job:** 在高频、多线程的日常店铺经营过程中，通过与 AI 助手快速对话获取分析、文案、信息检索与执行辅助，降低认知负担、提升经营效率。

## Product Purpose

麦芽（Mera） 是一款面向电商商家的个人 AI 经营效率助手。它让商家能够在一个干净、专注的对话工作区内发起多轮对话、随时查阅历史会话、无缝跟踪 Agent 工具调用（如网页信息抓取）和实时流式回复，从而更快完成经营分析与日常事务处理。

成功标准：商家打开页面即可专注输入与阅读核心结论，不被复杂的后台控件或冗余信息分散注意力，且对长回复、工具执行过程与断线重连状态始终保持清晰可信的掌控感。

## Positioning

极简低干扰的个人对话助手——以**阅读体验与输入体验**为绝对核心，将底层复杂的 Agent Loop、多步工具调用与未来扩展的待办/产物能力，克制地收敛在安静、清晰的对话界面之后，区别于堆叠繁重图表与表单的传统电商 ERP/运营后台。

## Operating Context

- **Primary environment:** 中文（`zh-CN`）Web 浏览器，覆盖桌面端常驻工作台（侧边栏 + 主对话区）与移动端窄屏抽屉式会话访问。
- **Core workflows (current):**
  1. 本地邮箱账号注册、登录与会话退出；
  2. 左侧会话列表管理（新建、切换、重命名、删除、分页加载、运行/失败状态识别）；
  3. 主工作区多轮对话、实时流式 Markdown 回复阅读、可折叠的 Tool 执行步骤查看，以及异常/断线重连状态提示。
- **Planned roadmap workflows (future phases):** 右侧只读 Agent 待办列表（Phase 2）、持久化产物列表与安全预览（Phase 3）、沙箱执行（Phase 4）。

## Capabilities and Constraints

- **Confirmed capabilities:** Vue 3 + TypeScript + Element Plus + Element-Plus-X 前端；支持流式 Markdown 渲染（DOMPurify 安全清理）、Redis Streams SSE 续接、并行 Tool 执行（`web_fetch`）与统一回复组展示。
- **Engineering & design-system constraints:**
  - 所有颜色与视觉常量必须通过语义 CSS Token 与 Element Plus 主题变量管理，业务组件不得散落裸颜色值；
  - 禁止仅靠颜色表达功能状态；
  - 流式输出期间需避免过度重渲染或频繁打断屏幕阅读器播报；
  - 尊重系统 `prefers-reduced-motion` 偏好。
- **Undecided product facts:**
  - 是否有独立品牌图形 Logo（当前使用文字标识 `麦芽（Mera）` 搭配极简品牌徽章，待后续如有正式品牌 VI 再替换）。

## Brand Commitments

- **Product name:** 麦芽（Mera）（保留，不更名）。
- **Language:** 简体中文为主（`zh-CN`）。
- **Visual craft bar (confirmed):** 采用 **品类标准（Category Standard）** 路线，整体工艺质感对标 **Codex + ChatGPT + Linear**（90%+ 极简纯净中性骨架、发丝线边框、克制信息层级与高频操作手顺）。
- **Brand accent commitment (confirmed):** 面向电商经营场景引入品牌主色 **活力珊瑚橘（Merchant Coral）**，采用**主按钮强化**策略，在发送按钮、登录/注册主按钮、品牌徽章、焦点环与活跃状态中建立明确品牌辨识度。
- **Theme modes (confirmed):** 全局视觉基线同时覆盖 **浅色（Light）** 与 **深色（Dark）** 两套完整语义 Token。

## Evidence on Hand

- 现有可运行的完整 Phase 1 / 1.1 / 1.2 前端实现与测试套件（`frontend/src/`），覆盖登录/注册页与主对话工作区。
- 尚无真实客户案例、外部评测数据或营销见证；后续任何界面文案不得虚构商家数量、成交额提升数据或客户背书。

## Product Principles

1. **阅读与输入优先**：每一次视觉与布局决策都优先服务于清晰的阅读动线与零阻力的输入体验。
2. **克制呈现复杂度**：Agent 工具调用、状态流转与未来扩展面板按需展开，绝不喧宾夺主。
3. **可信赖的经营工具感**：状态反馈（流式生成、重连、工具成功/失败）必须直观、稳重、不制造焦虑。
4. **单源语义化约束**：所有视觉升级沉淀为可复用的语义 CSS Token 与组件规范，确保跨页面一致演进。

## Accessibility & Inclusion

- 遵循 WCAG AA 对比度门槛：正文文字对比度至少 4.5:1，交互控件与可见焦点环至少 3:1。
- 所有交互状态必须提供颜色之外的文字/图标/结构区分，支持完整键盘焦点顺序与语义化 HTML。
