# 13 · Agent Harness 与原生执行规范

2026-11-17：`phenotyping` 与 `phenotype_analysis` 按需工具、两项科学 Skills、测量/Recipe/分析/报告 Job 已接入，Classic / Agent / MCP 共享服务。真实数据、MiniMax 与双模式实测和未迁移范围见 [17](17-m5-m6-phenotyping.md)。Job 工具响应不携带内部几何与分析大快照；A2UI 可链接正式科学结果。下文未更新的目标状态以该交付记录为准，训练不在本轮完成范围。

> 状态：**A0–A3 首轮开发实现，真实供应商模型验收待配置**（2026-11-16）。已接入 Pydantic AI/Harness、共享领域服务、持久运行与双模式工作台；本文仍包含尚未交付的目标契约，不能据此推断训练、Recipe 或全部交互已经实现。实际范围与检查结果见 [交付记录](10-m1-m3-delivery.md#agent-first-delivery)，阶段见 [08-roadmap.md](08-roadmap.md)，基础架构见 [02](02-architecture.md)，算法与数据见 [04](04-backend-algorithms.md)、[06](06-data-model.md)。

## 1. 已定方向与实现边界

采用 **Pydantic AI + Pydantic AI Harness** 作为唯一 Agent 运行时，嵌入现有 Python 3.11 / FastAPI 后端。Electron、Vue、SQLite、COG、原生 NVIDIA 计算环境继续承载桌面产品。
Agent 理解目标、发现能力、选择工具、执行、观察结果并调整计划；不另外引入 LangGraph，不预先用显式 DAG 或固定节点图限制 LLM 的任务规划。任务清单可以修改；业务数据校验、资源调度和状态转换由代码保证。
代码直接在原生 Windows 执行；本路线不采用 Docker、WSL 或云沙箱。这里的 workspace 是工作目录与上下文，**不提供操作系统隔离**；工作目录、工具白名单、路径检查均不能把任意 Python/PowerShell 变成受限沙箱。
Agent 是主要工作入口；Classic 保留地图编辑、参数表单、结果审阅和精细操作。两种界面操作同一批业务对象，不能分别维护数据副本或各自实现一套算法。
完整 Agent 产品至少同时具备 A2 的运行时能力与 A3 的交互工作台；只有聊天框、function calling 或已有按钮的自然语言别名不算完成。

### 1.1 实施前代码基线（09bac42）

| 已核实位置 | 当前事实 | 本路线需要补齐 |
|---|---|---|
| `backend/app/jobs.py` | `spawn` worker、CPU 槽 2 / GPU 槽 1；Job 存 `entity(kind=job)`；`active` 为内存状态 | 可复用提交/取消/发布逻辑；新增幂等请求、持久事件、原生命令、训练类型 |
| `jobs.py:Events` | 仅内存 `deque(maxlen=2000)`，事件序号随进程重启重置 | 数据库事件游标、断线补发和重启后的状态对账 |
| `db.py:Workspace.open` | `queued/running` 标为 `failed(interrupted)`，对应 `cache/<job_id>` 会清理 | 保留中断事实；清理前识别发布日志、持久日志、checkpoint，禁止误删恢复依据 |
| `core.py` | `Access.selected`、`inside` 是应用入口路径校验；设置为 JSON 文件 | 复用业务路径检查；不宣称能限制原生脚本；凭据另存 |
| `model_library.py` | 目录式模型库，当前只接受 `plot_segmentation` / YOLO 分割 ONNX | 增加任务类型、不可变模型版本、训练候选及发布验证 |

本表保留实施前差距；当前已增加 `agent_run / agent_checkpoint / control_request / tool_effect / run_event`、发布对账和原生 executor。实际物理表见迁移 `0002`，接口见生成的 OpenAPI；本文其余目标契约仍须逐项对照实现与验收。

## 2. 运行时组织与依赖兼容

### 2.1 单一循环，选择性组合

由应用自己的 `AgentRuntimeService` 管理运行实例、工作区绑定、输入、事件与取消；内部调用 Pydantic `Agent`，按需组合 Harness capabilities。[S1]
不默认装入完整 `Coder`，也不另造通用多智能体框架。育种数据分析需要的指令、工具、产物和业务上下文由本项目定义；编码能力只是其中一种能力。
增量目录统一为 `backend/app/agent/`：运行/配置、`events.py`事件映射、`ui.py`前端流适配，以及原生workspace/exec适配；`backend/app/capabilities/`承载领域工具和MCP注册。领域逻辑按需小步抽入`app/services/`，现有`jobs.py`不要求先整体重构，也不占用已有ONNX职责的`runtime.py`。
重计算继续进入现有 Job 调度层；子 Agent 不占用 GPU 槽，只有它提交的 GPU Job 才申请该资源。模型推理请求与本地 GPU 算法是两种负载。

| 能力 | 交付约束 |
|---|---|
| 领域 toolsets、上下文注入 | A0 起接通现有服务；Pydantic 入参/返回模型，明确引用和错误码 |
| 按需能力加载、工具搜索 | A2 提供能力摘要与发现工具；先过滤不可用能力，再向模型加载具体 schema |
| Skills、SubAgents | A2 提供真实使用链路；不要求每个任务加载所有 Skills 或生成固定角色团队 |
| 原生文件与 exec | A2 提供 Python/PowerShell、输出产物和取消；不以只有白名单函数替代已选定的原生执行能力 |
| 历史压缩、输出限制、StepPersistence | A2 管理长上下文及恢复证据；不把输出截断当作删除完整日志 |
| MCP client / server | A1 明确契约、A2 接通；外部 MCP 按配置启用，领域服务经同一注册表暴露 |

### 2.2 A0 的版本核查是适配工作，不重新选型

2026-11-16 核验时，上游文档、仓库 main 与已发布包并非同一状态：`LocalWorkspace` 以 POSIX 为前提；main 新增 `WindowsWorkspace` 的提交 `8095ee8355431bdf561d0832528d70d11c18be1a` 晚于 core `v2.68.0`。不能照抄 main 示例就宣称正式包已支持原生 Windows。[S2][S3]
A0 必须记录实际安装的 core/Harness 版本、Python 范围、provider extra、导入路径和 Windows 可用 API；依赖写入项目现有 `uv` 锁文件，不依赖浮动 main 或未经核实的构造参数。
若届时正式版本的 `WindowsWorkspace` 已可用，使用其公开接口；否则实现小型 `NativeWorkspaceAdapter`，桥接正式版本支持的 workspace/capability/toolset 扩展点。适配器负责文件、执行、取消和产物引用，Agent 循环仍由 Pydantic 管理。
若某个 Harness 文件能力要求上游暂未发布的 workspace 协议，先用同一 Pydantic Agent 上的应用工具提供等价能力，并保留适配边界；不能因此停工、改用另一套框架或引入 WSL。
兼容验证包括中文/空格路径、Python 3.11、Windows PowerShell / 可用的 PowerShell 7、安装后的受管解释器和 provider 工具调用；本文件不承诺已在用户电脑通过这些验证。

本轮实际锁定 `pydantic-ai-slim[mcp,openai]==2.68.0`、`pydantic-ai-harness[skills]==0.68.0`。安装包中的 `LocalWorkspaceBackend` 在 Windows 实例化会拒绝运行，未包含可直接采用的 Windows workspace；已用应用原生工具及 Skills 文件适配连接官方扩展点，继续复用官方 Agent、Planning、Skills、SubAgents、StepPersistence 和压缩能力。开发机 Python、PowerShell 7/5.1 与中文路径实测见交付记录；安装后的干净机器检查仍未完成。

## 3. 领域能力：GUI、Agent、MCP 的共同入口

调用关系为 `Classic REST / Agent tool / MCP tool → 同一领域服务 → Job / 数据库 / 算法`。服务内调用不必绕一次 HTTP；HTTP、Pydantic tool、MCP 都只是适配层。
前端命令注册表的“打开窗口、切换选项卡、选中图层”属于 UI command，不能直接作为领域工具注册表。领域操作应是“读取观测数据集”“提交预处理”“计算覆盖度”“登记模型候选”等可独立验证的业务动作。
保留少量单独的展示动作，如定位小区、打开结果图层；它们由前端事件消费，返回展示状态，不冒充算法成功或数据写入。

### 3.1 能力注册与调用契约

| 字段 | 要求 |
|---|---|
| `capability_id / version` | 稳定标识与契约版本，不使用中文按钮名作为机器标识 |
| `summary / input_schema / output_schema` | 简短用途；正式参数和结果由 Pydantic 模型导出 |
| `requirements` | 数据种类、波段语义、CRS/单位、模型任务、可用依赖、CPU/GPU需求 |
| `effect / execution` | `read / write / compute`；同步元数据或持久 Job；是否允许并发 |
| `availability` | `available / unavailable` 和机器原因；未实现算法不进入可执行工具集合 |
| `context / revision` | 工作区、观测、小区集合、输入数据版本；不依赖前端当前选中项推断隐含参数 |

初始工具集合只放上下文、能力发现、任务状态和产物读取等基础操作；按用户目标及当前数据加载算法或训练工具。发现只返回元数据，不执行算法、不启动模型加载、不读取整幅栅格；当前任务范围已经授权的能力加载后可直接调用，无须因“刚发现工具”再请求确认。
普通原生代码、读数、计算和派生结果创建按既有任务授权执行，不设逐步审批。成果审阅用于查看、调整和采用结果，不是每次工具调用或代码执行的审批门；超出任务范围或现有破坏性确认规则适用时才处理具体事项。
业务返回至少包含 `status`、对象引用、有效输入/参数摘要、告警及可读错误；异步返回 `job_id`，完成后另取 `artifact_ids / dataset_ids / measurement_refs`。禁止仅返回“已完成”而没有证据引用。
缺少NIR时拒绝需要NIR的算法，缺少地形基准时不虚构株高；模型可换方法或请求补充输入。此类业务约束属于工具校验，不是替LLM规定规划路径。
模型输出的ID、路径、枚举、范围必须由服务验证；不要把自然语言拼进SQL或shell。API、Agent和MCP对相同输入返回相同业务错误。
读取影像时默认回传元数据、缩略图、窗口预览和统计；GB级像元保持在后端，不能塞入prompt、MCP响应或渲染进程。

### 3.1.1 数据导入（2026-11-17）

本轮复盘增量：内置 `data-import`、适配导入的 `create-skills`，新增源目录/元数据检查与导入摘要核验，以及 `skill_authoring` 项目技能注册能力。登记复用工具库服务并保留版本/历史，下一 Run 加载；格式校验不等于科研或真实模型验收。流程、来源、测试范围与限制见 [20 · 导入与技能自建](20-import-skills.md)。

2026-11-17 导入补齐：项目 Agent 可按需加载 `data_import`（`read_import_context`、
`ensure_import_experiment`、`ensure_daily_observation`、`submit_data_import`、
`submit_plot_mask_import`、`save_imported_plot_mask`、`arrange_observation_rasters`）。同一实验按自然日创建/复用观测，
同日多影像归属同一观测；冲突或多次既有观测不得悄悄挑选。Classic 栅格导入与 Agent
复用 `services/importing.py` 的 Job 提交和现有 COG 发布链路。Agent 使用用户明确指定的
绝对源路径，不要求 supervisor 代选文件；这不改变 Classic 文件对话框的授权规则。
每个栅格记录 `data_role`、`source_group`、源路径/文件签名，DSM/掩膜不继承 RGB 波段语义。
矢量掩膜导入保留 Shapefile 文件族并登记 `kind=vector` 的只读源副本；保存数字小区仍调用
`Plots.save`，仅接受空观测，保留原属性和源要素 ID，标准编码由领域服务分配，同一 Job
重复保存不重复写入。已有小区和人工草稿一律拒绝覆盖。此增量没有增加外部 MCP 导入工具，
也不代表像素级配准、DSM 垂直基准或科研有效性已经验收。

影像顺序工具接收该观测全部栅格 ID 的自上而下列表，仅修改显示顺序并发布领域事件。
缩略图独立优先选择 RGB；DSM 默认置底。Agent 保存小区后前端按版本刷新，人工草稿
继续保留冲突保护。复验记录见 [导入显示修复](10-m1-m3-delivery.md#import-presentation-fixes)。

### 3.2 MCP 边界

内置能力先直接调用领域服务；MCP server复用同一契约，供其他智能体或外部客户端访问。MCP client按配置接入用户需要的外部能力，不以“支持MCP”为由默认打开所有远程服务。[S7]
本地MCP连接仍绑定工作区、运行身份和允许的工具集；stdio进程由后端管理退出，HTTP入口延续回环监听/凭据约定，不形成新的公网服务。
工具目录记录服务来源和版本；外部MCP结果按数据处理，不能覆盖产品约束、模型凭据或用户指令。写入工作区最终仍走本地领域校验。
同一写操作可能从GUI、Agent或MCP重复到达，统一使用 §6 的幂等提交与版本检查；MCP协议本身不保证业务操作只执行一次。

## 4. 原生文件与 exec 契约

### 4.1 工作目录与解释器

每次运行创建 `results/agent/<agent_run_id>/`，保存脚本、stdout/stderr、结果清单与派生文件；临时内容放其专用工作目录。正式日志与脚本不放会被通用清理删除的 `cache/`。
Python使用当前安装/开发环境中**已确认的受管解释器绝对路径**，通常来自后端 `sys.executable`；不依赖用户PATH上的未知 `python.exe`，不激活旧venv，不自动改动系统Python。
PowerShell优先使用已检测的`pwsh`，否则使用Windows自带PowerShell；版本和实际可执行路径写入执行记录。脚本文件配合参数数组启动，默认`-NoProfile -NonInteractive -File`，避免用户路径的二次命令解析。
能力可读取经领域服务解析的数据路径、生成脚本并执行分析；现有`inside`/`Access`继续约束应用文件接口，但原生脚本拥有当前Windows用户权限，`cwd`、FileSystem root和参数校验不是OS边界。[S2]
不在Agent界面把这种执行称为“安全沙箱”。产品可记录操作、控制工具暴露和恢复结果，但不得宣称阻止脚本访问工作区外文件或网络。

### 4.2 短命令与持久命令

| 操作 | 执行要求 |
|---|---|
| `read / write / edit / list` | 文件工具返回有界内容与相对引用；写入保留来源、脚本版本或内容hash |
| 短 `exec` | 保存命令/脚本后执行；配置明确超时、捕获输出、支持取消，返回退出码与日志artifact |
| 长命令、栅格处理、训练 | **先创建持久Job再启动进程**，立即返回job_id；不得只在Agent任务或HTTP连接内等待 |
| 查询与停止 | 按job_id读取状态、增量日志和产物；停止最终由执行层确认进程树退出 |

短命令阈值在A0实测后固定为运行配置，首版可用30秒；不能先执行未知长任务，超时后再以“转后台”为名重复启动。已知大数据/训练工作直接走Job，短命令超时明确失败。
原生执行请求记录 `execution_id, agent_run_id, parent_agent_run_id?, job_id?, interpreter, argv/script_ref, cwd, env_names, timeout, started_at, exit_code, log_refs`；敏感env值不进入事件或prompt。
传给子进程的环境变量按需要构造，保留Windows运行必需项、受管Python/CUDA配置和显式业务变量；不复制全部环境，不把LLM API key交给生成脚本。
Python设置`PYTHONUTF8=1`、`PYTHONIOENCODING=utf-8`；PowerShell显式配置输出编码。兼容Windows PowerShell 5.1时脚本编码需实际验证，必要时采用UTF-8 BOM；不要假定它与PowerShell 7的默认编码相同。
stdout/stderr分流落盘并持续刷新；工具只返回首尾片段、截断标志、字节数和artifact引用。解码错误保留原始日志并记录编码，不能因一条GBK输出丢掉整个作业结果。
取消采用协作信号与宽限期，随后结束所属进程树；优先使用Windows Job Object或等效的受管进程树方案。记录进程身份，不能只凭可能被复用的PID终止进程。
后台子进程必须登记归属；禁止靠PowerShell detached进程逃离任务管理。窗口关闭、后端重启、用户取消均按 §6 对账，不把子Agent结束等同于计算进程已退出。
每个Job受理时持久化执行策略：默认保存`max_runtime_seconds`，实际启动时计算并保存`deadline_at`；确需持续运行则显式保存`mode=supervised`及心跳/无进展阈值、停止条件、退出清理策略，不能用缺失timeout表示无限运行。策略可继承任务类型默认值，实际采用值必须可查。
Job supervisor独立于Agent task执行期限检查、心跳/进度监测、取消和进程树回收，并持久化触发原因；Agent暂停、预算耗尽或结束后仍由它管理。Supervisor退出按应用关闭策略清理所属进程，重启先对账；不得遗留只能靠已退出LLM循环管理的进程。
新增依赖通过明确的环境维护流程安装并更新锁定记录；缺依赖应给可操作错误。Agent可提出依赖变更，不能静默替换受管环境中的GDAL、ONNX Runtime或CUDA组合。

### 4.3 常用文件操作（2026-11-21）

`native_files` 提供项目文件列表、读取、信息查询、通配符查找、文本检索、SHA-256、创建目录及复制。复制分块进行并拒绝覆盖目标。`code_workspace` 支持会话草稿的复制、移动和重命名，改动时检查源版本。已登记的附件、作业结果和其他项目数据由领域工具管理。

`delete_files` 接受明确指定的普通文件，`code_delete_file` 处理指定的会话草稿。默认进入系统回收站。永久删除使用 Pydantic AI 的工具审批：工具抛出 `ApprovalRequired`，运行以 `DeferredToolRequests` 结束并置为 `waiting_approval`，AG-UI `RUN_FINISHED` 带 interrupt；用户在对话卡片中确认或保留后，`POST /agent/runs/{id}:approve` 创建续跑运行，以 `DeferredToolResults` 执行或拒绝该调用。用户未确认而发送新消息时，该调用记为未获批准，不会执行。回收站操作失败时返回该项失败。删除前核对实际位置和文件状态，保护项目数据库、应用私有文件、目录及链接。会话和成果引用保留，以便恢复文件后重新访问。

Windows 使用 `IFileOperation` 的 `FOFX_RECYCLEONDELETE`。macOS 和 Linux 使用 Send2Trash。Agent 将文件操作和领域写入交给专用工具，原生执行继续用于临时分析、诊断和受管计算。 [Windows 回收标志](https://learn.microsoft.com/en-us/windows/win32/api/shobjidl_core/nf-shobjidl_core-ifileoperation-setoperationflags) · [Send2Trash](https://pypi.org/project/Send2Trash/)

## 5. AgentRun 与 Job：两种生命周期

### 当前实现补充：业务上下文与工具库

`project_context.project_facts` 每次请求从共享工作区读取项目、绑定实验/观测的名称和 ID、观测数量、当前观测影像数量及有界列表。观测绑定解析其父实验，也支持只选择实验；没有选中对象时不得把首项当作当前对象。名称/标签作为 JSON 数据，不能作为指令。已有基础事实直接用于回答，只在缺失或截断时调用工具。

业务关系为项目 → 多实验 → 多观测 → 多影像。数字小区是跨生育期复用的实验单元，当前数据库按观测保存几何、属性和版本；`Plot.id` 是观测记录 ID，`(experiment_id, plot_code)` 才是跨观测编码对齐键。分别提供当前观测记录数、项目记录总数和实验/项目去重编码数；不同编码不能靠几何或名称猜测物理同一性。本文不引入新的物理小区主表迁移。

`/agent/library` 枚举实际工具注册、项目脚本、应用 MCP 配置及真实 Skills 目录。内置工具和内置/用户目录技能支持当前项目启停；内置实现不可在 GUI 改写或删除，`load_capability` 保持必需。项目脚本和项目技能支持增改删，MCP 支持 HTTP/stdio 配置增改删与独立工具发现。停用影响后续实际 Harness 加载。连接凭据仅保存环境变量名引用；没有配置连接时不伪造条目。

脚本来源文件为 `.agent-tools/<业务名>/<sha256>/<业务名>.py`，可设中文显示名称。旧哈希文件在打开项目时按校验和复制迁移，保留旧文件供历史产物引用。新增/改写脚本经受管原生 Python 实际执行验证后登记；失败保留执行记录。修改使用 revision 冲突校验，运行中禁止管理变更。删除脚本注销目录记录并保留源文件；项目技能修改/删除保留 `.history` / `.deleted` 副本。管理变更不是静默删除历史证据。

`AgentRun`记录一次目标驱动的推理、工具使用、委派、等待和总结；`Job`记录一次真实计算及其进程、进度、结果发布。一个AgentRun可提交多个Job，也可不提交Job；Classic可以独立提交Job。
对话按`conversation_id`分组，每次继续生成新的`agent_run_id`；子Agent有自己的run_id并关联parent，不复用父运行的tool_call_id空间。恢复上下文不等于复用同一次物理执行。
后台运行由FastAPI生命周期内的runtime service持有；创建请求持久化后即返回run_id。SSE/WebSocket仅订阅状态，浏览器刷新、切换模式或HTTP断开不取消run。
后端随Electron退出仍会停机；首版不承诺应用退出后继续计算。退出前停止新任务、请求取消、落盘并清理所拥有进程；崩溃后按 §6 标记中断与对账。

### 5.1 应用持久状态

| 记录 | 最低字段/约束 |
|---|---|
| `agent_run` | conversation/parent/root、目标、workspace_id、workspace_epoch、上下文版本、状态、模型配置快照引用、预算/用量、起止时间、错误、结果引用、`continuation_run_id`及续跑时间 |
| `agent_message / checkpoint` | 消息序号、角色、内容/大内容引用、SDK序列化版本、完整性状态；不得存明文凭据 |
| `run_event` | 工作区内单调event_id、run/job/execution关联、类型、UTC时间、JSON载荷；先提交后推送 |
| `control_request` | `request_id, run_id, action(pause/cancel/continue), payload_hash, status(pending/acknowledged), received_at, acknowledged_at, outcome, successor_run_id?`；请求唯一，结果可查询 |
| `tool_effect` | 运行与调用ID、operation_key、输入摘要hash、started/completed/failed/unknown状态、job/产物引用；operation_key唯一 |
| 现有 `job` 的扩展 | owner_run/root、独占/共享归属、续跑继承关联、实际执行策略/期限、进程身份、取消及supervisor状态；不能只存在内存控制字典 |
| `artifact` | 不可变ID、类型、相对路径、hash、大小、生成run/job、输入引用和版本、校验状态 |

首版保持一个工作区SQLite、WAL与短事务；可新增规范表，不必先重建现有entity/plot。应用状态迁移走Alembic，StepPersistence存储适配与应用表分责，不能绕过工作区生命周期打开全局共享库。
AgentRun状态为 `queued / running / waiting_job / waiting_input / paused / completed / failed / cancelled / interrupted / budget_exhausted`；这些是运行管理状态，**不是限定模型规划的业务DAG**。
`paused`是后端已确认暂停，不能收到HTTP请求就直接写入。暂停先记录pending控制请求，停止发起新模型请求、工具调用和子Agent委派；在途模型调用退出，非Job工具结算或留下可对账记录后，保存快照，再同事务写paused和acknowledged。已经受理的Job独立继续，不因暂停伪装成已停。
`waiting_input / paused / budget_exhausted`等静止状态持久化后退出活跃执行集合并释放驻留runtime task、锁和连接；可恢复依赖数据库和快照，不能靠一个永不退出的async task维持。`waiting_job`也可由Job事件唤醒短生命周期处理器，无需一直占住模型循环。
Job继续保留现有终态语义；进程中断不得直接显示成功。`completed`要求最终输出引用确实存在；含部分失败时返回逐项状态，不把所有小区都宣称成功。

### 5.2 持久事件与前端订阅

本节为后端、Agent/Classic及UI适配器共用的事件目录；[14-agent-workbench.md](14-agent-workbench.md)直接引用，不另定义同义事件。统一信封为`schema_version, event_id, at, workspace_id, payload`，并按适用范围附`conversation_id, run_id, parent_run_id, job_id, execution_id, request_id`；事件调整需显式版本化。

| 事件 | 语义 |
|---|---|
| `agent.started / agent.state_changed / agent.finished / agent.continued` | 运行开始、等待/暂停等状态、结束，以及前驱到后继的明确关联 |
| `text.delta / text.completed` | 有序用户可见文本及完成标记，不承载私有思维链 |
| `plan.updated / proposal.created / proposal.updated` | 可修改计划、候选成果/待决定事项及其更新；proposal不自动形成执行审批门 |
| `tool.started / tool.finished / tool.failed` | 工具调用与结果/错误引用，含operation_key和有则附带的job_id |
| `input.received / human.changed` | 补充指令；人工提交的对象修改、旧/新修订号和来源，不把前端未保存草稿当成事实 |
| `control.requested / control.acknowledged` | pause/cancel/continue的pending请求与执行侧确认；含request_id、outcome及后继引用 |
| `budget.updated / budget.exhausted` | 用量更新、限制达到及可继续状态；与Job执行期限分开 |
| `subrun.created / subrun.state_changed / subrun.finished` | 持久委派树上的子运行，包括已结束但仍有关联Job的子运行 |
| `job.created / job.updated / job.log / job.finished` | 计算与日志进度，按Job自身生命周期发送 |
| `artifact.created / workspace.changed` | 校验发布的产物；工作区生命周期或上下文版本改变 |

重要状态、工具副作用和产物发布先在SQLite事务提交，再通知订阅者；模型文本delta可合并成有序小段落盘，降低写入频率。数据库是重连的事实来源，内存队列只做唤醒。
订阅接受event_id游标；`Last-Event-ID`补发、重复去重、分页历史必须实现。游标已过保留范围时返回重新取快照信号，不能悄悄跳过事件。
前端协议适配与业务事件分开：Vercel AI SDK / Vue流协议由边缘适配器生成，不把其消息格式写成Job、artifact或审计表的唯一模型。[S8]
运行状态、工具摘要、产物、用量和错误可观察；不将模型私有思维链作为产品内容采集或展示。供应商要求回传的协议状态与公开历史分开，由后端加密保存并校验模型、SDK 版本和公开快照的一致性；状态缺失或不可解密时明确失败，不伪造恢复内容。模型最终总结必须区分实际执行结果、推断与待处理事项。

### 5.3 API 最小契约

以下为规划端点，统一放在`/api/v1`下并生成TS类型，不表示当前已实现。

| 端点 | 行为 |
|---|---|
| `POST /agent/runs` | 接收目标、conversation及上下文引用，幂等创建run，返回202和run_id |
| `GET /agent/runs/{id}` | 状态、用量、等待项、所属Job、待确认控制请求、后继及结果引用；不返回凭据 |
| `GET /agent/runs/{id}/events?after=...` | 历史分页或持续订阅；可重连，不拥有run生命周期 |
| `POST /agent/runs/{id}:pause` | 带request_id持久化pending请求；返回请求状态，执行侧确认后才显示paused |
| `POST /agent/runs/{id}:cancel` | 带request_id幂等请求停止，返回当前取消进度，相关独占Job/exec未退出前不宣称已停止 |
| `POST /agent/runs/{id}:continue` | 带request_id对账后原子创建唯一后继run；重复请求返回同一ID，前驱退出活跃集合 |
| `POST /agent/runs/{id}/inputs` | 持久化补充/纠正；活动run在可处理边界消费，不能悄悄取消并重跑已有副作用 |

所有控制请求先持久化，再由执行侧或恢复处理器确认；相同request_id及载荷重试返回原结果，载荷不同返回409。确认事件与状态修改同事务，崩溃后的pending请求先对账再确认，不能靠HTTP成功推断执行已完成。
`outcome`区分`applied / noop / rejected / superseded`；不适用请求也落确认结果，不能永久pending。取消优先于尚未确认的暂停/继续；被取代的请求明确标记superseded，不发出虚假的paused或后继已启动事件。
`:continue`只接受已静止且可继续的前驱；同事务建立后继、写前驱`continuation_run_id`、确认请求并更新会话当前引用。不同请求并发继续同一前驱也不得产生两个后继；已有后继时返回该引用，不复活前驱。前驱保留停止原因和历史，后继继承上下文及既有Job的观察/控制关联，**不重新提交Job**。
输入纠正带客户端request_id，重复发送去重；并发收到“停止”和新输入时优先取消，不自动重启。静止run的补充输入持久化后通过同一续跑契约建立后继，所有SDK物理run使用新ID；对已有后继的前驱控制应返回后继引用，由客户端沿当前链操作。

## 6. 幂等、重启对账与工作区绑定

### 6.1 提交与发布

1. 每个有副作用的操作先生成稳定`operation_key`，绑定一次用户意图/工具调用、规范化参数与输入版本；键由应用管理，不能要求模型记住。
2. 同一事务记录操作意图并创建Job；重复键且参数相同返回已有Job/结果，参数不同返回冲突。用户明确再次运行使用新键，不能仅凭参数hash吞掉合法重复实验。
3. worker写暂存文件与结果manifest；校验通过后发布不可变artifact，再登记dataset/measurement引用。数据库事务与文件重命名不是一个原子事务，需要发布记录用于补偿和重启对账。
4. 更新地图“当前结果”只是切换引用；新版本不覆盖历史artifact或旧run的可复现输入。已有覆盖式plot_crop更新需在A1契约中明确迁移兼容方式。

持久化阶段顺序应可识别：`requested → accepted(job_id) → produced(manifest) → published(refs)`。这是单个副作用的提交协议，不是要求LLM遵循的任务规划图。
仅重复读取/相同幂等请求可自动重试；随机训练、外部写入、任意原生命令不可仅因网络超时自动重放。先查operation_key、Job与产物再决定后续动作。

### 6.2 StepPersistence 的真实作用

Harness `StepPersistence`可保存消息快照、步骤事件和工具副作用记录，供应用继续或分叉历史；它本身不会重启服务、重新启动GPU进程或恢复步骤中间的全部Python状态。[S4]
同样不能据此恢复文件系统、未登记的子进程或训练optimizer状态。其快照schema/SDK版本随运行保存；版本不兼容时保留只读记录，重新建立上下文，不强行反序列化。
应用首次恢复先对账已有Job和产物，然后选择完整快照继续；原调用已started却无终态的工具视为`unknown_after_crash`。生成后继AgentRun并关联原run，不能无条件重放写工具。
不为获得自动重启而另引入第二个编排引擎；当前采用应用管理的显式恢复和Job幂等。需要人工补充时呈现具体缺失输入，常规可判定状态由代码自行处理。

### 6.3 重启和工作区切换

启动后依次核实工作区身份、未完成Job、进程身份、发布记录和artifact完整性；不能仅凭SQLite里写着running就认为进程仍活着。现有worker父进程退出监视应保留并覆盖原生exec后代。
确认已失去执行进程的任务记录interrupted；已发布结果保持成功，只有暂存结果则校验/清理并记录失败。完整日志和可恢复checkpoint不随普通cache清理删除。
首版继续运行由用户打开历史并发出“继续”或应用明确恢复策略触发，均走§5.3的幂等后继创建；pending控制请求优先处理，未完成工具不自动重放。训练的checkpoint恢复单独走其训练契约。
每次run绑定持久`workspace_id`、根目录和一次打开生命周期的`workspace_epoch`；每次执行前及发布前再次检查。异步任务不得在await之后直接使用可能已换库的全局`Workspace.engine`。
工作区切换检查实际活跃的Agent执行、Job和exec；已落盘并释放task的waiting_input/paused/budget_exhausted记录不永久阻止切换。其Job/exec若仍活动，继续遵循“先取消或等待完成”的约束，不能因Agent已暂停就换库。实际切换后旧epoch回调不能写入新工作区；重开后续跑重新绑定新epoch并校验输入版本。
同一工作区内仍需绑定dataset内容版本、plot_set修订号和模型hash；Classic编辑几何后，使用旧小区版本的结果保留其来源，但不能默默成为当前版本的有效测量。

## 7. Skills、Recipe 与按需委派

### 7.1 Skills 负责方法知识

Skill是按需加载的领域说明及附属资源，例如RGB覆盖度方法、DSM株高校验、训练划分规则；采用`SKILL.md`目录结构，登记id、版本/内容hash、适用数据和依赖能力。[S5]
启动时只给名称/摘要；选中后加载正文，资源按需读取。随软件Skills只读，用户Skills和项目Skills分别存放，覆盖顺序显式记录；运行记录实际用到的版本。
Skill能指导模型选择工具、写原生代码和验证输出，但不能绕过服务校验、变更凭据或宣称自身具备OS隔离。脚本资源执行走 §4，同样保存命令和产物。
首批领域Skills围绕现有数据处理、覆盖度质量检查、结果解释，而不是复制通用“高级专家”提示词。没有真值时只能报告计算质量与适用条件，不能把自检当农业精度评估。

### 7.2 Recipe 负责复现成功做法

Recipe保存已完成运行中确认有效的能力版本、参数、输入角色、输出约定和质量检查，可包含已保存的脚本hash；它是用户可再次执行/修改的业务资产，不是强制所有任务服从的全局DAG。
Skill回答“什么情况下如何分析”，Recipe回答“这次已验证过程如何换数据再跑”。对话历史、临时推理计划和一段未经验证的代码均不能自动标为成熟Recipe。
保存前验证所引artifact/脚本/模型版本存在；复用时重新绑定观测、波段、小区和版本，检查前提。失败原因交回Agent重新规划，不静默修改Recipe后仍冒用原版本。
执行Recipe仍提交普通领域操作/Job，产出新的run与artifact；禁止覆盖原记录。A4实现首个ExG覆盖度Recipe，后续再扩展训练和时序分析。

### 7.3 SubAgent 负责独立上下文任务

按实际任务创建子Agent，例如输入质量复核、指标解释、训练结果比较；不固定部署“规划/编码/审查/报告”四个角色，也不让每一步都触发多人讨论。[S6]
委派输入包含目标、必要引用、约束、允许工具和预算；默认独立上下文，仅回传结构化结论、证据、告警和artifact引用。共享引用不代表自动复制GB数据或整段父历史。
主Agent整合结果并承担最终解释；共享工作区写入仍走服务锁、版本和幂等。SubAgent的上下文隔离不是文件/权限隔离，其代码也在同一Windows权限下运行。
设置总并发与嵌套深度上限；父取消传播到子运行，预算在同一账户下累计。取消范围从数据库查询持久委派/续跑关系和Job归属，包含**已经结束子Agent遗留的活动独占Job/exec**，不能只遍历内存中的活跃子Agent；共享及Classic任务只解除观察，不误杀。

## 8. 模型配置、预算与取消

最小配置为 `provider / model_id / base_url? / credential_ref / request_timeout / context_window / compaction_threshold`；用户提供自己的key与服务地址。不硬编码特定模型名，不默认把所有“OpenAI兼容”端点当成同时支持Responses、工具调用、图像与结构化输出。
A0用用户选择的配置执行最小联通/工具回合，登记实际支持能力；本地模型无key时允许空credential。未配置模型时Classic正常工作，Agent显示配置入口，不自动调用其他计费账号。
凭据存应用级受保护存储（Windows凭据能力或Electron受保护存储桥接），工作区只保存credential_ref；设置读取、前端、日志、诊断包与MCP不返回明文key。base_url和provider配置不随项目备份携带秘密。
用户目标、工具摘要、预览图等可能发送到配置的模型服务；“数据处理在本机”不等于“完全离线”。是否联网取决于provider和所启用外部工具，模型配置页清楚呈现服务来源。
每次运行绑定模型配置快照与预算：请求数、工具调用数、总token、运行时长、子Agent并发；金额仅在价格/usage可用时估算，无法获知时显示未知，不编造费用。[S9]
预算在模型请求、工具及子Agent调度前检查，达到限制进入`budget_exhausted`、保存可继续状态并释放Agent task；不无限自我重试，不切换更贵模型继续。已提交Job由独立supervisor按持久期限或受控持续策略管理；预算耗尽既不伪装成Job已取消，也不能留下无人管理进程。
“暂停”按持久控制请求停止Agent的新行动，已提交Job继续受管；“停止运行”停止新请求、取消模型请求与子Agent，并按持久归属关系请求取消整个委派/续跑范围内的独占Job/exec。UI保持pending直到执行侧确认；共享或Classic任务只解除观察，不擅自取消。
对已成功发布的结果保留引用；取消不能承诺回滚任意原生脚本对宿主的修改。超时、请求失败、用户取消和预算耗尽用不同错误码/状态表达。

### 8.1 项目知识、可复用脚本和上下文压缩（2026-11-16 增量）

系统指令提供项目/试验/观测/田块/数据集/小区的实际关系、已保存版本与草稿区别、工具入口、原生执行与 Job 边界。每次模型请求补充当前绑定、已受理 Job 和项目脚本目录；这些业务值作为数据处理。计数先用共享领域读取，不能通过遍历 Agent 日志推测小区数量。

现有工具缺少查询能力时，模型可调用 `read_script_tool_contract`、`register_script_tool` 自主创建 Python 查询工具。入口为 `run(parameters, context)`，context 提供本轮观测、项目目录和 `mode=ro` SQLite URI，契约列出实际业务表及关系。受管原生解释器使用真实示例参数执行，将返回值完整写入 JSON 结果文件。stdout / stderr 保留为日志，预览长度不影响结果验证。执行失败保留参数和日志证据，并向模型返回具体错误供修正。登记版本以 `.agent-tools/<name>/<sha256>/<name>.py` 保存源码，元数据写入本项目 `agent_script_tool` 实体。`list_script_tools` / `run_script_tool` 可跨会话发现并复用版本，执行前核对源码哈希。登记验证覆盖示例参数的实际执行，科学正确性仍依赖领域证据。业务写入走领域服务与 Proposal。

执行预算默认 **128 次模型请求 / 512 次工具调用 / 累计 4,000,000 token / 1,800 秒**，可配置；上下文容量独立设置，通用默认 256,000 token，70% 触发压缩。本机 MiniMax 配置依据供应商规格设置为 1,000,000 token；没有进行百万 token 满窗压力验收。摘要调用的 token/请求同样计入总预算，不把上下文大小当成累计额度。

`ManagedCompaction` 使用锁定版本的官方 `SummarizingCompaction` / `FallbackCompaction` / `SlidingWindowCompaction`。按 token 估计触发摘要，保留首个用户目标、近期用户要求、工具调用/结果配对及已加载能力；摘要模型失败或额度不足时用确定性裁剪保底。达到累计预算 75% 时尝试一次压缩并提示收尾；硬额度用尽时不再请求模型，保存确定性检查点，继续使用显式后继 Run 和新预算。压缩前的执行证据仍保留，确定性裁剪可能丢失较早细节，不能宣称无损记忆。

供应商明确返回上下文超限时，最多压缩重试一次；SDK 重试会重建请求，所以通过下一次 `prepare_model_request` 传入较短历史。401/限流/普通服务错误不能冒充上下文错误；不可缩短或再次超限时给出具体错误。`context.updated / context.compacting / context.compacted / context.checkpointed` 持久化，Vue 展示估计占用和压缩次数。压缩不重置请求、工具、token 计数，不重复已受理 Job。

依据：[官方 Harness 压缩接口](https://pydantic.dev/docs/ai/harness/compaction/)、[MiniMax 模型规格](https://platform.minimax.io/docs/guides/text-generation)。实际版本、测试和限制见 [交付记录](10-m1-m3-delivery.md#agent-context-tools)。

### 8.2 会话代码草稿与差异审阅（2026-11-20 增量）

按需加载 `code_workspace`，复用锁定版 Pydantic AI Harness 的 `FileSystem`。原生 Windows 适配器限定在当前会话的草稿目录，沿用项目绑定和工具启停。`code_read_file` 分页读取，`code_find_files` 和 `code_search_files` 查询文件名和内容，`code_write_file` 创建草稿，`code_edit_file` 支持单处或批量上下文替换。批量替换全部匹配才写入，缺失或多处匹配会触发 `ModelRetry`。读到的哈希可用于拒绝过期写入，人工编辑也校验保存时的版本。[Pydantic AI Harness FileSystem](https://pydantic.dev/docs/ai/harness/filesystem/)

保存后检查本次修改的 Python 或 JSON 文件，语法错误带行号和列号返回模型及界面。使用官方统一差异事件在会话展示文件改动，Agentic 代码面板可打开并编辑完整的草稿。官方事件最多携带 8,192 字符的差异，任一侧源码超过 32,768 字符时仅保留差异标题。该预览上限与源码保存和脚本校验独立。[Pydantic AI 文件事件](https://pydantic.dev/docs/ai/harness/filesystem/#events)

需要发布脚本时，将草稿相对路径及当前哈希交给 `register_script_tool`，通过原生解释器验证后才登记版本。已有脚本可用 `draft_script_tool` 复制为可编辑草稿。此流程采用 OpenCode 的读取与局部修改方式、诊断反馈，以及 Codex 的差异审阅方式。当前 Harness 版本提供上下文替换与统一差异事件。脚本执行继续走应用的原生运行监督器。[OpenCode 工具](https://opencode.ai/docs/tools/) · [OpenCode 诊断](https://opencode.ai/v1/docs/lsp/) · [Codex 补丁工具](https://github.com/openai/codex/blob/main/codex-rs/core/src/tools/handlers/apply_patch.rs) · [Codex 差异审阅](https://developers.openai.com/blog/mastering-codex-remote-for-engineering)

### 8.3 后端源码修订与重启（2026-11-20）

用户授权修改应用时，开发版的 Agent 可按需加载 `backend_maintenance`。用 `open_backend_source` 将后端 Python 模块或测试打开为会话草稿，用 `code_workspace` 局部编辑，再用 `stage_backend_repair` 提交最新哈希和相关 pytest 选择器。首次提交核对源版本并编译候选文件。合并前后版本、SHA-256 和修订状态保存在应用配置目录。对话卡显示差异，可切换并排或统一视图，长差异从存档按文件读取。工作树中已有的修订可用 `show_backend_diff` 查看。[OpenCode UI 依赖](https://github.com/anomalyco/opencode/blob/dev/packages/ui/package.json) · [Pierre Diffs](https://diffs.com/docs)

Electron 主进程等待发起本次修订的 Run 成功结束，并等项目和主页 Agent、Job 及写请求空闲。主进程通过仅桌面可调用的入口暂停新写请求，停止旧服务，由独立监督器应用候选并执行指定的 pytest。候选服务恢复原项目且健康检查通过后，桌面重新连接。验证失败或启动中断后，监督器按存档哈希恢复旧源码。遇到后来修改的文件时报告冲突并保留该编辑。已生效修订可通过 `queue_backend_rollback` 发起一次反向修订。

受管范围为开发版后端应用 Python 源码与测试。独立监督器及 Electron 启动器由开发者维护。源文件修订留在本地工作树。每次修订的测试证据为所选测试与服务启动状态，科研结果仍按业务 Job 单独验证。

## 9. 训练、评估与模型版本扩展

A6在同一运行时中加入训练/评估领域能力，不给训练再建一套Agent框架。Agent可以整理任务配置、提交训练、观察指标、比较候选和建议下一次实验；重计算始终为Job。
至少登记 `TrainingRun / DatasetSnapshot / SplitManifest / EvaluationRun / ModelVersion`：训练输入与标注版本、地块/品种/日期分组划分、预处理、代码/超参数/seed、依赖、设备、权重hash、指标与失败原因。
数据划分必须检查同一小区、相邻裁片和同一来源影像的泄漏；训练集/验证集/测试集用途明确，测试集不参与Agent反复调参。没有足够标注时返回缺口，不能生成虚假标签精度。
CPU/GPU槽、取消、磁盘占用和checkpoint由训练Job管理；可恢复需保存模型、optimizer、scheduler、混合精度状态、epoch及数据划分，并校验配置兼容。仅有权重文件不等于可续训。
当前worker为`daemon=True`，不能假设它已经支持训练框架的多进程DataLoader/派生进程；A6实现时验证并调整受管进程启动方式，同时保持Windows进程树取消与退出回收。
训练产物先成为不可变模型候选；评估报告、适用数据、失败样例、推理接口/ONNX校验齐备后再发布到用户模型库。`model_id`表示系列，`model_version_id`和hash指向实际权重，不覆盖随软件模型。
当前`ModelManifest.task=plot_segmentation`的限制需明确迁移；按任务扩展输入/输出契约，不把分类、回归、检测权重伪装成YOLO分割。既有自动标注模型ID保持可解析。
发布模型只切换可选/默认版本；历史Job绑定原版本。自动评估可以产生候选推荐，正式替换默认模型须是明确用户动作或已授权规则。

## 10. Agent / Classic 的产品接口

Agent工作台展示目标、运行状态、简短工具活动、等待项和真实产物；地图、表格、图层比较与任务中心承担专业结果呈现。长参数、日志和trace收进详情，不把实现教程铺在主界面。
Classic切换保留当前工作区、观测、图层、选中小区及运行状态；人类编辑提交后发业务事件，Agent下一次行动重新读取版本，不继续使用失效上下文。
成果审阅用于对比、修改和采用候选，不是执行审批门：任务范围已授权且无版本冲突的普通原生代码、计算、派生结果及候选应用可直接完成。替换默认模型、覆盖已有外部文件等仍沿用具体操作的授权/破坏性确认规则，不把所有proposal都变成等待用户点击的步骤。
后端保持领域事件和OpenAPI契约；Vue聊天层可以使用选定的Vercel AI SDK适配，但所有任务均能脱离聊天组件查询/取消/恢复，不让前端message对象成为唯一运行记录。[S8]

## 11. 统一交付顺序

本文与范围清单使用以下功能编号，避免把框架能力与业务算法混作一个任务。

| 功能编号 | 本文落点 |
|---|---|
| F-AGT-01 / 02 | Harness与模型配置 / 共享领域能力：§2、§3、§8 |
| F-AGT-03 / 04 / 05 | Skills / SubAgents / NativeExecutor：§7、§4 |
| F-AGT-06 / 07 / 08 | Run与Session持久化 / 双模式 / MCP双向：§5–6、§10、§3.2 |
| F-AGT-09 / 10 | Recipe / Agent评估：§7.2、下方验收要求 |
| F-TRN-01–04 | 数据快照、训练Job、评估、候选与发布：§9 |
| F-ANA-22 / 23 | ExG覆盖度 / 株高：A4闭环及后续算法，使用同一领域与Job契约 |

| 阶段 | 交付目标 |
|---|---|
| A0 | 正式包/Windows兼容记录；模型最小配置；一条现有工具链由同一Pydantic运行时实际调用 |
| A1 | 领域能力注册、Job/幂等契约、工作区版本绑定、持久事件及产物引用 |
| A2 | 完整Harness：按需工具、Skills、原生文件/exec、SubAgents、上下文及恢复 |
| A3 | Agent/Classic工作台、流适配、运行/工具/产物呈现与人工接管；与A2同批验收 |
| A4 | 真实RGB→ExG/植被掩膜→逐小区覆盖度→质量检查→展示/导出→Recipe闭环 |
| A5 | 更多算法、跨观测时序和带证据报告 |
| A6 | 数据集快照→训练→独立评估→模型候选→发布/推理验证 |
| A7 | 安装包、原生Windows/中文路径、重启/取消/恢复及真实科研流程发布验收 |

A0验证使用真实现有能力，不提前点亮未实现的表型算法；A4的ExG是新增可解释基线，公式、阈值、有效像元分母与nodata/阴影处理需进入算法版本和质量报告。
验收重点是“任务确实完成且可解释”：输入引用正确、单位正确、产物可打开、指标可追溯、取消生效、重启不重复副作用、工作区切换不串写。框架安装成功或模型给出流畅总结不构成交付。
至少覆盖一次模型请求失败、工具成功但响应丢失、发布前后崩溃、中文路径exec、大日志截断、人工修改小区后的版本冲突；另验证暂停pending到确认、重复/并发continue只建一个后继、静止run切工作区、预算耗尽后Job仍受限及父取消已结束子Agent的活动独占Job。测试真实风险，不为薄适配器机械复制实现测试。

## 12. 官方来源与核验范围

下列链接在2026-11-16用于核验框架边界；官方文档持续更新，开工以锁定的已发布包及相应tag为准。本文没有在原生Windows安装Harness或运行模型，只规定后续实现与验收要求。

- [S1 · Pydantic AI Harness](https://pydantic.dev/docs/ai/harness/)：可选capabilities的组合方式；不强制使用完整Coder。
- [S2 · Workspaces](https://pydantic.dev/docs/ai/core-concepts/workspace/)：workspace与隔离的区别；本地执行平台限制。
- [S3 · Windows workspace主线提交](https://github.com/pydantic/pydantic-ai/commit/8095ee8355431bdf561d0832528d70d11c18be1a)、[core v2.68.0](https://github.com/pydantic/pydantic-ai/releases/tag/v2.68.0)：main能力与正式发布需分别核查。
- [S4 · Step Persistence](https://pydantic.dev/docs/ai/harness/step-persistence/)：步骤快照、工具副作用与应用主动恢复边界；不等同自动durable execution。
- [S5 · Skills](https://pydantic.dev/docs/ai/harness/skills/)：按需领域知识和资源加载。
- [S6 · Subagents](https://pydantic.dev/docs/ai/harness/subagents/)：委派、上下文和子运行组织。
- [S7 · MCP](https://pydantic.dev/docs/ai/mcp/overview/)：模型工具与MCP集成；具体传输和鉴权在A0核查。
- [S8 · Vercel AI UI集成](https://pydantic.dev/docs/ai/integrations/ui/vercel-ai/)：前端流协议适配，不能替代应用运行记录。
- [S9 · Agents](https://pydantic.dev/docs/ai/core-concepts/agent/)：模型请求、运行与usage限制；预算行为以实际provider能力为准。
