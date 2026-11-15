# 02 · 架构设计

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
2. **后端是唯一的数据与计算权威**：界面是后端状态的投影；刷新/重启界面不丢任务。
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
| 后端框架 | FastAPI + Uvicorn + Pydantic v2 | |
| 持久层 | SQLAlchemy 2 + Alembic + SQLite(WAL) | |
| 栅格/矢量 | GDAL(rasterio wheel) · rasterio · pyproj · shapely 2 · pyogrio/geopandas · rio-tiler | 分区统计可用 rasterio 窗口读取或 exactextract，实测再定 |
| 机器学习 | PyTorch(CUDA) · onnxruntime · opencv · scikit-learn · statsmodels · open3d | |
| 报告 | python-docx / docxtpl · openpyxl · matplotlib(报告内图) · reportlab(PDF) | 替换 Aspose/Xceed |
| 依赖管理 | `uv`（锁文件）+ pnpm workspaces | |
| 测试 | Vitest · pytest · Playwright(Electron) | 08 §5 |

## 3. 目录结构（脚手架时创建）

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
├─ .github/               CI（lint/测试/OpenAPI 漂移/许可证扫描）、Issue/PR 模板（托管平台定后调整）
└─ LICENSE · NOTICE · THIRD_PARTY_NOTICES.md · CONTRIBUTING.md · SECURITY.md · CITATION.cff   开源必备文件（07 §5.2）
```

## 4. 进程间通信

| 通道 | 用途 | 说明 |
|---|---|---|
| HTTP REST | 一切业务操作 | `Authorization: Bearer <token>`；仅 `127.0.0.1`；CORS 只放行应用自身 origin |
| SSE `/events` | 任务进度、日志、后端状态 | 单一事件流 + 按 `job_id` 过滤；断线自动重连并用 `Last-Event-ID` 补事件 |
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
- 自定义脚本（F-MDL-04）默认关闭；开启前需单独设计沙箱与确认弹窗。

## 7. Windows 特有注意事项

- **中文/空格路径是常态**：GDAL、rasterio、opencv(`imread`)、open3d 对中文路径的支持各不相同——统一在后端封装 `safe_open()`（必要时用 `np.fromfile`+`imdecode` 等绕过），并把"中文路径"列为每个算法的必测用例。
- 子进程统一 `PYTHONUTF8=1`、`PYTHONIOENCODING=utf-8`；日志与进度消息按 UTF-8 解析（旧版中文乱码提示的根因之一）。
- 长路径：工作区默认放用户目录下，避免超过 260 字符；安装包启用 `LongPathsEnabled` 提示。
- 需要 **VC++ 2015-2022 x64 运行库**（torch/opencv 依赖）；安装器静默检测并安装（旧版随包带的是"微软运行库集合.exe"）。
- 杀毒软件可能拦截内嵌 Python/子进程：安装包做签名，文档里给出白名单说明。

## 8. 性能预算（Spike 阶段实测后修订）

| 项 | 目标 |
|---|---|
| 冷启动到主窗口可交互 | ≤ 4 s（后端就绪与窗口创建并行，窗口先显示骨架） |
| 打开 2 GB 级 COG 并显示首屏 | ≤ 1.5 s；平移缩放 ≥ 30 fps |
| 影像导入（转 COG） | 受 IO 限制；必须后台任务 + 进度，不阻塞界面 |
| 空闲内存（渲染+主进程+后端） | ≤ 800 MB（不含正在运行的算法） |
| 单个小区属性表 10 万行 | 滚动不卡（AG Grid 虚拟化） |
