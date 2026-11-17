# 22 · 真实表型鉴选工作流审查

日期：2026-11-18（Asia/Taipei）。审查基线：[`cd3e391dae6ddd1f8b4fa85368beec0baff40790`](https://github.com/Little-King2022/yzpt-next/commit/cd3e391dae6ddd1f8b4fa85368beec0baff40790)。

本轮任务是阅读现有代码与文档，提出整体 UI、操作逻辑和业务逻辑的下一步开发建议，并写入仓库。以下“现状”来自固定提交的源码、测试代码和交付文档；“建议”是待实现的目标，不代表功能已经开发或通过验收。本轮没有启动 Windows/Electron、调用真实模型、运行科研计算或重新验证历史交付记录。引用行号用于定位该基线，实施时优先按文件与符号查找。

阅读顺序：本文了解判断依据 → [23 · 产品与领域契约](23-workflow-product-spec.md)确定行为 → [24 · 开发任务与验收](24-workflow-implementation-plan.md)执行。已定技术路线和授权规则继续遵守 [AGENTS.md](../AGENTS.md) 与 [00](00-decisions.md)。

## 1. 结论与下一步目标

现阶段已经具备一套相当完整的计算基础：影像导入、数字小区编辑、跨观测沿用、测量、Recipe、QC、统计、筛选、报告，以及共享这些服务的 Agentic/Classic。下一步最有价值的工作，是让“一个试验整季的材料与小区”成为这些能力共同的工作对象，让用户能明确知道本次计算使用什么输入、覆盖哪些观测与小区、哪些结果可比较、最后保留了哪些材料及其依据。

建议将下一个可交付版本定义为：**同一试验内，多期影像与一份田间设计表可以稳定关联；用户能完成批量表型解析、质量复核、重复与对照比较，保存可追溯的材料鉴选清单；Classic 和 Agentic 能往返完成同一任务。**

首先修复可能看错对象、显示旧数据或丢失编辑的交互问题，并修正科学指标的身份与版本语义；随后贯通上述业务闭环。A6 训练与更多算法仍保留在路线图中，接在工作流基础之后。工程排期不是给 LLM 的固定执行图，Agent 仍自主选择工具和调整计划。

## 2. 应继续复用的现有能力

| 领域 | 固定提交中的真实实现 | 依据 |
|---|---|---|
| 桌面与双模式 | Electron/Vue；Agentic 三栏；Classic Ribbon/Dockview；共享工作台与地图 | `apps/desktop/src/App.vue`；`workbench/ClassicWorkbench.vue`；`stores/mode.ts` |
| 导入与观测 | 创建观测可选多幅影像、沿用小区；数据检查、COG 与显示处理已有服务 | `dialogs/ObservationDialog.vue`；`backend/app/services/observations.py`、`importing.py`、`presentation.py`；[20](20-import-skills.md) |
| 小区编辑 | 网格/平行四边形、自动标注候选、手工编辑、草稿、撤销、保存版本和冲突处理 | `backend/app/plots.py`；`stores/workbench.ts`；`backend/app/agent/proposals.py` |
| 表型测量 | 覆盖度/ExG、光谱指数、波段公式、分区统计、检测及分类模型；测量与 algorithm_run 持久化 | `backend/app/phenotyping/`、`legacy_models/`；[17](17-m5-m6-phenotyping.md)、[18](18-m5-m6-migration.md) |
| 科学来源 | 输入 SHA、算法/参数/模型来源、几何版本、有效样本与 QC；正式产物通过事务发布 | `phenotyping/__init__.py`；`services/phenotyping.py`；`backend/app/jobs.py::Jobs._publish`、`agent/publication.py` |
| 分析与报告 | 相关、回归、趋势、分布、区间筛选、地理探测；保存 analysis 快照和 DOCX/evidence | `backend/app/analysis/`；`services/analysis.py`；`phenotyping/AnalysisPanel.vue` |
| 配方与多期 | Recipe 保存/重放；Classic 支持多观测提交；Agent 分析支持同试验多个观测 | `phenotyping/CalculatePanel.vue`；`services/phenotyping.py`；`capabilities/phenotyping.py` |
| 质量处理 | 无效像元/缺测与真实零区分；过期几何检查、方法差异提示、部分 QC 值在分析中按缺失排除 | `phenotyping/kernel.py`；`analysis/statistics.py`；`services/analysis.py` |
| 实测相关入口 | 普通 CSV/TSV/XLSX 可导入和查看；栅格回归已有表格/CSV/矢量响应样本及分组验证 | `backend/app/gis.py`；`raster_regression/`；`phenotyping/RasterRegressionPanel.vue` |
| Harness | Pydantic AI、原生执行、Skills、MCP、子任务、固定运行绑定、持久事件、Job 幂等/取消/恢复 | `backend/app/agent/`；[13](13-agent-harness.md)、[16](16-agentic-workspace.md) |

这里的“已有”只说明代码与交付证据存在。模型在某张真实影像上成功运行、迁移前后数值一致，与农业准确率通过独立真值验证，是不同结论。17/18 中的负验证 R²、分类分歧、零检测和点云结构候选限制必须继续保留。

## 3. 优先修复的具体断点

### 3.1 上下文、导航与编辑

| ID / 优先级 | 源码事实 | 实际影响 | 开发方向 |
|---|---|---|---|
| F01 / P0 | `agentic/workspace.ts::openEntity`（91–117）对 dataset/plot/field 直接打开地图；measurement/report/job 也未定位具体记录；analysis 只设置 ID | 点击旧回答里另一期小区，可能仍看到当前观测；跨试验成果可能被当前范围过滤 | 统一对象解析器，解析所属试验、观测、记录和展示目标；不存在时明确报错，禁止回退成另一个“最新结果” |
| F02 / P0 | `documents/DataGrid.vue::loadTable`（305–328）在无表格目标时直接返回，未清空旧行，异步请求无上下文代次保护 | 切到另一观测/影像后仍可能显示旧表；迟到响应可能覆盖新目标 | 绑定数据集的文档上下文，清理旧状态，丢弃旧 workspace/dataset/generation 的响应 |
| F03 / P0 | `OverviewDocument.vue`、`ObservationInspector.vue` 的表单有局部 dirty，watch 对象刷新会重填；`workbench.ts::allowLeave`（394–424）主要处理小区草稿 | 切换对象或 Agent 更新层级后，尚未保存的试验/观测元数据存在丢失路径 | 扩展现有离开保护为对象编辑会话；同对象后台刷新不得覆盖 dirty 草稿；不要重做小区撤销系统 |
| F04 / P0 | `PhenotypeDocument.vue` 标题展示当前观测；`phenotyping/data.ts` 按 experiment_id 拉全试验最新测量；`ResultsPanel` 默认全部观测；`AnalysisPanel` 的多选范围不随同试验的地图切换改变 | 页面看似只在分析某航次，真实结果或提交范围可能不同 | 分开浏览上下文、计算/比较范围、已保存结果快照；标题与范围条从对应对象生成 |
| F05 / P1 | `CalculatePanel.vue` 的可提交判断未呈现全部保存/几何/输入前提；多个观测共用一份 bandMap；后台已有校验 | 用户在提交后才逐项发现缺小区、输入不适配；可能用已保存的旧边界计算 | 共享逐观测 preflight；明确保存版本、每输入波段角色、可执行/阻塞项；提交时再次权威校验 |
| F06 / P1 | `ObservationInspector.vue` 内有田块选择；小区表显示整个观测；新建归属与查看范围不够显式 | 多田块作业时难判断哪些小区正在显示、将写入哪个田块 | 常驻范围中的“全部田块/某田块”与“新建归属田块”分开表达 |
| F07 / P1 | `MapView.vue` 的卷帘候选来自当前观测 datasets；现有 map 为单例共享文档 | 已有卷帘不能直接完成两个日期同一小区的影像核查 | 增量 ComparisonSession，先支持跨观测输入的卷帘/小区证据；复用现有主地图 |

F02/F03 属于静态代码确认的风险路径，实施 W0 时须先补定向复现，不能把本文写成已经观察到的用户事故。

### 3.2 科学变量、版本与鉴选

| ID / 优先级 | 源码事实 | 实际影响 | 开发方向 |
|---|---|---|---|
| F08 / P0 | `phenotyping/__init__.py`（77–79）所有自定义公式均 `trait='band_math'`；`services/phenotyping.py`（154–159）与 `services/analysis.py`（45–54）按 observation×trait 选最新 Job | 同期不同自定义指标会竞争同一个“最新指标”；源数据并未删除，但不能稳定同时进入默认分析 | 增加科学变量 ID，区分变量、算法和方法版本；`zonal_stats` 同样必须区分统计的物理量 |
| F09 / P1 | `Plots.save`（322–326）每次保存都增加整观测 plot_revision；测量列表/默认分析据此判过期 | 仅修改品种名称也可能要求像元重算；一个小区变动会扩大到整观测 | 保留原乐观锁，另分几何、属性/材料映射与测量依赖；按实际依赖标记待复核或需重算 |
| F10 / P1 | Plot 存于观测下；`Plots.apply` 复制田块/小区并保留短码；跨期趋势按 `(experiment_id, plot_code)` 对齐；品种/处理为属性 | 同码有对齐基础，但没有独立的试验小区身份、布局核验和材料/重复/区组标准契约 | 增量主布局与稳定 trial_plot_uid；保留原短码和观测 Plot；导入田间设计表并记录匹配冲突 |
| F11 / P1 | `analysis/statistics.py` 有机器 QC 排除与可比性警告；ResultsPanel 有 QC 筛选，未见版本化人工复核处置 | 异常已被发现，但缺少“检查影像→排除/确认→分析使用清单”的闭环 | 质量复核记录独立于原值和机器 QC，绑定具体测量版本；补显式兼容性结果 |
| F12 / P1 | 最新结果按完整测量 Job 选择，不逐小区拼旧值；测试 `test_phenotyping.py` 明确保持该行为 | 局部重算后最新 Job 可能只覆盖少数小区；用户易把它当全试验结果 | 显示完整批次的请求/成功/缺失范围；若组合多个 Job，显式生成带来源的 ResultSet，不静默拼接 |
| F13 / P1 | 表格导入与栅格回归样本已存在；未见统一的“短码/日期/变量/单位→人工实测值”契约 | 田间调查表难稳定进入方法评价与材料比较 | 复用导入基础，加 field-book 映射、匹配预检、原值/单位转换、样本与重复语义 |
| F14 / P1 | `statistics.py::screen` 返回观测×小区记录，analysis 已持久保存；`AnalysisPanel.vue` 仅展示 selected 前 200 条，CSV 为全量 | 已有筛选，但没有材料级保留/淘汰/待复查决定；大列表未明确截断 | 建立 SelectionSet/Decision，支持材料与小区两种单位；分页/虚拟化显示全部候选 |
| F15 / P1 | 当前 DSM 可分区统计，17 明确未提供有地面参考的株高流程 | 高程统计与冠层高度/株高容易在使用中被混称 | 将真实株高/冠层高度作为独立 A5 能力；缺 DTM/地面参考时保持阻塞，只提供有依据的其他指标 |

`statistics.py` 已拒绝把不同公式当成同一指标合并，也会检查单位和几何。F08 的问题是变量身份与默认检索粒度，不能用“再加一个警告”代替身份修正。F09 的优化也不能通过去掉版本校验完成。

### 3.3 Agentic 的业务交付

`backend/app/agent/tasks.py::run_tasks` 在 `tool.finished` 时将工具 task 标为 succeeded；`_apply_output` 会提取 job_id，但不合并后续 Job 状态。`TaskDetail.vue` 与 `ContextPanel.vue` 显示该工具状态。工具“提交成功”、Job“计算成功”、成果“可用于本次比较”因此需要分开展示。Classic TaskCenter 已有 Job 状态，应该复用；其 `viewResult` 仍需覆盖测量/分析/报告等正式结果目标。

Agent 已支持多期 `submit_phenotype_analysis` 与同试验 `replay_phenotype_recipe`。首次测量在 Run 绑定单观测时有范围限制，小区编辑也保留单观测保护。下一步应加入显式 AnalysisScope 和批次服务，并把各期的输入与版本冻结；不应让运行随当前地图选择漂移，也不必把一个多期任务拆成若干新会话。

用户 `@` 对象目录尚未覆盖测量、配方、分析和报告，而 A2UI EntityLink 已支持其中多个成果类型。应统一对象解析与精确深链，不重新实现 A2UI。质量复核可复用已有 `quality-review` Skill 和通用子 Agent；科学准入规则必须在共享领域服务中执行，不只存在于提示词。

## 4. 用真实工作场景组织产品

### 场景 A：第一次建立一个试验

用户通常先有田间设计/种植清单和一批已有正射影像。应允许先导入设计表再配图，也允许先识别小区后补材料，避免强迫填写所有育种管理字段。必须逐步明确试验/季节、田块、小区身份、材料、重复/区组、处理与对照；未知值保留未知。

从选定质量较好的参考观测建立布局，核对编号方向、蛇形顺序、缺区和边缘保护区，再把设计表与数字小区匹配。空间邻近和行号只能产生候选映射，不应自动作为材料身份的确证。

### 场景 B：同一试验新增一次航拍

一次操作登记日期/时间、RGB/DSM/多光谱等输入角色。沿用明确的参考布局，检查覆盖范围、配准偏差与局部边界；保持同一 trial_plot_uid。后期冠层闭合时可优先复用经核验的布局，不必每期重新分割并生成新编号。

“文件导入成功”“图层可见”“小区与影像吻合”“可以进行某项指标计算”分别有明确状态。D-21 的校正/配准算法仍为 stub，不能由此暗示软件已有自动精配准；可以核查并使用外部已配准成果，人工修正继续走现有编辑能力。

### 场景 C：批量解析与质量复核

用户按要测的性状选择方法，再选择观测与输入。提交前显示逐期输入矩阵、保存的小区版本、参数与预期覆盖数量；可以只执行符合条件的项目，其余记录原因。批次使用现有 Job/Recipe，不重新构建调度平台。

完成后从结果矩阵进入问题队列，逐小区查看原影像、边界、掩膜与数值。无影像覆盖和有效像元不足是缺失；有有效观测且无植被可能是合法零。人工排除不删除原值，重新计算不覆盖旧结果。

### 场景 D：材料比较与鉴选

明确比较的日期/生育期、材料、处理、重复、变量、方法、质量策略和结果批次。同一材料的多个小区与同一小区的多个日期要分开：前者可能是田间重复，后者是重复测量。先给原始重复值、有效重复数、离散程度、缺失数量和对照差；未经实验设计处理的均值只作为描述统计。

用户设置“大/小/区间”等目标、硬条件与缺失规则，生成候选材料清单并复查证据，保存保留/淘汰/待复查及理由。对照差、排序与加权分数不能自动变成显著性、遗传增益或育种价值判断。

### 场景 E：修改后继续、复现和交付

改一个小区边界，应列出受影响的测量；改材料映射，应提示相关汇总/鉴选需要重算。旧分析与报告保留当时的输入和决定。用户能直接从结果或报告回到精确小区/观测，切回 Agentic 后仍在同一任务和成果上继续。

## 5. 本轮建议的范围

优先覆盖同一试验、一个生长季、多期观测的影像表型与材料鉴选。先让现有覆盖度/ExG 和已验证的适用算法走完整条业务链；株高在具备可信地面参考后另做方法验证。已有模型、点云与栅格反演保留高级入口。

跨地点多环境试验、跨世代谱系/种子批次、BLUP/复杂混合模型、全量 BrAPI 服务、SfM 正射重建和云端协作均不是这一闭环的前置条件。后续可凭明确研究需求扩展；不能把“材料 ID”顺势扩成完整育种管理系统。既有 Windows 单机、Vue、Pydantic AI Harness、原生执行、AG-UI/A2UI、Reka 与设计 token 保持现行方向。

## 6. 参考依据

产品判断首先来自本仓库代码与用户的无人机表型任务。以下资料仅用于核对对象语义，未要求全量实现外部标准：

- [MIAPPE 官方说明](https://www.miappe.org/)：表型试验需要能描述研究、材料、观测单元及变量的元数据。用于核对本项目的最小研究上下文。
- [BrAPI 官方规格](https://brapi.org/specification)：分别组织试验/研究、表型观测与种质材料。用于避免把材料、小区和一次观测混成一个对象。
- [Crop Ontology 官方说明](https://cropontology.org/about)：表型变量由 trait、method 与 scale 共同描述。用于设计科学变量身份与方法/尺度契约。

访问日期均为 2026-11-18。后续外部字段映射应显式记录，当前软件的 observation 是采集批次，不能直接等同 BrAPI 的一条 Observation（单个变量的观测值）。
