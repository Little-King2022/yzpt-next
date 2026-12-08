# 开发指南

先读 [AGENTS.md](../AGENTS.md)、[现行决策](decisions.md)与[待办与验收](backlog.md)，再按改动领域查阅文档。实现前核对代码与未提交修改；不按历史阶段重复开发，不改旧 `../CODE/` 工程。

## 环境与启动

开发环境：Node.js 24、pnpm 10.28、uv、Git LFS；Python 3.11 由 uv 管理。Windows 使用 x64，macOS 14+ Apple Silicon 使用原生架构。依赖以项目清单与锁文件为准。

在仓库根目录执行：

```sh
uv sync --directory backend --frozen
git lfs pull
pnpm install --frozen-lockfile
npm run dev
```

`npm run dev`／`pnpm dev` 会检查 Electron 运行文件，首次可能联网安装。Electron 自动拉起后端并在退出时回收进程。项目数据放独立工作区，不与源码混用。

模型在“设置 → 模型”配置；新凭据保存在应用本地目录，界面只回显配置状态。不得把 Key 写进项目、测试命令或日志。无模型配置可用 Classic，真实模型验证须单独标明所用供应商和实际结果。

## 可选本地资源

听写模型：

```sh
uv run --project backend python resources/tools/setup_asr.py
```

用户可从「设置 → 语音输入」下载或移除模型。命令行与桌面端共用安装逻辑，按 SHA-256 校验归档后将模型安装到应用配置目录的 `models/asr/sense-voice-small`，不入 Git。Windows 打包只在模型已安装且校验通过时包含它。

Windows CUDA 与诊断：

```sh
uv run --project backend python resources/tools/setup_cuda.py
uv run --directory backend python -m app.diagnostics
```

CUDA 安装到独立用户运行时目录，可通过 `YZPT_CUDA_RUNTIME` 指定位置，配置后重启。macOS 使用 ONNX Runtime CPU。记录实际 provider、节点执行或回退原因，不据历史开发机结果承诺当前硬件可用。

模型工坊的训练运行时（D-71，PyTorch/Ultralytics，约数 GB）：

```sh
uv run --project backend python resources/tools/setup_cv_runtime.py
```

依赖锁定在 `resources/runtimes/cv-train`，安装到 `%LOCALAPPDATA%/YZPT/runtime/cv-train`，可用 `YZPT_CV_RUNTIME` 指定位置；应用内也可以通过审批后的安装 Job 完成。修改依赖后在该目录执行 `uv lock`，并保持 `required-environments` 覆盖 Windows x64 与 macOS arm64。

真实演示资源：

```sh
uv run --project backend python resources/tools/prepare_demo.py --source "真实科学验收项目目录" --output resources/demo/yancheng-v1
```

准备工具从真实项目产生种子与 manifest，不生成业务假数据。种子不入 Git；没有种子时演示入口未就绪。进入／重置在应用配置目录创建独立文件副本，不用硬链接；退出返回原项目，旧演示副本保留。演示不进入最近项目列表，也不是原生脚本的 OS 沙箱。既有真实会话可回放，新回答仍需模型配置。

## 改动与检查

| 改动 | 检查入口 |
|---|---|
| Vue／TS | `pnpm typecheck`，相关 Vitest／ESLint；需要全量时 `pnpm test` |
| Python 业务 | 相关 `backend/tests` 与 Ruff；需要全量时 `pnpm backend:test` |
| API 契约 | `pnpm api:generate`，检查 OpenAPI 与生成 TS 的差异 |
| OpenUI 组件／spec | `pnpm openui:generate`；`node resources/tools/generate_openui.mjs --check` 及相关协议用例 |
| 桌面交互／恢复 | 对应 Electron Playwright 用例，以实际可见控件验证关键链路 |
| 依赖／安装 | 随包环境检查及[发布清单](release.md)，不以开发机成功代替安装验收 |
| 纯文档 | 相对链接、锚点、源码入口、决策一致性、状态和 `git diff --check` |

常用命令：

```sh
pnpm typecheck
pnpm test
pnpm backend:test
pnpm test:e2e
pnpm lint
pnpm api:generate
```

按影响选择测试，不为低影响修改机械复制实现测试，也不无故反复跑全套。**不要用构建检查 Vue**；E2E 使用 Vite 开发服务器，只转换 Electron 主进程／preload。默认窗口、浅色模式检查功能、数据、交互和错误恢复，不新增深色或尺寸矩阵。

多工作树运行 E2E 时设置独立 `YZPT_E2E_PORT`，避免复用另一个工作树的 Vite。真实演示用 `YZPT_DEMO_SEED` 指向已准备种子；真实模型场景用测试支持的配置目录参数或 `YZPT_E2E_REAL_AGENT_CONFIG`，不传明文凭据。

## 定向验证入口

下列是可重复检查的入口，不表示本次整理文档重新运行通过。执行前查看脚本参数，真实数据只用隔离副本。

| 场景 | 入口 |
|---|---|
| 工作区 UI 与草稿 | [地图底图菜单](../apps/desktop/tests/e2e/basemap.spec.ts)、[表型导航与布局](../apps/desktop/tests/e2e/phenotype-layout.spec.ts)、[设置／工具窗口／任务筛选](../apps/desktop/tests/e2e/ux-workflows.spec.ts)、[工坊导航与附件](../apps/desktop/tests/e2e/workshop-navigation.spec.ts)。表型布局需要 `YZPT_DEMO_SEED`；真实数据用隔离副本，在线底图需要网络。 |
| 变量／测量／分析 | [test_phenotyping.py](../backend/tests/test_phenotyping.py)、[test_analysis.py](../backend/tests/test_analysis.py) |
| 工作流／精确导航 | [test_trial_workflow.py](../backend/tests/test_trial_workflow.py)、[test_entity_navigation.py](../backend/tests/test_entity_navigation.py) |
| 株高 | [test_plant_height.py](../backend/tests/test_plant_height.py)、[plant-height.spec.ts](../apps/desktop/tests/e2e/plant-height.spec.ts) |
| 四项影像校正 | [作业、COG 与真实供应商可选测试](../backend/tests/test_correction_jobs.py)、[辐射与大气数值](../backend/tests/test_radiometry_corrections.py)、[控制点与格网](../backend/tests/test_spatial_corrections.py)、[自动配准精度](../backend/tests/test_registration_matching_precision.py)、[跨页影像版本绑定](../backend/tests/test_agent_paged_inputs.py)、[Classic](../apps/desktop/tests/e2e/corrections.spec.ts)、[Agentic](../apps/desktop/tests/e2e/correction-agent.spec.ts)。可选真实模型测试通过 `YZPT_CORRECTION_LIVE_CONFIG` 指向已有配置，以独立临时工作区运行。 |
| 双模式／草稿／批次 | [trial-workflow.spec.ts](../apps/desktop/tests/e2e/trial-workflow.spec.ts)、[workflow-context.spec.ts](../apps/desktop/tests/e2e/workflow-context.spec.ts)、[classic-navigation.spec.ts](../apps/desktop/tests/e2e/classic-navigation.spec.ts) |
| 真实表型与科学扩展 | [accept_phenotyping.py](../resources/tools/accept_phenotyping.py)、[accept_science_extensions.py](../resources/tools/accept_science_extensions.py) |
| 原生计算／Proposal | [accept_agent_compute.py](../resources/tools/accept_agent_compute.py)、[accept_agent_proposal.py](../resources/tools/accept_agent_proposal.py) |
| 模型／上下文／工具库 | [accept_agent_model.py](../resources/tools/accept_agent_model.py)、[accept_agent_context.py](../resources/tools/accept_agent_context.py)、[accept_agent_library.py](../resources/tools/accept_agent_library.py) |
| 导航／办公 | [accept_agent_navigation.py](../resources/tools/accept_agent_navigation.py)、[accept_agent_office.py](../resources/tools/accept_agent_office.py)、[office-artifacts.spec.ts](../apps/desktop/tests/e2e/office-artifacts.spec.ts) |

证据分层：确定性数值与服务测试、受控 FunctionModel、真实供应商模型、真实影像与人工真值、安装环境。它们不能互相代替。验证 Job、实际文件、数值和来源，不只检查回答“看起来成功”。

恢复改动要覆盖幂等、发布前后中断、事件重放、唯一后继、工作区切换和草稿冲突。原生／GDAL 改动要验证中文与空格路径、UTF-8、日志、取消和进程回收。真实输入、截图与报告放忽略的 `artifacts/`，不能污染原项目。

## 性能对照

先保存改动前源码，再用 SQLite backup API 从只读连接制作真实数据库快照。前后实现各用独立副本；不直接在用户项目上迁移、恢复任务或写入基准记录。不复制模型凭据，不启动外部渠道或主动任务。源码基线、私有数据、原始样本与报告放 `artifacts/performance/`。

| 测量边界 | 入口 |
|---|---|
| 真实全局事件流：查询、投影、序列化与历史分页等待，不含网络 | `resources/tools/benchmark_event_stream.py`，`--source-root`、`--workspace`、`--output`，优化副本加 `--migrate` |
| 任务视图、完整 AG-UI 回放、游标重连 | `resources/tools/benchmark_agent_performance.py`，`--code-root`、`--workspace`、`--output`、`--label` |
| 真实公开检查点依次保存、保留管理与 SQLite 镜像 | `resources/tools/benchmark_agent_checkpoints.py`，`--source-run-directory` 只读，`--destination` 必须为新隔离目录 |
| 真实事件的 Vue 响应式解析与归并，不含组件绘制 | `node resources/tools/benchmark_frontend.mjs --baseline <旧源码> --snapshots <快照目录> --output <报告>` |
| 数据库查询、测量发布与迁移成本 | `resources/tools/benchmark_storage.py`，参数见 `--help` |
| 真实影像完整 Job、测量和 COG 像元一致性 | `resources/tools/benchmark_phenotyping_job.py`，仅在隔离目录复制输入并输出成果 |
| 原全量重放实现的 Electron 首屏与完整历史绘制 | `node resources/tools/benchmark_frontend_ui.mjs`，需要对应源码基线；按需加载的当前实现使用下一项脚本 |
| 按需历史首屏、静置请求量与主动上滚加载 | `node resources/tools/benchmark_conversation_loading.mjs`；完整历史内容一致性与窗口 DOM 数量分别记录，不能把未请求的旧历史计为已加载 |
| 显示快照服务端成本与真实前端投影等价 | `resources/tools/benchmark_display_snapshots.py --workspace <隔离副本> --output <新目录>`，随后 `node resources/tools/verify_display_snapshots.mjs <报告目录>` |
| 单轮请求、任务批量初读及无变化的版本检查 | `resources/tools/benchmark_task_updates.py --workspace <隔离副本> --conversation <会话ID> --output <报告>`；比较相同任务内容与 SQL 次数 |

Python 脚本用 `uv run --project backend python` 执行。先检查脚本参数，再明确每项工作负载和计时边界；前后使用相同输入、相同结果数量，比较结果哈希或完整内容。保留逐轮样本、首轮与后续差异、SQL 次数、硬件与源码版本。最终计时避免与其他重负载测试同时运行。首次迁移和索引空间成本另计，不混入稳定态查询耗时。局部指标达到 100 倍不等于桌面加载、模型响应、完整计算任务或整个系统达到 100 倍；这些必须分别实测。

## 文档维护

每项事实只在一个主要位置维护：

- `product.md`：当前能力与范围；`backlog.md`：尚未实现／尚未验收及完成条件。
- `decisions.md`：已确定的长期选择，保留稳定 D 编号，过期方案只留替代关系。
- 专题文档：持续有效的领域／运行契约与源码入口，不追加逐日交付流水。
- `development.md`／`release.md`：实际命令、复现方法与环境要求。

完成功能时删除对应任务卡，把仍有维护价值的规则写回所属专题；测试命令和限制写入变更说明，真实产物留在忽略目录。历史开发过程可查 Git，不再复制为新“实施记录”。新增文档前先确认现有主题无法容纳；删除／改名须同步入口、AGENTS 和所有引用。

提交前检查无凭据、真实 GB 资料、旧 venv/DLL 与构建产物；ONNX 使用 Git LFS。可用 `git config core.hooksPath resources/tools` 启用现有检查。提交／推送必须符合用户当次授权，文档整理不授予未来自动提交权限。
