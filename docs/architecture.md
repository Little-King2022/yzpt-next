# 系统架构

后端是数据与计算的唯一权威。Agentic 和 Classic 是同一工作区的两种入口，均复用领域服务、Job 与成果记录。

```mermaid
flowchart TD
  E[Electron 主进程与 preload] --> V[Vue：Agentic / Classic]
  E --> P[本机 FastAPI]
  V -->|REST / SSE| P
  P --> H[Pydantic AI Harness]
  P --> S[共享领域服务]
  H --> S
  H --> N[原生文件与代码工具]
  M[MCP 适配] --> S
  H <--> M
  S --> J[Job 与受管计算进程]
  N --> J
  H --> R[会话 / Run / 事件]
  J --> D[SQLite 与版本化文件]
  R --> D
  D --> P
```

这是职责关系，不是限制 LLM 推理顺序的业务流程图。

## 进程与通信

| 边界 | 职责 |
|---|---|
| Electron 主进程 | 窗口、单实例、原生对话框、系统文件动作、后端启动／回收、开发版受管重启 |
| preload | 通过白名单向 renderer 暴露系统能力；不开放任意 Node 或任意本地路径执行 |
| Vue renderer | 交互、地图切片、表格、图表、AG-UI 事件展示；不承载 LLM 编排或 GB 文件传输 |
| FastAPI | 认证 API、工作区生命周期、领域校验、事件与任务查询、动态切片 |
| Harness | 模型循环、上下文、工具、Skills、按需子任务与 Run 控制 |
| Job worker | 耗时计算、CPU/GPU 槽、进度、日志、取消与产物发布 |

主进程选择回环随机端口与启动 token，拉起 Python 并检查健康状态，随后向 renderer 提供连接信息。REST/SSE 使用认证连接；切片由后端窗口读取 COG。IPC 只处理系统能力，大文件只传路径、参数和引用。

退出整个应用会回收后端与受管子进程。刷新页面、关闭会话页、切换模式或订阅断开均不等于取消 Run/Job。重开后按数据库、发布记录和进程事实对账，不承诺原位恢复已退出的进程。

## 代码地图

| 路径 | 维护内容 |
|---|---|
| [electron/main](../apps/desktop/electron/main/) | 应用生命周期、后端进程与 IPC |
| [electron/preload](../apps/desktop/electron/preload/) | renderer 白名单桥接 |
| [src/app](../apps/desktop/src/app/)、[src/stores](../apps/desktop/src/stores/) | 命令、导航、共享状态与偏好 |
| [src/agentic](../apps/desktop/src/agentic/)、[src/bot](../apps/desktop/src/bot/) | 会话、个人助理与渠道配置、任务、成果、AG-UI 与 OpenUI |
| [src/phenotyping](../apps/desktop/src/phenotyping/) | 双模式共用的试验／测量／质控／分析／鉴选界面 |
| [src/map](../apps/desktop/src/map/)、[src/documents](../apps/desktop/src/documents/) | 地图、小区编辑和专业文档 |
| [src/ui](../apps/desktop/src/ui/) | Reka 行为原语与统一控件样式 |
| [app/api.py](../backend/app/api.py)、[app/workflow_api.py](../backend/app/workflow_api.py)、[app/bot_api.py](../backend/app/bot_api.py) | 基础、工作流与个人助理／消息渠道 HTTP 适配；其他专用 `*_api.py` 按域拆分 |
| [app/services](../backend/app/services/)、[app/capabilities](../backend/app/capabilities/) | 共享业务实现与 Agent/MCP 工具适配 |
| [app/agent](../backend/app/agent/)、[app/agent/channels](../backend/app/agent/channels/) | Harness、个人助理（Soul／跨项目委派／主动调度）、消息渠道网关（微信 iLink）、会话、模型配置、执行、文件、记忆和协议 |
| [app/jobs.py](../backend/app/jobs.py)、[app/db.py](../backend/app/db.py) | 调度／发布／恢复与工作区持久化 |
| [app/preprocess](../backend/app/preprocess/)、[app/phenotyping](../backend/app/phenotyping/) | 栅格预处理与表型数值计算 |
| [app/analysis](../backend/app/analysis/)、[app/legacy_models](../backend/app/legacy_models/)、[app/pointcloud](../backend/app/pointcloud/)、[app/raster_regression](../backend/app/raster_regression/) | 统计报告、旧模型、点云和栅格回归 |
| [resources](../resources/) | 随包模型、Skills、OpenUI spec、种子、开发／验收工具 |

实际依赖以 [backend/pyproject.toml](../backend/pyproject.toml)、[桌面 package.json](../apps/desktop/package.json)和锁文件为准。不保留一份手写“全量依赖版本表”，也不按早期目录草图搬迁代码。

## 数据与可靠性边界

- GUI、Agent 和 MCP 调用同一服务；UI 命令“打开页面”不是领域计算。工具返回受理成功后，仍须读取关联 Job 与正式成果状态。
- 每次 Run 固定工作区身份、打开生命周期 epoch 与输入版本；异步回调在执行和发布前重新校验，不能跟随当前 UI 切到另一项目。
- Job 创建、幂等键、发布日志与正式领域引用相互关联。文件重命名与数据库不是一个原子事务，恢复必须检查两者。
- OpenAPI 是 API 类型来源：[resources/openapi.json](../resources/openapi.json)与[生成类型](../apps/desktop/src/api/schema.d.ts)由命令更新，不手改。
- `UserError` 向用户返回中文对象与原因，技术细节进日志。长日志只向模型／界面返回摘要与文件引用。

持久化规则见[数据模型](data-model.md)，运行控制见[Agent 运行时](agent-runtime.md)。

## 桌面与原生执行

保留 `contextIsolation: true`、`nodeIntegration: false` 和 renderer sandbox/CSP；外链和系统文件动作走受控主进程接口。Agent 原生脚本具有当前用户权限，工作目录、路径校验与进程管理不构成代码沙箱。

Python 使用受管解释器绝对路径和 UTF-8；路径按参数传递，中文和空格路径必须纳入对应功能验证。Windows CUDA 可选，macOS 用 CPU；算法必须记录实际 provider 和回退原因。新增依赖通过锁文件和环境维护流程管理，不在模型任务中悄悄替换运行环境。

地图／计算性能以窗口化 IO、COG overview、有界结果与任务化处理保证。记录耗时与内存实测，不恢复已取消的全局内存门槛。安装环境与最低硬件要求尚待[发布验收](release.md)。
