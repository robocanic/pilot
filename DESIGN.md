---
name: 麦芽（Mera）
description: 面向电商商家的极简低干扰 AI 经营效率助手 —— Codex 级纯净中性骨架与活力珊瑚橘品牌主色的双主题设计系统
colors:
  merchant-coral: "#ce411f"
  merchant-coral-hover: "#b63618"
  merchant-coral-text: "#c43b1b"
  merchant-coral-soft: "#fceee9"
  merchant-coral-dark-text: "#ff8262"
  merchant-coral-dark-soft: "#2d1812"
  canvas-light: "#ffffff"
  rail-light: "#f9f9fa"
  surface-light: "#f4f4f5"
  surface-hover-light: "#ececef"
  surface-active-light: "#e8e8ec"
  border-light: "#e8e8ec"
  border-strong-light: "#d8d8df"
  ink-primary-light: "#09090b"
  ink-secondary-light: "#52525b"
  ink-muted-light: "#6b6b74"
  canvas-dark: "#0d0d0f"
  rail-dark: "#131316"
  card-dark: "#141418"
  surface-dark: "#1a1a1f"
  surface-hover-dark: "#222228"
  surface-active-dark: "#27272e"
  border-dark: "#242429"
  border-strong-dark: "#33333a"
  ink-primary-dark: "#fafafa"
  ink-secondary-dark: "#a1a1aa"
  ink-muted-dark: "#868691"
  status-success-light: "#15803d"
  status-warning-light: "#a16207"
  status-danger-light: "#c81e2b"
  status-danger-surface-light: "#fef2f2"
  status-info-light: "#1d4ed8"
  status-success-dark: "#4ade80"
  status-warning-dark: "#fbbf24"
  status-danger-dark: "#f87171"
  status-danger-surface-dark: "#2c1518"
  status-info-dark: "#60a5fa"
typography:
  display:
    fontFamily: '"PingFang SC", "Hiragino Sans GB", -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif'
    fontSize: "clamp(1.375rem, 2.5vw, 1.75rem)"
    fontWeight: 600
    lineHeight: 1.3
    letterSpacing: "-0.02em"
  headline:
    fontFamily: '"PingFang SC", "Hiragino Sans GB", -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif'
    fontSize: "1.0625rem"
    fontWeight: 600
    lineHeight: 1.4
    letterSpacing: "-0.015em"
  title:
    fontFamily: '"PingFang SC", "Hiragino Sans GB", -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif'
    fontSize: "0.9375rem"
    fontWeight: 600
    lineHeight: 1.4
    letterSpacing: "-0.01em"
  body:
    fontFamily: '"PingFang SC", "Hiragino Sans GB", -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif'
    fontSize: "0.9375rem"
    fontWeight: 400
    lineHeight: 1.72
    letterSpacing: "0em"
  label:
    fontFamily: '"PingFang SC", "Hiragino Sans GB", -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif'
    fontSize: "0.75rem"
    fontWeight: 500
    lineHeight: 1.35
    letterSpacing: "0.01em"
  mono:
    fontFamily: 'ui-monospace, SFMono-Regular, "SF Mono", Menlo, Consolas, monospace'
    fontSize: "0.8125rem"
    fontWeight: 400
    lineHeight: 1.55
    letterSpacing: "0em"
rounded:
  sm: "6px"
  md: "10px"
  lg: "14px"
  xl: "20px"
  pill: "999px"
spacing:
  xs: "4px"
  sm: "8px"
  md: "12px"
  lg: "16px"
  xl: "24px"
  2xl: "32px"
components:
  button-primary:
    backgroundColor: "{colors.merchant-coral}"
    textColor: "{colors.canvas-light}"
    rounded: "{rounded.md}"
    padding: "0 16px"
    height: "36px"
  button-primary-hover:
    backgroundColor: "{colors.merchant-coral-hover}"
    textColor: "{colors.canvas-light}"
  button-send-pill:
    backgroundColor: "{colors.merchant-coral}"
    textColor: "{colors.canvas-light}"
    rounded: "{rounded.pill}"
    padding: "0 14px"
    height: "32px"
  button-secondary:
    backgroundColor: "{colors.canvas-light}"
    textColor: "{colors.ink-primary-light}"
    rounded: "{rounded.md}"
    padding: "0 12px"
    height: "34px"
  nav-item-active:
    backgroundColor: "{colors.surface-active-light}"
    textColor: "{colors.ink-primary-light}"
    rounded: "{rounded.md}"
    height: "34px"
  user-bubble:
    backgroundColor: "{colors.surface-light}"
    textColor: "{colors.ink-primary-light}"
    rounded: "{rounded.lg}"
    padding: "10px 15px"
  composer-shell:
    backgroundColor: "{colors.canvas-light}"
    textColor: "{colors.ink-primary-light}"
    rounded: "{rounded.xl}"
    padding: "12px 12px 10px 16px"
---

# Design System: 麦芽（Mera）

## Overview

**Creative North Star: "The Quiet Commerce Workbench"**

麦芽（Mera） 是面向电商商家的个人 AI 经营效率助手。电商商家每天穿梭于高噪声、高饱和度的店铺后台、数据大盘与即时客服窗口之间；麦芽（Mera） 的存在价值，是在喧嚣的日常经营里提供一块安静、高信噪比、打开即用的思考与对话空间。

这套视觉系统以 **Codex、ChatGPT 与 Linear** 的工艺标准为标尺：90% 以上的界面保持极度克制的无彩中性骨架（浅色为纯净白与冷中性微灰，深色为无蓝灰浑浊感的纯正哑光黑灰），借助 1px 发丝线边框、克制的圆角层级与精准留白建立秩序，让**中文长文阅读体验**与**零阻力输入体验**成为绝对主角。

在此之上，**活力珊瑚橘（Merchant Coral）** 作为 麦芽（Mera） 的专属电商主色，承担全部核心行动入口（发送按钮、登录/注册主按钮）、品牌徽章、焦点反馈与活跃运行信号——既有消费商业的温度与生命力，又彻底告别廉价促销橙与千篇一律的“AI 紫蓝渐变”。浅色与深色模式共享同一套语义 Token 映射，保证日间盯盘与夜间复盘同样温和耐看。

**Key Characteristics:**
- 90%+ 纯净无彩中性画布，绝不堆砌装饰色块、霓虹渐变或重阴影；
- **主按钮强化**：品牌主色活力珊瑚橘聚焦于核心行动与焦点状态，白字对比度严格满足 WCAG AA ≥ 4.5:1；
- 中文阅读优先的黄金阅读列（740px）、舒适行高（1.72）与等宽数字（`tabular-nums`）指标对齐；
- 工具执行轨迹（Tool Trace）默认以紧凑单行折叠条呈现，按需展开，不打断回答主线；
- 浅色（Light）与深色（Dark）双套完整语义 Token，直接桥接 Element Plus 与 Element-Plus-X 主题变量。

## Colors

整体配色采用「纯中性双主题骨架 + 单一电商主色（活力珊瑚橘）+ 高对比语义状态色」的极简策略，所有文本与主按钮对比度均经过 WCAG AA 实测验证。

### Primary
- **Merchant Coral（活力珊瑚橘 · 主行动填充）** (`#ce411f`): 用于主发送胶囊按钮、登录/注册主提交按钮、品牌徽章主底色及活跃任务指示点。浅色与深色模式下搭配纯白文字均达到 **4.77:1** 对比度。
- **Merchant Coral Hover（深赤珊瑚 · 悬停态）** (`#b63618`): 主行动按钮的 `:hover` / `:active` 状态，对比度进一步提升至 **5.95:1**，给出沉稳的按压反馈。
- **Merchant Coral Text（赤陶文字色 · 浅色链接与强调）** (`#c43b1b`): 浅色模式下用于内联链接、品牌徽章文字、KPI 负向/重点提示与新建按钮加号，在纯白与微灰底上对比度均 ≥ **5.00:1**。
- **Merchant Coral Dark Text（暖珊瑚亮色 · 深色链接与强调）** (`#ff8262`): 深色模式下用于内联链接、焦点高亮、品牌标签文字与重点数据提示，在深墨黑画布与侧栏上对比度达 **7.61:1～7.97:1**。
- **Merchant Coral Soft（浅珊瑚雾底）** (`#fceee9` 浅色 / `#2d1812` 深色): 用于极克制的品牌标签底色、工具完成图标轻底、焦点外发光环（focus ring）与新建按钮悬停态。

### Neutral

#### Light Mode（浅色模式 · Codex 纯净锌灰）
- **Canvas Light（纯净白画布）** (`#ffffff`): 主对话阅读区、卡片与输入框底色，最大化长文阅读清晰度。
- **Rail Light（微灰侧栏底）** (`#f9f9fa`): 左侧会话导航栏与登录页外层背景，与主画布形成安静的微弱色阶区隔。
- **Surface Light（柔灰表面）** (`#f4f4f5`): 用户消息气泡、状态胶囊与快捷键标签底色。
- **Surface Hover / Active Light（交互灰阶）** (`#ececef` / `#e8e8ec`): 侧栏会话悬停与当前激活会话底色。
- **Border / Border Strong Light（发丝线边框）** (`#e8e8ec` / `#d8d8df`，运行时建议等价 `rgba(9, 9, 11, 0.08)` / `rgba(9, 9, 11, 0.14)`): 侧栏分割线、顶栏底线、工具折叠条与输入框轮廓。
- **Ink Primary / Secondary / Muted Light（文字三阶）** (`#09090b` 19.9:1 / `#52525b` 7.73:1 / `#6b6b74` 5.28:1): 正文标题与主内容、次要说明与侧栏默认项、时间/快捷键/占位符提示。

#### Dark Mode（深色模式 · Codex 哑光黑灰）
- **Canvas Dark（哑光墨黑画布）** (`#0d0d0f`): 主对话阅读区底色，零蓝灰浑浊感，夜间阅读不刺眼。
- **Rail Dark / Card Dark（深炭侧栏与浮层）** (`#131316` / `#141418`): 侧栏导航、登录卡片、工具折叠条与输入框底色。
- **Surface / Hover / Active Dark（暗色层级）** (`#1a1a1f` / `#222228` / `#27272e`): 用户气泡、侧栏悬停与激活态，依靠克制的亮度步进传达层级。
- **Border / Border Strong Dark（暗色发丝线）** (`#242429` / `#33333a`，运行时等价 `rgba(255, 255, 255, 0.08)` / `rgba(255, 255, 255, 0.15)`): 精准勾勒暗色界面边缘。
- **Ink Primary / Secondary / Muted Dark（暗色文字三阶）** (`#fafafa` 18.6:1 / `#a1a1aa` 7.58:1 / `#868691` 5.39:1): 高对比但不刺眼的柔白与中性灰阶。

### Semantic Status
- **Success（成功/已就绪）** (`#15803d` 浅色 / `#4ade80` 深色): 工具执行成功、正向经营指标与健康连接状态。
- **Warning（重连/注意）** (`#a16207` 浅色 / `#fbbf24` 深色): SSE 断线重连提示与温和警告。
- **Danger（失败/删除）** (`#c81e2b` 浅色 / `#f87171` 深色，浅底 `#fef2f2` / `#2c1518`): 工具执行失败、表单校验错误与删除会话危险操作。
- **Info（信息/进行中）** (`#1d4ed8` 浅色 / `#60a5fa` 深色): 通用系统信息提示与中性流式指示。

### Named Rules
**The Brand Focus Rule.** 活力珊瑚橘只出现在高意图节点：主行动按钮（发送、登录/注册）、品牌徽章、键盘焦点环、内联链接与活跃运行点；单屏内品牌色覆盖面积不超过 10%，绝不用于大面积背景或装饰横幅。

**The Token-Only & Element Plus Bridge Rule.** 业务组件严禁出现裸 Hex/RGB 颜色值。所有颜色必须经由 `:root` / `[data-theme="dark"]` 语义 CSS 变量消费，并在 `tokens.css` 统一映射至 `--el-color-primary`、`--el-bg-color`、`--el-border-color` 与 `--el-text-color-*` 变量。

**The Non-Color-Only State Rule.** 任何运行中、重连、成功或失败状态都必须同时携带明确文字、图标或结构标识，绝不仅凭圆点或文字颜色传达含义。

## Typography

**Display Font:** `"PingFang SC", "Hiragino Sans GB", -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif`
**Body Font:** `"PingFang SC", "Hiragino Sans GB", -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif`
**Label/Mono Font:** `ui-monospace, SFMono-Regular, "SF Mono", Menlo, Consolas, monospace`

**Character:** 以原生中文黑体栈为核心的现代工具排版——零额外字体加载阻塞、中英文混排齐整、数字严格等宽对齐，确保商家在浏览长篇经营分析与 SKU 指标时流畅无阻力。

### Hierarchy
- **Display** (600, `clamp(1.375rem, 2.5vw, 1.75rem)` / 22px–28px, 1.3 line-height, `-0.02em`): 空状态欢迎标题与登录/注册页主标题。
- **Headline** (600, `1.0625rem` / 17px, 1.4 line-height, `-0.015em`): AI 回复 Markdown 二级标题与复盘模块小节标题。
- **Title** (600, `0.9375rem` / 15px, 1.4 line-height, `-0.01em`): 顶栏当前对话标题、品牌名与卡片子标题。
- **Body** (400, `0.9375rem` / 15px, 1.72 line-height): 对话消息正文与 Markdown 列表正文；阅读列最大宽度控制在 740px（中文约 38–46 字/行），兼顾扫视效率与舒适度。
- **Label** (500, `0.75rem` / 12px, 1.35 line-height, `0.01em`): 侧栏分组标题、状态胶囊、工具耗时标签、输入提示与账号辅助文案。
- **Mono** (400, `0.8125rem` / 13px, 1.55 line-height): 代码块、工具调用 JSON 入参/输出、快捷键徽标（`⌘K`）与工具名称。

### Named Rules
**The Tabular Commerce Numerals Rule.** 所有涉及成交额、转化率、客单价、环比增减、字符计数与工具耗时的数据区域必须启用 `font-variant-numeric: tabular-nums`，保证流式更新与多列对比时数字不跳动。

**The Calm Heading Hierarchy Rule.** AI 回复正文内的标题依靠字重（600）与上大下小的段间距（`margin-top: 1.5em; margin-bottom: 0.5em`）拉开层次，避免过度夸张的字号跳跃或彩色渐变标题。

## Layout

整体采用经典的**可收起双栏工作台**（并为 Phase 2/3 右侧待办与产物抽屉预留水平扩展空间）：

- **Desktop Grid (`≥ 768px`)**: 左侧固定弹性侧栏 `--sidebar-width: 252px`（收起时平滑过渡至 `0px`，180ms 标准缓动）+ 右侧三行垂直网格（48px 顶栏 + 自适应滚动消息区 + 底部固定输入区）。
- **Reading Column**: 消息流与底部输入框共享统一居中最大宽度 `--content-width: 740px`（`46.25rem`），左右最小安全内边距 `24px`，保证阅读线与输入线视觉完全垂直对齐。
- **Mobile & Narrow Viewport (`< 768px`)**: 桌面侧栏隐藏，顶栏左侧展示菜单按钮并通过 `el-drawer` 唤出完整会话列表；顶部与底部输入区适配安全区（`env(safe-area-inset-bottom)`），会话项操作按钮常驻可见以便触控点击。
- **Spacing Rhythm**: 严格基于 `4px` 基准栅格（`4 / 8 / 12 / 16 / 24 / 32px`）。消息轮次间距 `24px`，AI 回复内部工具条与正文间距 `14px`，列表项高 `34px`（触控/移动端 ≥ `40px`）。
- **Future Right Panel Readiness**: 未来 Phase 2（待办）与 Phase 3（产物）以可折叠右侧边栏（`280px–320px`）加入主网格，不改变中央 740px 阅读列的居中约束。

## Elevation & Depth

本系统遵循「发丝线构层、默认扁平」原则：常规区域（侧栏、顶栏、消息区、指标卡、工具折叠条）通过 1px 发丝线边框和微妙的背景明度差区隔，几乎不使用阴影；仅在需要明确漂浮交互感的组件（底部悬浮输入框、下拉菜单、登录卡片）上施加极轻的环境阴影。

### Shadow Vocabulary
- **Card Subtle** (Light: `0 1px 2px rgba(9, 9, 11, 0.03)` / Dark: `0 1px 2px rgba(0, 0, 0, 0.35)`): 新建对话按钮、数据卡片的微弱立体支撑。
- **Composer Float** (Light: `0 2px 12px rgba(9, 9, 11, 0.04), 0 0 0 1px rgba(9, 9, 11, 0.04)` / Dark: `0 8px 30px rgba(0, 0, 0, 0.5), inset 0 1px 0 rgba(255, 255, 255, 0.05)`): 底部悬浮输入栏与认证主卡片的柔和浮起感。
- **Focus Ring** (Light: `0 0 0 3px rgba(206, 65, 31, 0.20)` / Dark: `0 0 0 3px rgba(255, 130, 98, 0.28)`): 输入框、主按钮与交互控件获得焦点时的品牌色光晕，配合 1px 品牌色边框确保键盘焦点清晰可见（≥ 3:1）。

### Named Rules
**The Flat-By-Default Rule.** 除底部输入框、弹出菜单和认证卡片外，界面表面默认零投影；绝不通过重度模糊阴影或玻璃拟态（backdrop blur）制造伪层次。

## Shapes

圆角采用四级渐进比例，外容器圆角始终大于内部嵌套控件圆角，保持精密流畅的几何关系：

- **Small (`6px`)**: 快捷键标签、代码片段、图标按钮、下拉菜单单项、工具耗时标签。
- **Medium (`10px`)**: 主/次按钮、侧栏会话项、表单输入框、工具折叠条与数据卡片。
- **Large (`14px`–`16px`)**: 认证主卡片（`16px`）、用户消息气泡（不对称收角 `16px 16px 4px 16px`，自然指向右侧发送者）。
- **Extra-Large (`20px`)**: 底部悬浮输入栏外框，给高频输入区域更柔和亲切的手感。
- **Pill (`999px`)**: 底部发送按钮、顶栏连接状态胶囊、品牌微标与状态圆点。

## Components

所有组件均以 Codex + Linear 的紧凑利落手感为基准，遵循统一状态过渡（`140ms cubic-bezier(0.2, 0.8, 0.2, 1)`）与完整 `:hover` / `:focus-visible` / `:disabled` 反馈。

### Buttons
- **Shape:** 常规按钮中等圆角（`10px`），高度 `34px–40px`；底部发送按钮为全胶囊（`999px`），高度 `32px`。
- **Primary（主按钮强化）:** 填充活力珊瑚橘（`#ce411f`）+ 纯白文字（`#ffffff`），无额外边框；用于「发送」「登录」「注册」。
- **Hover / Focus:** Hover 加深至 `#b63618`；Focus-visible 呈现品牌色外环（`3px`）与高对比轮廓；Disabled 降透明度至 `0.42` 并禁点。
- **Secondary / Ghost:** 浅色白底/深色炭黑底 + 1px 发丝线边框（如「新建对话」），Hover 切换为微珊瑚雾底与淡珊瑚边框；工具栏图标按钮默认透明背景，Hover 浮现 `surface-hover`。

### Navigation (Conversation Sidebar)
- **Layout:** 252px 宽，顶部为 麦芽（Mera） 珊瑚徽章 + 标题 + 折叠按钮，下方为全宽「+ 新建对话」次级按钮（带品牌色 `+` 号），主体为可滚动历史会话列表，底部固定当前账号与退出入口。
- **Item States:** 默认文字采用次级墨色；Hover 填充 `surface-hover`；Active 填充 `surface-active` + 主文字加粗（500），不再使用突兀的重色左条；若会话正在后台运行，右侧展示带轻光晕的品牌色活跃圆点与可读状态文本；桌面端 `...` 更多菜单按钮在 Hover/Active/Focus-within 时优雅渐显。

### Message Bubbles & Agent Loop
- **User Message:** 右对齐柔灰气泡（`surface-light` / `surface-dark`，不对称圆角 `16px 16px 4px 16px`），最大宽度 `78%`，不施加边框或强色底，避免喧宾夺主。
- **Assistant Reply:** 左对齐无框开放式排版，直接铺在纯净主画布上，彻底去除“气泡套卡片”的压迫感，让 Markdown 标题、段落、表格、代码块和列表像一篇干净的文档般展开。

### Tool Trace Group（Signature Component）
- **Style:** 默认折叠为紧凑单行胶囊/卡片（`10px` 圆角、`1px` 发丝线边框、内容自适应宽度），左侧展示带浅底的完成/运行状态图标，中间为简洁步骤摘要与等宽耗时/工具标签（如 `web_fetch · 1.2s`），右侧为可旋转展开箭头。
- **Expanded Behavior:** 点击展开后以 1px 左侧细竖线串联各并行工具子项，入参与输出采用等宽字体代码块，失败态明确展示语义危险色图标与脱敏错误说明。

### Chat Composer
- **Style:** 居中对齐 `740px`、`20px` 圆角悬浮白/深炭容器，搭配 `border-strong` 边框与轻浮阴影；内部上下分区分明（上方无边框多行输入区，下方左侧快捷键/错误/字数提示，右侧活力珊瑚橘「发送 ↑」胶囊按钮）。
- **Focus:** 容器 `:focus-within` 时边框转为品牌主色并浮现柔和 3px 品牌色 Focus Ring，移除内部编辑区默认丑陋虚线框。

### Inputs & Auth Card
- **Auth Shell:** 居中单卡布局，外层采用 `rail` 柔底，卡片宽 `min(100%, 388px)`、`16px` 圆角、1px 发丝线与轻浮阴影，顶部为 麦芽（Mera） 品牌徽章，下方为清晰表单字段与全宽活力珊瑚橘主提交按钮。
- **Fields:** 高度 `40px`、`10px` 圆角、1px `border-strong` 边框，Focus 统一呈现品牌色边框 + 3px Focus Ring；校验错误展示 `danger-surface` 轻底提示条。

### Status Pills & Banners
- **Topbar Status Pill:** 胶囊圆角、极轻表面底 + 1px 边框 + 状态圆点 + 明确中文标签（如「已连接 · 就绪」「生成中」「重连中」）。
- **Status Banner:** 仅在断线重连或错误时平滑出现于顶栏下方，左侧指示点 + 清晰操作指引文字，不遮挡消息流核心阅读区。

## Do's and Don'ts

### Do:
- **Do** 保持 90% 以上界面为无彩中性骨架（浅色 `#ffffff`/`#f9f9fa`，深色 `#0d0d0f`/`#131316`），让商家专注阅读和输入。
- **Do** 仅将活力珊瑚橘（`#ce411f` / 深色文字 `#ff8262`）用于主按钮、品牌徽章、焦点环、链接与活跃指示，严守 WCAG AA ≥ 4.5:1 对比度。
- **Do** 在所有新旧样式中统一消费语义 CSS Token，并将品牌色与中性阶桥接到 Element Plus 变量，同时支持浅色与深色模式无缝切换。
- **Do** 对所有金额、转化率、SKU 计数与耗时指标启用 `font-variant-numeric: tabular-nums`。
- **Do** 保持 AI 助手回复无框直出在主画布上，工具调用默认折叠为克制的单行轨迹条，并在 `prefers-reduced-motion: reduce` 下禁用全部非必要过渡动效。

### Don't:
- **Don't** 引入紫蓝霓虹渐变、发光霓虹边框、玻璃拟态厚重模糊或无意义的装饰卡片嵌套。
- **Don't** 在业务组件中硬编码任何裸颜色值，或绕过 `tokens.css` 单独覆盖 Element Plus 颜色。
- **Don't** 仅靠颜色区分运行、成功、警告或失败状态，必须配合图标或清晰中文标签。
- **Don't** 在 AI 回复外部再包裹一层灰底大边框气泡，或在深色模式下使用偏泥泞的藏青/蓝灰底色破坏 Codex 的纯正哑光质感。
- **Don't** 在常规流式输出中为每个 token 触发整树重绘或频繁动画闪烁。
