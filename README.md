# yzpt-next：育种表型信息筛选平台 · 重构工程

> 状态：**M1–M4 可运行开发版（0.3.0），已补 M5/M6 主线增量**，新增范围见 [17](docs/17-m5-m6-phenotyping.md)。界面按“试验 → 观测 → 小区”重新组织：起始页、试验概览、资源管理器 + 检查器、网格小区、候选结果审阅。已用旧版真实航拍影像、GB 级影像和 ONNX 模型验证导入、自动标注、手动编辑与保存重开。农业准确率仍需人工真值。M4 新增预处理工具、批处理作业、小区影像产物和校正草稿界面；规格见 [docs/12-m4-preprocessing.md](docs/12-m4-preprocessing.md)。重构方案见 [docs/11-ux-redesign.md](docs/11-ux-redesign.md)，实现与实测见 [docs/10-m1-m3-delivery.md](docs/10-m1-m3-delivery.md)。
> 旧版（C# WinForms + ArcGIS Engine）位于 `..\CODE\`，**只读参考，不在其上修改**。
> 协作约定（含 **UI Copywriting Guidelines**）见 [AGENTS.md](AGENTS.md)。

## 当前开发入口：真实表型鉴选工作流

Classic 与 Agentic 共用「表型分析」工作台，可保存试验布局和田间设计、预检并执行多期解析、复核质量、匹配实测及生成鉴选清单。已保存成果可回到精确作业、决定版本和证据文件。实施范围与盐城隔离副本验收见 [24 · 实施记录](docs/24-workflow-implementation-plan.md#trial-workflow-delivery)。

在「表型分析 → 各期株高」选择观测及 DSM，可复用同试验的裸土 DTM，或逐航次从小区过道拟合地面。普通单波段高程影像可在「高程资料」登记角色、垂直单位和基准。预检后点击「开始解析」，在「株高结果」查看各期分布、小区 P95、地面来源及质量标记。Agentic 也可直接提出“提取本试验各生育期的小区株高”。[方法与验证](docs/24-workflow-implementation-plan.md#plot-height-delivery)

| 文档 | 用途 |
|---|---|
| [22 · 工作流审查](docs/22-workflow-review.md) | 当前代码事实、具体断点、真实用户场景与优先级 |
| [23 · 产品与领域契约](docs/23-workflow-product-spec.md) | 整体导航/页面、对象身份、变量/版本、质量、范围与鉴选语义 |
| [24 · 开发任务与验收](docs/24-workflow-implementation-plan.md) | W0–W5 任务卡、源码入口、依赖、兼容迁移、验收与开工指令 |

本地 Coding Agent 按 24 的实际交付和剩余验收继续推进。A0–A7 的能力分组见 [08](docs/08-roadmap.md)，Harness 初始任务与未完成验收见 [15](docs/15-agent-implementation-guide.md)。

## 已有 Agentic 与科学能力

2026-11-17 第二批已完成旧学习模型 ONNX 迁移、点云结构候选和样本到栅格回归的双模式接入，并补齐 Harness 工具与技能。开发中使用真实小麦影像、现有田间 LAS、实际 Job/预测 COG 和 MiniMax 验证；模型分歧、负验证 R²、点云结构候选与 CUDA 回退均保留。详见[迁移记录与实际限制](docs/18-m5-m6-migration.md)，旧经验公式继续待标定。

2026-11-17 已补充 M5/M6 主线：Classic 与 Agentic 共用表型测量、穗数 ONNX、波段公式、分区统计、Recipe、相关/回归/趋势/筛选、地图与报告。已用“2025盐城小麦实验”隔离副本和 MiniMax 验证真实数据链路，仅做定向检查。旧模型与经验指标的未迁移项、数值口径和验收限制见 [M5/M6 交付记录](docs/17-m5-m6-phenotyping.md)，不代表历史全部算法或农学精度已验收。

2026-11-16 已接入首轮 **Pydantic AI Harness + 原生执行环境 + Agent / Classic 双模式** 开发实现。Python 主控可发现领域能力、加载 Skills、按需委派子任务并提交实际 Job；Vue 展示持久会话、公开计划、工具事实、产物和地图证据。Classic 保留原有操作。已使用用户本机 OpenCode 的 MiniMax-M3.1-Flash 完成真实只读工具、Vue 流式显示、自主预处理、中文路径原生脚本、跨 Run 恢复和小区名称 Proposal 验收；已补上 Markdown、差异预览、草稿/版本冲突与人工接管。模型自由文本仍需核对，SubAgent 真实业务评估、人工输入法及安装环境尚未全部通过。实测与限制见 [首轮记录](docs/10-m1-m3-delivery.md#agent-first-delivery) 、[真实模型补验](docs/10-m1-m3-delivery.md#agent-minimax-acceptance) 和 [自主计算/Proposal 补验](docs/10-m1-m3-delivery.md#agent-compute-proposals)。

后续实现使用 [24 的工作流任务卡](docs/24-workflow-implementation-plan.md)，同时遵守 [最新决策](docs/00-decisions.md)、[Harness 规格](docs/13-agent-harness.md) 和 [Agentic 工作区](docs/16-agentic-workspace.md)。A4 的覆盖度 / ExG 已有交付，A5 已有科学能力主线；A6 训练与模型评估仍为后续范围。

计数预算故障后，已补充项目背景、经原生执行验证的项目 Python 工具登记/复用、token 摘要压缩、上下文超限一次重试及硬额度检查点。默认执行预算提高为 128 请求 / 512 工具调用，上下文容量单独配置。真实 MiniMax 与回归证据见 [上下文与工具补验](docs/10-m1-m3-delivery.md#agent-context-tools)；相关增量已按用户授权分步提交，正在运行的旧后端需重启应用加载。

工具库已提供内置能力、项目脚本、MCP 连接与 Skills 的真实目录和管理入口。脚本使用业务名称文件；每次模型请求携带当前实验/观测名称、影像与跨观测小区计数口径，基础问题可直接回答。见 [工具库与层级补验](docs/10-m1-m3-delivery.md#agent-library)。现行 UI 测试只在默认窗口、浅色模式检查功能，不再要求深色模式或窗口尺寸测试。

## 开发启动

Agent 已新增 [办公文档能力](docs/25-office-documents.md)：内置 Word/Excel/PDF Skills、原生生成与文件检查，对话流文档卡片支持预览、另存为、资源管理器定位及默认应用打开。已有运行需重启加载；结构检查、网页预览和外部 Office 排版/重算的验收范围分别记录。

地图右上角“数字底图”可切换无底图、高德地图、高德卫星和高德卫星与路网，Agentic / Classic 共用并记忆选择。在线底图需联网，数据坐标保持原样；显示转换与限制见 [GIS 与地图](docs/05-gis-map.md)。

要求：Windows 10/11 x64 或 macOS 14 及以上的 Apple Silicon、Node.js 24、pnpm 10.28、uv。Python 由 uv 固定为 3.11；Windows 使用 x64，macOS 使用本机架构。

```powershell
uv sync --directory backend --frozen
git lfs pull
pnpm install --frozen-lockfile
npm run dev
```

开发启动会检查并在缺失时安装 Electron 运行文件，首次安装需要联网。

Agentic 听写使用本地 SenseVoice 模型。语音按钮提示模型未安装时，在项目根目录运行以下命令，下载并校验模型；安装后回到应用即可自动刷新状态：

```powershell
uv run --project backend python resources/tools/setup_asr.py
```

Windows 打包会校验并包含已安装的语音模型；未安装时生成的安装包不包含该模型。
Windows 使用 ONNX Runtime GPU，macOS 使用 ONNX Runtime CPU；CUDA 仍只在支持的 Windows 环境中启用。macOS 开发支持尚未完成完整业务验收。

Electron 自动拉起后端、生成随机端口与凭据，并在退出时回收进程。新建项目选择空文件夹；工作区数据与源代码分开存放。已准备本地真实演示资源时，可从起始页或标题栏进入[演示模式](docs/19-demo-mode.md)，自由操作、重置并退出返回原项目。

需要生成桌面应用的构建产物时，在项目根目录运行 `npm run build`（或 `pnpm build`）。产物位于 `apps/desktop/out/`，包含 Electron 主进程、preload 和 Vue 渲染进程；此命令不生成安装包或可搬运的 Python 环境，完整发布流程见 [docs/07-packaging-licensing.md](docs/07-packaging-licensing.md)。

在 Windows x64 上运行 `npm run package:win` 可生成 NSIS 安装包及 SHA-256 文件，路径会在命令结束时输出到终端。打包需要 uv 管理的 Python 3.11、pnpm 依赖和已拉取的 Git LFS 模型；首次运行可能下载依赖和打包工具。安装包包含独立 Python、后端依赖、基础数据和内置模型；CUDA 运行库仍按项目原有方式单独配置，未配置时回退 CPU。

```powershell
pnpm typecheck
pnpm test
pnpm backend:test
pnpm test:e2e
pnpm lint
pnpm api:generate
uv run --directory backend python -m app.diagnostics
```

验证使用类型检查、单测、模板语法检查和 Vite 开发模式下的 Electron E2E；不重新构建 Vue 应用。E2E 只转换 Electron 主进程/preload 脚本，使用临时目录生成测试影像与工作区，产物在被忽略的 `artifacts/`。

当前 ONNX Runtime 1.31.1 使用 CUDA 13；本机 RTX 3060 已验证实际 CUDA 节点执行。可选 NVIDIA 运行库独立存放于 `%LOCALAPPDATA%/YZPT/runtime/cuda-13`，保留 NVIDIA 原许可，不随源码分发；未替换系统 CUDA 11.3。首次配置可运行 `uv run --project backend python resources/tools/setup_cuda.py`，随后重启应用；自定义目录用 `YZPT_CUDA_RUNTIME`。CUDA 不可用时明确回退 CPU。模型选择后校验 SHA-256，作业保留模型引用与运行来源；当前私有项目的模型管理规则见 D-32/D-33，训练与候选版本扩展见 A6。

Classic 操作流程：起始页新建项目（选空文件夹 + 行政区划）→ 新建实验（名称、作物）→ 新建观测（日期、传感器，同时选影像；同试验已有小区时自动沿用）→ 数字小区：网格小区（影像上三点框定 + 行列）或自动标注（审阅候选后并入）→ Ctrl+S 保存。试验设计在概览页就地编辑；图层渲染、小区属性在右侧检查器编辑。项目/实验/观测/田块编码由后端分配，可在对话框中自定义。

新用户默认进入 Agentic 模式，已有布局升级保留 Classic，之后记忆最后模式。在 **设置 → 模型** 选择预置供应商或新建档案。输入 API 密钥并保存，再获取或手动添加模型。可同时启用多个供应商和模型。Agentic 输入框中的模型选择按对话保存，新对话使用设置中的默认模型，已经发起的运行沿用启动时的模型。新密钥以明文写入应用数据目录下的 `credentials/`，不使用系统凭据库，界面和 API 不回显。不要共享该目录。未配置模型时仍可使用 Classic。MCP 接入见 [运行说明](docs/10-m1-m3-delivery.md#agent-first-usage)。

## 产品目标

在 **Electron + Vue 3 + TypeScript（界面）+ Python FastAPI（算法与数据后端）** 的现有单机桌面基础上，构建由 **Pydantic AI Harness** 驱动的育种表型平台。Agentic 模式围绕任务、活动、产物与地图证据组织工作；Classic 模式保留顶部 Ribbon 和完整人工操作。两种模式共享领域服务、数据与 Job。业务对象和能力仍沿以下主线组织，Agent 不受固定调用顺序约束：

```
项目 → 实验 → 观测 → 导入影像 → 数字小区 → 数据预处理 → 参数解析(算法) → 表型筛选 → 报告 / 专题图
```

## 已确定的约束与决策（摘要）

| # | 决策 | 来源 |
|---|---|---|
| 1 | 部署形态：**单机桌面**；可配置模型 / MCP 连接，不做多用户 Web 产品 | 用户 |
| 2 | 运行环境：Win10/11 x64，**默认有 NVIDIA 显卡，使用 CUDA 加速**（无 GPU 时回退 CPU） | 用户 |
| 3 | 开发者精通 Vue3 / JS / TS / Electron / Python，可直接采用该技术栈 | 用户 |
| 4 | 功能：**大部分保留**，范围见 [docs/01-scope.md](docs/01-scope.md) | 用户 + 分析 |
| 5 | 界面：**Agentic / Classic 双模式**；Classic 保留 Ribbon，底层仍是 Vue | 用户 |
| 6 | 演示/占位功能：**保留入口，标"开发中"**，用 feature flag 控制，不写假数据 | 用户 |
| 7 | 旧数据：**不兼容，全新建库** | 用户 |
| 8 | 专题制图 v1：**导出地图图片 + 简易图框**，完整版面编辑器后置 | 用户 |
| 9 | 视觉风格：**Office 2016+ 扁平浅色，可切换深色** | 用户 |
| 10 | **个人私有、非商业项目**：不开源、不考虑许可证；不做软件授权（D-33） | 用户 |
| 12 | 版本控制：私有 GitHub 仓库（Git + LFS），不导入旧 SVN 历史 | 用户 |
| 13 | 小区编码：**短码** `320682RGT01F01P001`（区划码 + 实验码 + 田块号 + 小区序号） | 用户 |
| 14 | 辐射校正 / 几何校正 / 空间配准：**先做交互界面占位**，功能后续实现 | 用户 |
| 15 | 控件文案简洁；Agent 的任务解释、计划和证据可使用完整句子（见 `AGENTS.md`） | 用户 |
| 16 | Agent：**Pydantic AI Harness**，自主规划，无显式 LangGraph 业务编排 | 用户 |
| 17 | 原生 Python / 命令执行；**不采用代码沙箱** | 用户 |
| 18 | AI UI 优先采用兼容的 Vercel AI SDK Vue 能力；官方 React patterns 以 Vue 适配 | 用户方向 + 兼容性落实 |

完整决策与待定事项见 [docs/00-decisions.md](docs/00-decisions.md)。

## 文档索引（建议阅读顺序）

| 文档 | 内容 |
|---|---|
| [00-decisions.md](docs/00-decisions.md) | 已定决策、待定事项、决策原则 |
| [01-scope.md](docs/01-scope.md) | **功能清单与迁移范围**：旧入口 → 新模块，优先级 P0/P1/P2/开发中/不迁移 |
| [02-architecture.md](docs/02-architecture.md) | 进程模型、通信、技术选型、目录结构、安全与生命周期 |
| [03-ui-ribbon.md](docs/03-ui-ribbon.md) | Ribbon 规格、命令系统、停靠布局、主题、各选项卡内容 |
| [04-backend-algorithms.md](docs/04-backend-algorithms.md) | 后端 API、任务系统、**算法插件规范**、CUDA、Python 环境 |
| [05-gis-map.md](docs/05-gis-map.md) | 地图与影像（COG + 切片）、数字小区编辑、样式、专题图导出 |
| [06-data-model.md](docs/06-data-model.md) | 实体、表结构草案、小区编码规则、工作区目录 |
| [07-packaging-licensing.md](docs/07-packaging-licensing.md) | 打包发布、体积策略、仓库与模型、更新 |
| [08-roadmap.md](docs/08-roadmap.md) | 里程碑、验收标准、测试策略、迁移单个功能的 DoD |
| [09-risks.md](docs/09-risks.md) | 风险登记 |
| [10-m1-m3-delivery.md](docs/10-m1-m3-delivery.md) | M1–M3 实现与验证记录 |
| [11-ux-redesign.md](docs/11-ux-redesign.md) | 已有 Classic 交互基础（D-26 – D-30） |
| [12-m4-preprocessing.md](docs/12-m4-preprocessing.md) | M4 已实现预处理与可替换小区裁片规格 |
| [13-agent-harness.md](docs/13-agent-harness.md) | Pydantic Harness、领域能力、原生执行、Skills / MCP / 子 Agent、Run 与 Job |
| [14-agent-workbench.md](docs/14-agent-workbench.md) | Agent 主导工作台、Classic 共享状态、Vercel UI 接入与交互验收 |
| [15-agent-implementation-guide.md](docs/15-agent-implementation-guide.md) | coding agent 任务卡、接入位置、交付与验证方法 |
| [16-agentic-workspace.md](docs/16-agentic-workspace.md) | Agentic 三栏工作区、AG-UI / A2UI、记忆、附件、@ 引用与任务视图 |
| [17-m5-m6-phenotyping.md](docs/17-m5-m6-phenotyping.md) | M5/M6 双模式表型测量、穗数/波段公式、统计、Recipe、地图、报告与实际限制 |
| [18-m5-m6-migration.md](docs/18-m5-m6-migration.md) | 旧学习模型、点云与栅格回归迁移、真实数据与双模式定向验收 |
| [19-demo-mode.md](docs/19-demo-mode.md) | 真实数据自由演示、场景切换、独立副本与重置 |
| [20-import-skills.md](docs/20-import-skills.md) | 导入流程复盘、数据角色与可见结果、Skills 自建 |
| [21-navigation-harness.md](docs/21-navigation-harness.md) | Classic 页面入口生成故障复盘、Harness 优化与真实模型复验 |
| [22-workflow-review.md](docs/22-workflow-review.md) | 整体 UI、操作和表型鉴选业务的源码审查与下一步方向 |
| [23-workflow-product-spec.md](docs/23-workflow-product-spec.md) | 下一轮产品界面、科学对象、范围/版本、质量与鉴选契约 |
| [24-workflow-implementation-plan.md](docs/24-workflow-implementation-plan.md) | W0–W5 开发任务、代码落点、迁移和具体验收 |

## 与旧代码、旧资料的关系

- 旧代码只用来**理解业务与复用算法脚本**，不做逐行移植。旧版 `MhGIS.*` 底座（约 7 万行）是通用 GIS 平台遗留，大部分不会被主界面触达。
- 可直接复用的资产：`CODE\YZPT\MhGIS.MainSystem\wheat_traits\redbox\{scripts,models,pointcloud_leaf}`（14 个红框算法的 Python 封装与模型）、`DOC\` 下的设计稿与模型资料。
- 业务依据优先级：**V2.0 功能框架设计稿**（`DOC\参考资料\250218-架构业务图&属性字段&数字小区.pdf`） > 旧版实际代码行为 > 旧 README。两者冲突处已在文档中标注。
- 当前已使用独立的私有 GitHub 仓库与 Git LFS。旧 SVN 只读参考，不导入其历史，也不对新工程执行 svn add；旧环境、真实影像、密钥和非 LFS 大文件不进入源码仓库。

## 目录规划（脚手架阶段创建，详见 02-architecture.md）

```
yzpt-next/
├─ docs/                 本指南
├─ apps/desktop/         Electron（main / preload）+ Vue 3 渲染进程
├─ packages/             共享 TS 包（API 客户端、Ribbon 组件库等）
├─ backend/              Python：FastAPI、算法插件、任务系统、测试
└─ resources/            随安装包分发的资源（模板、示例数据、算法清单）
```


