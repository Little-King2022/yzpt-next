# 16 · Agentic 工作区

本文是 2026-11-16 “Agent-first Agentic Workspace” 任务的架构评估、实施计划与现行设计。决策见 [00 · D-53–D-58](00-decisions.md)，交付与验证证据见 [10 · Agentic 工作区](10-m1-m3-delivery.md#agentic-workspace)。Harness 内部机制仍以 [13](13-agent-harness.md) 为准；[14](14-agent-workbench.md) 中 Classic 交接、Proposal、Run/Job 控制语义继续有效，其“Agent 主视图”一节由本文取代。

## 1. 架构评估（实施前）

| 方面 | 现状 | 缺口 |
|---|---|---|
| 编排 | Pydantic AI 2.68 + Harness 0.68；Planning、Skills、SubAgents、压缩、持久化、MCP、原生执行均已接入 | 无需更换；缺记忆、附件与生成式界面能力 |
| 传输 | 原生事件 → `VercelAIAdapter` → `ui.chunk` 持久化 → `/stream` 整段重放；前端 `useChat` 重建消息 | 不是事件级可续传；思考、计划、子任务、产物不在同一事件模型；全局 `/events` 同时推送每个文本 delta |
| 会话 | `agent_session` 实体，仅标题；标题取提示词前 32 字 | 无文件夹、删除、置顶、排序、自动命名 |
| 工具输出 | 工具卡片显示结果；原生执行 stdout/stderr 写文件但界面只看到汇总 | 没有以工具调用为单位的任务视图、父子关系与分页日志 |
| 输入上下文 | 运行自动绑定界面当前观测 | 无附件、无结构化实体引用；不选观测时只能纯文本 |
| 界面 | 两栏（会话+可收起地图证据）；Agent 仅为工作台中的一个面板 | 不符合三栏 Agentic 工作区与右侧多视图 |

可复用资产：Run/Job/控制请求/事件仓储与幂等语义、Proposal 与人工接管、工具库、Markdown 安全渲染、共享地图实例、OpenAPI 生成类型、Electron 文件授权。

## 2. 实施计划与状态

| 阶段 | 内容 | 主要模块 | 状态 |
|---|---|---|---|
| P1 评估 | 本节与 §1 | docs | 完成 |
| P2 工作区基础 | Agentic 更名与兼容、三栏可调宽/收起/最大化布局 | `src/agentic/*`, `stores/mode.ts`, `App.vue` | 完成 |
| P3 会话与任务 | 文件夹/重命名/删除/置顶/排序；AG-UI 流式渲染；运行脊线；任务视图与分页日志 | `agent/conversations.py`, `agent/tasks.py`, `AgentTurn.vue`, `ContextPanel.vue` | 完成 |
| P4 上下文与文件 | 附件登记与按需检查工具；@ 引用 | `agent/attachments.py`, `agent/references.py`, `Composer.vue` | 完成 |
| P5 智能 | 异步自动命名；持久记忆与设置管理 | `agent/titles.py`, `agent/memory.py`, `MemoryManager.vue` | 完成 |
| P6 协议 | AG-UI 适配与重放；A2UI 渲染、校验与动作回传 | `agent/agui.py`, `agent/a2ui.py`, `agentic/agui.ts`, `A2uiNode.vue` | 完成 |
| P7 质量 | 后端/前端/E2E、Classic 回归、文档 | tests, docs | 见 10 |

## 3. 职责边界

```
Pydantic AI Harness (推理、选择工具、计划、委派)
   │ 原生事件
   ├─ AGUIEventStream (官方) ──► run_event[type=agui] ──► GET /runs/{id}/agui (SSE, id=游标)
   └─ VercelAIAdapter (兼容) ──► run_event[type=ui.chunk] ─► GET /runs/{id}/stream
工具（领域/附件/记忆/render_ui）── 只调用领域服务与 Job；render_ui 另写 ACTIVITY_SNAPSHOT
Vue：agui.ts 校验+归约 → Pinia useAgent → AgentTurn / ContextPanel；不做第二套编排
```

- **推理**只在 Harness；**确定性**逻辑限于校验、权限、幂等、状态一致性（A2UI 目录校验、动作声明校验、引用解析、附件类型与大小、记忆作用域）。
- **事件**：`agui` 与 `ui.chunk` 同源；`agui` 事件以全局自增 `event_id` 作为 SSE `id`，客户端用 `?after=` 续传且去重。计划变更追加 `STATE_SNAPSHOT{plan}`，子任务追加 `SUBAGENT_STARTED/FINISHED/ERROR`。`RUN_ERROR` 只携带已分类的用户可读错误，不转发供应商原文。全局 `/events` 不再推送 `ui.chunk`/`agui`/`text.delta`。
- **持久化**：文件夹、附件为工作区 `entity`（无需迁移）；A2UI 界面状态在 Run 记录 `a2ui_surfaces`；记忆在用户配置目录 `agent-memory.db`（权威），并镜像为可读 Markdown：全局 `memory/user.md`、项目 `memory/workspaces/<项目ID>.md`（每次变更重新生成，勿手改）。

## 4. 界面

三栏：左 256 px（200–380，可收起）、中自适应、右 440 px（320–62%，可关闭/最大化），宽度与收起状态按查看者保存在 localStorage。<1100 px 打开右栏时隐藏左栏，<820 px 右栏占满。

- **左栏**：项目名；新对话、地图、概览、作业（在右栏内打开共享工作台文档，不切换模式）、工具库（表格行，带启停开关与操作菜单）；会话树（文件夹可展开、拖放或菜单移动、重命名、置顶、重新生成标题、删除需确认）；设置（模型、记忆、通用）。
- **中栏**：用户消息为右侧气泡，Agent 回答左对齐且无气泡容器；思考、工具、子任务按顺序串在“运行脊线”上——运行中展开、完成后折叠为一行摘要，失败节点标红；正文 Markdown（表格、代码高亮与代码复制），A2UI 界面内联。数学公式由 KaTeX 排版（`$…$`、`$$…$$`、`\(…\)`、`\[…\]`、```math），经 DOMPurify 的 MathML/SVG 配置净化。Composer：多行输入、附件（对话框/拖放/粘贴图片）、@ 引用选择器、本地实时语音转写（SenseVoice-Small）、当前模型、推理强度（模型声明支持时）、上下文占用环（真实估算）、发送/补充输入/停止。
- **主页（未打开项目）**：Agentic 仍可对话；左栏为新对话、项目、新建项目，右栏“项目”页提供新建/打开/最近项目。
- **设置**：960 px 双栏窗口，左侧分类（模型、记忆、通用），右侧按“连接 / 能力 / 上下文与预算 / 语音”分组的行式表单与底部保存栏。
- **右栏**：进度（计划 + 任务列表 → 任务详情：时间、输入、输出、stdout/stderr 分开分页、产物）、产物、文件（会话附件）、子任务、地图（共享 Classic 地图实例经 Teleport 停靠）、预览（附件元数据与缩略图、产物文本）。

视觉：沿用设计系统 token（鼠尾草侧栏、近白画布、叶绿强调、琥珀表示进行中），唯一的标志元素是运行脊线；无装饰卡片与说明文字（D-22）。

## 5. 协议细节

**AG-UI**：`ag-ui-protocol 1.0.0`（Python）/ `@ag-ui/core 1.0.3`（schema）。事件用法：生命周期、文本、工具、REASONING（开启时）、STATE_SNAPSHOT、ACTIVITY_SNAPSHOT（A2UI 与压缩等 Harness 活动；`tool_availability`/`model_settings` 内部活动不展示）、SUBAGENT_*。人机协作沿用既有 REST 控制（暂停/取消/补充输入/续跑/Proposal/接管）与 A2UI 动作；尚未使用 AG-UI 1.0 interrupt/resume。

**A2UI v1.0**：信封 `createSurface / updateComponents / updateDataModel / deleteSurface`，邻接表组件、`{"@path"}` 绑定、模板 `children: {path, componentId}`、白名单函数（formatNumber 等，无 openUrl）。目录 `yzpt://a2ui/catalog/v1`：Text、Image（仅 `attachment:`/`artifact:`/`data:image`）、Icon、Row、Column、List、Card、Tabs、Modal、Divider、Button（仅 event 动作）、TextField、CheckBox、ChoicePicker、Slider、DateTimeInput，以及 Metric、DataTable、EntityLink、Badge、BarChart（`data` 列表或 `@path`，CSS 条形，按 `max` 或最大值缩放）；Button 可用 `text` 代替子组件。信封容错：`version` 写成数字 1.0、放进载荷内或缺省、单个信封对象、缺少 `createSurface` 外层、组件以 id 为键的对象或 JSON 字符串，均规范化后再严格校验组件。校验失败以普通工具结果返回（`rendered: []` + 具体错误），不消耗工具重试额度，界面中该步骤标为失败；附件、记忆工具的重试额度为 3。限制：每次 ≤96 KB、每界面 ≤200 组件、每 Run ≤24 界面。动作 `POST /runs/{id}/a2ui/{surface}/actions` 校验名称与来源按钮后：运行中→补充输入，已结束→同会话新 Run（`[A2UI action]` + JSON）。

官方 quickstart（Travel A2UI，`a2ui-project/labs/samples/travel-a2ui`）：Python 3.11+、Node 20+（Web，React 渲染器）、Flutter 3.38+（移动），可选 Gemini Key；`quickstart.sh` 在 macOS/Linux（Windows 用 WSL）启动 8080 端口服务。它演示同一 Agent 消息被不同渲染器绘制。本项目不运行该示例作为依赖（D-45 不引入 WSL 前置），而是在 Vue 中实现受信目录渲染器；官方无 Vue 维护渲染器。

**Classic 页面入口（2026-11-17）**：`show_classic_page` 使用已保存的实验/观测/数据 ID，生成持久化的 `ClassicLink` 按钮；支持实验概览、观测地图、属性表、数据表、作业、目录和表型分析页。点击才切换至 Classic 并选择目标，不回传为 Agent 提问、不创建 Run。服务端校验对象关系，客户端点击时重新读取层级、校验项目与目标，保留未保存编辑的离开确认。`render_ui` 也可使用目录组件 `ClassicLink{page,workspaceId,experimentId?,observationId?,datasetId?,label?}`；组件仅接受白名单页面，不接受 URL 或脚本。

实验、观测和传感器的增删改与 `domain.changed{operation:hierarchy.changed}` 在同一事务持久化；共享工作台订阅后刷新列表，订阅快照恢复和切回 Classic 时也重新读取层级。刷新不切换当前实验或观测。

2026-11-18 导航恢复增量：`show_classic_pages` 用 pages 选择器从保存数据生成整组入口（或用 links 指定少数目标），`list_classic_pages` 分页读取导航目录；无需逐个读取影像或手写复杂 A2UI。归一化层在结构数组位置兼容 item 包装和 kind 信封，失败返回字段级恢复契约。提示词/技能区分页面列举与实际按钮生成，成功后停止重复渲染。真实故障计数、模型复验与限制见 [21](21-navigation-harness.md)。

## 6. 记忆、附件、引用

- **记忆**：`search_memory / save_memory / update_memory / invalidate_memory / restore_memory`；只读模式或关闭 Agent 写入时仅检索。`scope=user` 为全局偏好，`scope=workspace` 为当前项目约定；每次运行注入记忆协议（何时保存、先检索再更新、不存密钥与过程数据），提示词含“记住/以后/remember”等线索时追加立即保存指令。自动召回 = 置顶（≤3）+ 提示词 trigram 检索命中，合计 ≤6 条、每条 ≤300 字，标注“非权威业务数据”。设置可关闭记忆、自动召回或 Agent 写入。
- **附件**：`list_attachments / inspect_attachment / read_attachment_text / read_vector_attributes / view_attachment_image`。阻止可执行文件类型；上传 ≤25 MB；Shapefile 缺 `.shx/.dbf` 拒绝。路径须经 Electron 文件对话框或拖放授权。
- **引用**：`GET /agent/references?q=&types=` 检索实验、观测、影像、田块、传感器、附件、产物与小区编码；新类型在 `REFERENCE_KINDS` 扩展。

## 7. 语音与主页

- **语音**：`GET /api/v1/asr/status`、`POST /api/v1/asr/transcribe`（16 kHz PCM16 base64，单段 ≤60 s）。前端 `agentic/speech.ts` 以能量门限切句（静音 0.8 s 或 25 s 强制），每 0.65 s 对当前句重解码显示中间结果，解码串行避免乱序；文本插入光标处。安装：`uv run --project backend python resources/tools/setup_asr.py --config-directory "$env:APPDATA\YZPT"`（可加 `--archive` 使用已下载文件）；开发/测试可用 `YZPT_ASR_MODEL_DIR` 指定目录。
- **主页**：`/api/v1/agent/*` 由 `ActiveRuntime` 路由——项目打开时用项目运行时，否则用主页运行时（`agent/home.py`）；全局事件流同样在两者间切换。主页 Agent 工具：附件、记忆、`render_ui`、`list_recent_projects`、项目管理（`get_project`、`create_project`、`open_project`、`delete_project`，D-61/D-62）、`get_current_datetime`；A2UI `EntityLink` 支持 `project` 类型，点击即打开该最近项目。

## 8. 已知限制

- 推理强度与视觉输入需用户在模型配置中声明支持；应用不探测供应商能力。
- 项目会话与主页会话分别保存。可通过历史归档复制可见对话内容；用户级记忆跨两者可用。
- 语音模型约 237 MB，由应用数据目录加载。Windows 安装包会包含构建时已安装并通过校验的模型。
- AG-UI interrupt/resume 与 A2UI 远端函数调用未启用。


## 9. 对话与联网

- **联网**：默认开放 `search_web` 与 `read_web_page`，由模型决定何时调用。可在「设置 → 通用 → Agentic 对话」关闭。输入框的「深度搜索」图标启用多轮查询和来源交叉核对，在模型支持时提高推理强度。有启用的 DeepSeek 档案和密钥时，搜索使用 DeepSeek Search API（`/v1/tools/search`，附带本轮问题作为 `ori_question`，每千次成功请求 5 元），否则使用 Pydantic AI 的 DuckDuckGo 工具（`ddgs` 聚合搜索，无需密钥）（D-68）。联网工具沿用运行预算。点击正文编号或回答下方的网页数量可在右栏查看搜索结果、站点图标、标题和摘要。链接阅读使用 Pydantic AI `web_fetch` 转换为 Markdown，支持 HTML、Markdown、JSON 和纯文本；允许私网与本机地址，云元数据地址始终拦截（D-67）。
- **附件**：项目和全局会话均支持文件选择、拖放和剪贴板图片。PDF、Word、Excel、PowerPoint、文本和图片按需读取。PowerPoint 按幻灯片顺序抽取文字，侧栏预览前 10 页。模型读取图片及 PDF 页面图像仍需要启用视觉输入。
- **消息**：编辑提问或重新生成从该条消息之前的上下文开始，复用原消息的附件和业务绑定。原运行、后续运行和业务结果保留在工作区供审计，当前对话呈现重新生成后的内容。「继续生成」接在最近的公开回答之后，使用独立的 Run 保存，和带预算控制的「继续运行」入口并存。
- **朗读与显示**：启用带 API 密钥的 DeepSeek 模型后，回答可调用 DeepSeek 语音合成朗读和停止，音色在「设置 → 通用 → Agentic 对话」切换。点击朗读时，应用将该回答的可朗读正文发送给 DeepSeek。Mermaid 围栏在回答完成后渲染为静态图表，代码仍可复制。
- **归档**：会话菜单可导出单个会话。「对话历史」菜单可导出当前工作区或导入 JSON。归档 v1 的上限为 20 MB，包含活动分支的标题、时间、可见问答、续写及附件名称。导入创建新的本地会话，可继续对话。文件原件、凭据、设置、工具调用、业务对象绑定和任务记录属于工作区数据。

- **结构化结果**：系列概览、并列比较或含同类字段的结果可通过 `show_result_table` 直接发布为 A2UI 表格，支持逐行附原始来源。Harness 将界面作为 AG-UI 活动流发送并持久化。数字图表、表单和选择器继续走 `render_ui`。
- **站点图标**：优先采用网页声明的图标，其次请求站点的标准图标地址。找不到时，仅将公开站点域名交给 Google 图标服务查询。图标加载失败时使用链接标记。

- **流式生成**：通用组件仍走 `render_ui`。对照表和分节说明优先走 `show_result_table`、`show_result_sections`。Harness 从已有的 AG-UI 工具参数增量构建只读草稿，数据就绪时逐步显示列、行和章节。工具成功返回后在原位置替换为已校验的正式界面。运行出错或停止时清除草稿。既有界面兼容模型在表格行列和容器子节点中生成的 `item` 包装。

公开实现参考：[OpenAI 流式工具调用](https://developers.openai.com/api/docs/guides/function-calling)、[ChatGPT 的 MCP Apps 界面桥接](https://developers.openai.com/plugins/build/chatgpt-ui)、[MCP Apps 的部分参数通知](https://apps.extensions.modelcontextprotocol.io/api/classes/app-bridge.AppBridge.html#sendtoolinputpartial)、[A2UI 数据绑定](https://a2ui.org/concepts/data-binding/)。

## 10. 当前任务推荐

空对话在欢迎标题下显示推荐，已有对话在可见分支最新一轮成功或失败后显示推荐。气泡全文可直接发送；右侧铅笔将全文插入主输入框的光标位置。直接发送保留未发送的草稿、附件与引用。编辑后发送使用当前草稿的附件与引用。两种方式都在当前会话发起新一轮，失败任务仍可使用原有的继续入口。

`POST /api/v1/agent/recommendations` 使用输入框选定的模型。项目请求携带工作区 ID、epoch 与用户保留的选择；全局会话使用主页绑定和 `X-Agent-Scope: home`。后端按作用域读取项目层级、计数、工作流记录、质量标记、公开任务结果、Job 与成果摘要，验证模型返回的事实引用与能力。失败推荐另须引用本轮的实际错误。生成目标为 3–4 条，校验后可返回较少条目。生成请求独立于任务，从生成到重试均不写入对话历史。

可见区域在切换上下文、保存数据、作业完成、成果发布及快照恢复后重新取数。相同事实和模型共享在途请求与短时内存缓存。输入框在后台生成期间可用。推荐就绪后分条渐显，系统开启减少动态效果时直接呈现。模型不可用时可在推荐区重试，未配置模型时沿用模型设置入口。
