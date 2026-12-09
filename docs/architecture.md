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

用户启用 [MCP Server](agent-runtime.md#mcp-server) 后，同一后端在独立的本机回环端口提供受 Bearer 认证的 Streamable HTTP。该端口复用领域服务、Job 与项目生命周期，只挂载外部 MCP。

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

## 历史与查询性能

- SQLite 连接池复用最多 5 个空闲连接，嵌套事务所需的溢出连接归还后关闭；仍保留工作区锁、WAL、提交耐久性和切换时的连接回收。迁移 `0003` 为事件类型、会话／父 Run、运行状态及领域实体查询建立索引；已有项目升级前沿用数据库备份流程。
- 全局 `/events` 在数据库中排除独立 Run 流的文本帧，直接投影同一批次的事件元信息；历史积压按页连续回放，仅在追平后等待轮询。事件 ID、顺序、Classic 载荷和工作区 epoch 契约保持不变。
- 任务视图只读取工具与子任务事件；会话和子 Run 查询在数据库中筛选。重连时，当前生产者已净化的 AG-UI 从持久游标继续；旧日志仍重建文本过滤状态。HTTP 层按已读取的一页聚合最多约 64 KiB 的 SSE 帧（单个更大帧原样传输），页末立即发送，包括单个实时增量；不等待后续 token 填满。
- Vue 对话按块类型与 ID 查找索引，保留响应式对象访问；撤回、替换和草稿移除会失效重建索引。首屏读取最近 3 轮，较早正文只在用户上滚或搜索定位时读取；窗口外组件回收，消息顺序、阅读锚点和交互状态保留。活跃任务与 Classic 简聊继续独立跟随，组件卸载不取消 Run；切会话／新任务取消旧显示队列，重连继续读取持久游标后的补丁。主页快照与事件订阅必须同属 `home`，默认事件源切换时须重新取快照，不能把项目 epoch 与主页游标混用。
- 显示快照是可丢弃的公开 AG-UI 初始化序列和原子游标，使用同一个前端 reducer 恢复完整显示；缓存按投影版本、数据库来源和运行事件版本校验，不能跨未解决的 `model.frame_pending`。旧日志的公共过滤、A2UI 转换、失败尝试撤回和迟到补丁仍适用；终态不代表永久不变。任务面板批量查询版本，仅返回变化的任务；版本覆盖子 Run 与审批后继，不能按文本 token 重拉整段会话。
- Agentic 启动预取对话渲染模块，与后端就绪等待重叠；纯主页不加载 Classic 工作台和 Ribbon，有项目时等待模块、组件挂载及地图真实首帧。隐藏的成果侧栏在首次打开时挂载预览，之后保留组件状态。后端把执行专用 Harness／工具及提供方适配延后到执行入口；MCP 配置保持轻量，首次通过认证的 MCP 请求共享一次服务初始化，SDK 生命周期由同一任务持有和关闭。数据库迁移、中断恢复及 Job／Bot 对账仍在原启动边界完成。冷启动须从新进程单独计时，结合原生窗口显示与视口内内容，区分首次数据库升级、已升级重启和应用内重开对话。
- Job 合并同阶段 100 ms 内的中间进度，保留阶段变化与最终值；测量发布批量预查 ID 并保留冲突检查。表型计算只在窗口内复用数值中间量，中间 TIFF 不重复压缩，正式 COG 的压缩、overview、像元和来源契约保持不变，临时磁盘用量另测。

性能验证必须同时比较完整回放、测量与成果结果，不能用省略内容换取更快的数字。

隐藏主窗口启动时，主页及最终窗口交接的布局等待优先使用两帧；若原生隐藏窗口降频导致 100 ms 内没有完成，则在 Vue 更新后读取实际布局，同时清理帧回调、定时器和取消监听。该回退只确认布局，不表示用户已看到画面。有项目时依据工作区路径保留 Dockview／Classic 面板创建的原两帧等待，再等待可见地图真实渲染完成，不能用尚未赋值的组件 ref 判断是否需要 Classic。普通可见页面仍使用正常绘制等待。

可复现测量方式与证据边界见[开发指南](development.md#性能对照)。
