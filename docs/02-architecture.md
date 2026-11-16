# 02 · 架构设计

2026-11-16：本文件保留已落地的 Electron/Vue/FastAPI 基础与早期规划。新的 Agent 目标架构见 §9 和 [13-agent-harness.md](13-agent-harness.md)，双模式界面见 [14-agent-workbench.md](14-agent-workbench.md)。现有代码位置以仓库为准，本文目录图不是全量重构要求；Agent 能力尚未实现。

## 1. 总览

```
┌──────────────────────────── Electron ────────────────────────────┐
│  Main 进程 (Node/TS)                                              │
│   · 窗口/菜单/原生对话框/单实例锁/自动更新                          │
│   · 拉起、监控、回收 Python 后端子进程                              │
│   · 暴露给渲染进程的白名单能力 (preload / contextBridge)            │
│                                                                   │
│  Renderer 进程 (Vue 3 + TS)  ──HTTP/SSE (127.0.0.1:随机端口)──┐    │
│   Ribbon · dockview 文档页 · OpenLayers · AG Grid · ECharts   │    │
└───────────────────────────────────────────────────────────────┼────┘
                                                                ▼
┌──────────────── Python 后端 (FastAPI, 单进程服务) ────────────────┐
│  REST API ── 项目/实验/观测/小区/数据集/算法/任务/报告/设置        │
│  SSE      ── 任务进度、日志、状态事件                              │
│  Tiles    ── /tiles/{z}/{x}/{y}  (rio-tiler，读 COG)              │
│  Job Runner ── 进程池 (spawn)：CPU 池 N 个 + GPU 槽 1 个           │
│       └─ 算法插件 (algorithms/*)：GDAL/rasterio/torch/open3d …     │
│  SQLite (yzpt.db) · 工作区文件系统 (COG / 结果 / 报告)             │
└──────────────────────────────────────────────────────────────────┘
```

**核心原则**

1. **渲染进程不碰大文件**：影像、点云、结果文件只在后端读写；前端只传路径、参数，收切片和 JSON。
2. **后端是唯一的数据与计算权威**：界面是后端状态的投影。渲染进程刷新或模式切换不应丢任务；退出整个 Electron 应用会回收后端及其子进程，不承诺关应用后继续计算。后端重启的 Run/Job 恢复须按 13 对账，不能仅凭 UI 重连宣称已恢复执行。
3. **一个 API 契约**：FastAPI 自动产出 OpenAPI，前端 TS 客户端由它**生成**，前后端不手写类型。
4. **耗时操作一律是 Job**：不存在"界面卡住等 Python"的同步调用（旧版模态进度条的问题）。

## 2. 技术选型

| 层 | 选型 | 备注 |
|---|---|---|
| 桌面外壳 | Electron（采用开工时最新稳定版）+ `electron-vite` + `electron-builder`(NSIS) | 无边框窗口 + 自绘标题栏（03 §6） |
| 渲染 | Vue 3 `<script setup>` + TypeScript(strict) + Vite + Pinia | 路由非必须（单工作台），用 dockview 管文档页 |
| UI 库 | Element Plus（表单/对话框/树/下拉等，`size=small`） | Ribbon 自研；用 CSS 变量统一主题 |
| 数据表格 | AG Grid Community（MIT） | 属性表/结果表/目录，虚拟滚动 |
| 图表 | ECharts 5 | 趋势图、相关矩阵热图、散点回归 |
| 地图 | OpenLayers | 栅格切片、矢量编辑、量测、卷帘、鹰眼 |
| 停靠/文档页 | dockview-vue | 左面板 / 中央文档页 / 底部面板，布局可序列化；落地前验证 Vue 3 兼容性 |
| 图标 | `@fluentui/svg-icons`（MIT） | 提供 16/20/24/32/48 多尺寸，适合 Ribbon 大小图标 |
| 三维 | three.js | 点云结果查看（P1） |
| 后端框架 | FastAPI + Uvicorn + Pydantic v2 | 继续作为本机业务入口 |
| Agent 主控（计划） | Pydantic AI + Harness | 唯一模型/工具循环；不使用 LangGraph 显式业务编排 |
| Agent UI（计划） | 兼容版本的 AI SDK UI / `@ai-sdk/vue` | Python adapter 直连；AI Elements 的 React 交互原语按 Vue/现有主题适配，不增加 TS Agent 主控 |
| 持久层 | SQLAlchemy 2 + Alembic + SQLite(WAL) | |
| 栅格/矢量 | GDAL(rasterio wheel) · rasterio · pyproj · shapely 2 · pyogrio/geopandas · rio-tiler | 分区统计可用 rasterio 窗口读取或 exactextract，实测再定 |
| 机器学习 | PyTorch(CUDA) · onnxruntime · opencv · scikit-learn · statsmodels · open3d | |
| 报告 | python-docx / docxtpl · openpyxl · matplotlib(报告内图) · reportlab(PDF) | 替换 Aspose/Xceed |
| 依赖管理 | `uv`（锁文件）+ pnpm workspaces | |
| 测试 | Vitest · pytest · Playwright(Electron) | 08 §5 |

## 3. 历史目录规划与增量演进

下图是早期拆分意图。当前后端实际主要是 `backend/app/api.py`、`core.py`、`db.py`、`jobs.py`、`model_library.py` 等模块，不能据此先把所有模块搬家。A1 只抽取本次能力需要的共享服务；Agent 新模块按 13 §2 增量添加。

```
yzpt-next/
├─ apps/desktop/
│  ├─ electron/
│  │  ├─ main/            主进程：app 生命周期、窗口、后端管理、IPC handler、更新
│  │  └─ preload/         contextBridge：`window.yzpt = { backend, dialogs, shell, app }`
│  └─ src/                渲染进程
│     ├─ app/             应用壳：布局、主题、命令注册表、i18n
│     ├─ ribbon/          Ribbon 组件 + manifest（03）
│     ├─ docs/            文档页类型：map / grid / chart / report / task / algorithm …
│     ├─ features/        按业务域：project / plot / preprocess / analysis / selection / export / system
│     ├─ map/             OpenLayers 封装：图层管理、样式、编辑、量测、导出
│     ├─ api/             OpenAPI 生成的客户端（勿手改）
│     └─ stores/          Pinia
├─ packages/
│  ├─ ui-ribbon/          （可选）把 Ribbon 抽成独立包，便于单测与复用
│  └─ shared/             TS 共享类型（命令 ID、feature flag、事件名）
├─ backend/
│  ├─ app/
│  │  ├─ api/             路由（按资源分文件）
│  │  ├─ core/            配置、日志、错误、安全（token）、事件总线
│  │  ├─ db/              模型、迁移(alembic)、仓储
│  │  ├─ jobs/            任务模型、调度器、进程池、事件
│  │  ├─ gis/             导入/COG/切片/分区统计/导出
│  │  └─ reports/         报告生成
│  ├─ algorithms/         算法插件（每个一个目录，含 algorithm.yaml）
│  ├─ tests/              含 golden 样例与对比脚本
│  └─ pyproject.toml / uv.lock
├─ resources/             模板、示例数据（脱敏小样）、默认样式、算法清单、模型清单(manifest)
├─ .github/               CI（lint/测试/OpenAPI 漂移，按需）
└─ README.md · CONTRIBUTING.md · AGENTS.md
```

## 4. 进程间通信

| 通道 | 用途 | 说明 |
|---|---|---|
| HTTP REST | 一切业务操作 | `Authorization: Bearer <token>`；仅 `127.0.0.1`；CORS 只放行应用自身 origin |
| SSE `/events` | 任务进度、日志、后端状态 | 当前为有限内存事件；A1/A2 才新增持久游标/快照恢复，不把进程重启后的内存事件误称为完整回放 |
| Tiles `GET /tiles/...` | 地图影像切片 | 用查询参数传波段/拉伸/色带，缓存可走 HTTP 缓存头 |
| Electron IPC | 仅系统能力 | `dialog.open/save`、`shell.openPath/showItemInFolder`、窗口控制、主题同步、应用信息。**不用 IPC 传业务数据** |

**启动握手**：主进程选空闲端口 → 生成随机 token → 以环境变量/参数拉起后端 → 轮询 `GET /health`（含版本、GPU 信息）→ 就绪后创建主窗口，并通过 preload 把 `{baseUrl, token}` 提供给渲染进程。

**错误模型**：统一 RFC 7807（`application/problem+json`）：`code`（稳定的机器码）、`title`（中文人话）、`detail`（可选技术细节，默认折叠）、`job_id`。沿用旧台账的经验：**失败只给用户最后一句人话，Python traceback 进日志**。

## 5. 生命周期与稳定性

- **单实例锁**：`app.requestSingleInstanceLock()`；二次启动聚焦已有窗口。
- **后端守护**：主进程监视子进程；异常退出自动重启一次，并向渲染端发"后端已恢复"事件，渲染端重连 SSE、刷新任务列表。
- **优雅退出**：先请求 `POST /shutdown`（等待在跑任务取消/落盘），超时再杀进程树（Windows 用 `taskkill /T /F`），避免 GPU 进程残留。
- **崩溃隔离**：算法在**独立 spawn 子进程**运行，崩溃/显存不足不会拖垮 API 进程；取消 = 终止该子进程。
- **日志**：`%APPDATA%\YZPT\logs\`，主进程 `electron-log`，后端 `loguru`，按日滚动；"帮助→导出诊断包"一键打包日志 + 环境信息。
- **配置**：用户设置存 `%APPDATA%\YZPT\settings.json`（窗口布局、主题、最近项目、算法环境）；**业务数据只存工作区**，不混放。

## 6. 安全基线

- `contextIsolation: true`、`nodeIntegration: false`、`sandbox: true`（preload 仅用受限 API）；禁用 `remote`。
- 严格 CSP；禁止加载远程脚本；外链用 `shell.openExternal` 且做域名白名单。
- 后端只绑定回环地址；token 每次启动随机；路径参数做**工作区/白名单目录校验**（防路径穿越），但用户显式选择的输入文件路径允许工作区外。
- Agent 原生代码执行已由 D-45 确定：通过本机受管 Python/PowerShell 与进程管理实现，不引入代码沙箱，也不要求每次工具调用确认。人工代码编辑器 F-MDL-04 仍可后置，不阻塞 F-AGT-05。上述 Electron `sandbox: true` 是渲染进程设置，与算法/Agent 代码执行沙箱无关，不能因此关闭 `contextIsolation` 或开放 Node 权限。
- 原生工具使用显式 `cwd`、环境变量、超时、输入/输出和进程树管理；这些保证可控、可记录，不构成 OS 权限隔离。绑定 Run 的工作区与输入 revision，不能在异步操作期间跟随全局当前工作区漂移。

## 7. Windows 特有注意事项

- **中文/空格路径是常态**：GDAL、rasterio、opencv(`imread`)、open3d 对中文路径的支持各不相同——统一在后端封装 `safe_open()`（必要时用 `np.fromfile`+`imdecode` 等绕过），并把"中文路径"列为每个算法的必测用例。
- 子进程统一 `PYTHONUTF8=1`、`PYTHONIOENCODING=utf-8`；日志与进度消息按 UTF-8 解析（旧版中文乱码提示的根因之一）。
- 长路径：工作区默认放用户目录下，避免超过 260 字符；安装包启用 `LongPathsEnabled` 提示。
- 需要 **VC++ 2015-2022 x64 运行库**（torch/opencv 依赖）；当前安装脚本尚未实现运行库检测/安装；是否随包提供和提示方式在 A7 以实际依赖与干净机器测试确定。
- 原生 Python/子进程需在干净 Windows 环境实测。当前安装包未实现签名，不能把签名或绕过系统拦截描述为已交付能力；发布策略按 07。

## 8. 性能预算（Spike 阶段实测后修订）

| 项 | 目标 |
|---|---|
| 冷启动到主窗口可交互 | ≤ 4 s（后端就绪与窗口创建并行，窗口先显示骨架） |
| 打开 2 GB 级 COG 并显示首屏 | ≤ 1.5 s；平移缩放 ≥ 30 fps |
| 影像导入（转 COG） | 受 IO 限制；必须后台任务 + 进度，不阻塞界面 |
| 空闲内存（渲染+主进程+后端） | 开发阶段不设上限，仅记录实测值（D-42）；M4 实测约 797 MiB |
| 单个小区属性表 10 万行 | 滚动不卡（AG Grid 虚拟化） |

## 9. Agent 主导目标架构（A0–A7）

```mermaid
flowchart TD
  U["Agent / Classic 工作台"] --> H["Pydantic AI Harness"]
  U --> C["共享领域能力"]
  H --> C
  H --> N["原生文件与代码工具"]
  H <--> M["MCP 适配"]
  M --> C
  C --> J["Job 调度与计算进程"]
  N --> J
  J --> A["版本化数据与产物"]
  H --> R["Session / Run / 事件记录"]
  C --> R
  J --> R
  R --> U
  A --> U
```

这是系统职责图，不是 LLM 的任务流程图。模型根据目标、能力描述、Skill 和执行结果决定下一步，可直接调用领域服务，也可编写临时代码、委派子 Agent 或使用已配置的 MCP。服务只约束输入、业务一致性和资源占用，不替模型预写“规划→专家→执行→审阅”的固定路由。

Harness 负责模型循环、上下文、Skill 加载、子任务、公开活动与运行控制；领域服务负责数据、几何、参数、版本与产物的业务正确性；Job 负责耗时计算、CPU/GPU 排队、执行期限、进程树与取消。SQLite 和文件产物记录共同承载恢复依据，Pydantic 状态持久化不能替代实际计算副作用的对账。

原生执行分短工具和受管 Job；长时 GIS、训练、批处理从一开始就作为 Job，不能先运行一次代码再为持久性重跑一遍。MCP server 与 GUI 使用同一领域能力实现；本地 Harness 不必绕 HTTP/MCP 调用自己的 Python 服务。首期不叠加 Temporal、DBOS、云端 Agent 托管或常驻系统服务；出现实际跨机器运行需求时再以独立决策扩展。

用户模型配置决定外部推理请求；工作区、原始大影像和训练数据默认留在本机，向模型提供需要的结构化摘要、有限预览和产物引用。原生执行不等于全部离线；界面要能显示当前模型连接和任务上下文。完整凭据不进入 renderer、聊天记录或诊断包。

