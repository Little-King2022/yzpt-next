# 06 · 数据模型

> 2026-11-18 下一轮增量契约见 [23 §4–8](23-workflow-product-spec.md)。变量身份、几何/属性依赖、试验小区/材料映射、实测与鉴选均为待实现建议；沿用现有entity/Plot、D-20短码与D-27观测内存储，不能把概念稿当已建表或通过重建工作区实现升级。实施与兼容验收见 [24](24-workflow-implementation-plan.md)。

2026-11-17 增量：`entity` 已承载 `trait_measurement`、`algorithm_run`、`phenotype_recipe`、`analysis`、`report`，不新增物理 schema 迁移。测量与Job事务发布；分析固定完整测量快照、来源ID和SHA；Recipe重绑输入。实际契约与限制见 [17](17-m5-m6-phenotyping.md)，训练快照仍属后续范围。

2026-11-16：物理 schema 已增量升级到 `0002`，加入 Agent 运行、快照、控制、效果和事件表；Session / Artifact 使用现有 `entity`。迁移与恢复实测见 [交付记录](10-m1-m3-delivery.md#agent-first-delivery)。§7保留当时的增量契约；测量与Recipe后来已有17/18的实现，训练仍为后续范围。沿用现有工作区与 `entity/plot`，不为 Agent 接入重建全部概念表。运行状态与控制语义引用 [13-agent-harness.md](13-agent-harness.md) §5。

> M1–M3 历史落地说明（2026-11-10）：当时物理 schema 版本为 `0001`。项目/实验/观测/传感器/田块/数据集/模板/字段定义/作业/草稿/视图状态/审计以 SQLAlchemy `entity(kind, parent_id, code, name, data JSON, timestamps, deleted_at)` 存储，保留概念模型的分层与结构化字段；小区使用独立 `plot` 表及观测/田块外键、观测内短码唯一约束。实体编码另有作用域唯一索引，业务引用在服务入口校验。下文概念稿用于后续规范化扩展，不代表已建出所有 M5/M6 表。

## 1. 设计依据与旧库对照

依据三份材料：V2.0 设计稿（项目 → 实验 → 观测 → 田块 → 小区）、`DOC\数据库设计\数据库设计.pdf`（旧 ER）、实际 `AppData.db`（SQLite，24 张表）。

旧库的主要问题（新模型要修正）：

| 旧库现状 | 问题 | 新处理 |
|---|---|---|
| `data_projectlist` 实为**实验**（有品种、田块数、种植密度、土壤/气候/施肥/灌溉 ID、`F_WorkSpace`），没有真正的"项目"层 | 与设计稿"项目→实验→观测"三层不符 | 新增 `project` 表；旧 projectlist → `experiment` |
| 旧库中多处主键为 UUID 文本，`f_projectcode`/`f_observationcode` 同时存**编码**与**ID**，混用 | 关联不清、重命名会断链 | 全部以 `id`(ULID) 外键关联，编码只是展示字段 |
| `data_digitalplot` 仅存 `f_coordinate`(255 字符，实测为空) 与面积，几何另存 shp | 几何与属性分离，易失配 | 几何入库（GeoJSON），shp 仅作导入导出 |
| `data_zonaldata`（0 行）有设计无流程 | 表型筛选没有数据来源 | 新 `plot_measurement`，由"分区统计/逐小区算法"写入 |
| `task_info`（0 行）字段为文本拼接（`f_modeltypes` 逗号串等） | 无法做进度/子任务 | 新 `job` + `job_item` |
| `T_MET_THEMRASTER/VECTOR/FILE` 三张元数据表按类型拆分 | 重复且僵硬 | 统一 `dataset` + `dataset_meta`(JSON) |
| 用户/角色/功能表（`usr_*`、`usr_function`…） | 单机桌面、无授权体系，不需要 | 不迁移 |
| `T_BIZ_MXDTEMPLATE`（60 条 `.mxd`） | ArcGIS 私有 | 不迁移 |

## 2. 实体关系

```
project 1──n experiment 1──n observation 1──n field 1──n plot
                                   │                       │
                                   ├──n dataset            └──n plot_measurement ──▶ algorithm_run
                                   ├──n job 1──n job_item
sensor_profile 1──n observation
algorithm_preset ──▶ algorithm_id
report ──▶ observation(s)
plot_template (小区模板：行列/间距/尺寸)
setting(kv) · audit_log · schema_migration
```

## 3. 表结构草案（SQLAlchemy 落地前的概念稿）

> 约定：主键 `id TEXT`(ULID)；时间 `TEXT`(UTC ISO-8601)；`*_json` 存 JSON；所有表含 `created_at/updated_at`；软删除用 `deleted_at`。

**project**（工作区/项目）：`id, code, name, region_code(行政区划码), location_json, owner, description, workspace_rel_path, default_params_json`
**experiment**：`id, project_id, code(如 T01), name, crop(水稻), variety_desc, soil_json, climate_json, fertilization_json, irrigation_json, field_count, plant_density, plot_size_json, owner, description, params_override_json`
**observation**：`id, experiment_id, code(如 R01), name, observed_at, location, sensor_profile_id, flight_json(航高/重叠率/速度…), remark, params_override_json`
**sensor_profile**：`id, name(如 MS600), kind(rgb/multispectral/lidar), bands_json`
 - `bands_json` 示例：`[{"index":1,"name":"Blue","role":"blue","center_nm":450},{"index":2,"name":"Green","role":"green","center_nm":555},…]`，**算法 manifest 的 `bands[].role` 靠它自动映射**。
**field**（田块）：`id, observation_id, code(F01), name, geom_geojson, crs, area_m2`
**plot**（数字小区）：`id, observation_id, field_id, plot_seq(P001), plot_code(短码，见 §4.1), region_code, name, geom_geojson, crs, centroid_lon, centroid_lat, bbox_json, area_m2, source(auto|manual|template), variety, attrs_json`
 - 唯一约束：`(observation_id, plot_code)`。
 - 品种、处理等业务属性放 `attrs_json`（字段字典由 `plot_field_def` 管理，支持自定义字段）。
**plot_field_def**：`id, key, label, type(text|number|enum|date), enum_json, required, order` — 属性表列定义来源，替代旧 `sys_fieldlist`。
**dataset**：`id, observation_id?, kind(raster|vector|pointcloud|table|image|report|plot_crop), name, path_rel, source_path, format, crs, bbox_json, meta_json(分辨率/波段/nodata/统计/点数…), size_bytes, sha256?, thumbnail_rel, role(source|result|plot_crop|…), produced_by_run_id?`
**algorithm_run**：`id, algorithm_id, algorithm_version, job_id?, params_json, device, started_at, finished_at, git/lib_versions_json` — 记录**可复现信息**（含 torch/rasterio 版本、模型 sha256）。
**plot_measurement**：`id, plot_id, observation_id, param_code(LAI/PANICLE_COUNT…), mean, min, max, std, count, value_text?, unit, algorithm_run_id, created_at` — 唯一约束 `(plot_id, param_code, algorithm_run_id)`；"最新一次"通过视图取。
**job / job_item**：见 04 §3；`job_item` 对应批量中的"小区 × 算法"子任务。
**algorithm_preset**：`id, algorithm_id, name, params_json, is_default`
**report**：`id, name, template, observation_ids_json, state, percent, output_rel, params_json`（对应旧 `T_REPORT` 的有效部分）
**setting**：`key, value_json`
**audit_log**：`id, at, action, target, detail_json`（对应旧 `log_dataoperation`；新增 `actor_kind(human|agent|system)`、来源能力与 Run/Job 关联，不因此引入多用户权限系统）

## 4. 编码与属性继承

### 4.1 小区编码：短码（决策 D-20）

沿用现网数据（`data_digitalplot`）的格式：

```
320682  RGT01  F01  P001   →   320682RGT01F01P001
区划码  实验码  田块  小区
```

| 段 | 来源 | 规则 |
|---|---|---|
| 区划码 | 实验的 `region_code` | GB/T 2260 六位；选择来源为区划字典（06 §6 种子数据） |
| 实验编码 | `experiment.code` | **长度不固定**（现网有 `T01`、`RGT01`、`YCQX_T01`） |
| 田块号 | `field.code` | `F` + 2 位，如 `F01` |
| 小区序号 | `plot.plot_seq` | `P` + 3 位，如 `P001`，同一田块内递增 |

要点：
- **不含**日期、观测号和校验码（V2.0 设计稿的长码方案 `…T01R01F01P01XXXX` 不采用；旧代码里也没有 MD5 实现）。
- 各段**分字段存储**，编码字符串只用于**展示与导出**，**不反向解析**——实验编码变长，拼接后无法无歧义拆回各段。
- 同一物理小区在不同观测里**沿用同一编码**（"应用数字小区"即复制几何并保留编码），因此编码是**跨观测对齐的天然键**：趋势图、相关性按 `(experiment_id, plot_code)` 连接。
- 唯一性：`(observation_id, plot_code)`。
- 编码一旦生成不因实验改名而变化；确需变更走"重新编码"命令并记审计日志。
- 生成函数是后端的单一入口；格式若将来变化，只需改这一处，库里的分字段数据不用迁移。

### 4.2 属性继承（项目 → 实验 → 观测）

- 每层有 `params_json`（默认参数）与 `params_override_json`（本层覆盖）。
- 后端提供 `effective-params`：自上而下**深度合并**，子级覆盖父级，并标出每个值的**来源层级**（UI 用淡色标注"继承自实验"）。
- 覆盖"仅对当次生效"：修改观测不回写实验。

## 5. 工作区目录

```
<工作区>/                       ← 项目 = 一个文件夹，可整体拷贝/备份
├─ yzpt.db                      SQLite（WAL）；schema_version 由 Alembic 管理
├─ rasters/<dataset_id>.tif     COG（导入后），含 overview
├─ pointclouds/<dataset_id>.*   点云原件 + 降采样缓存
├─ vectors/                     导入/导出的 shp/gpkg 副本（可选）
├─ plots/<observation>/<source_dataset>/<plot_code>.tif  小区分割产物（D-38）；同目录 index.json
├─ results/<run_id>/            算法输出（栅格/文本/图片/日志）
├─ reports/                     生成的报告
├─ thumbnails/
└─ cache/                       可随时清空
```

- M4 小区影像集合是按观测/源数据集重用 ID 并替换文件的可变处理缓存，不是不可变研究快照。算法 Run、Recipe 或训练快照要长期引用它时，先冻结内容与索引到独立版本目录；只保存原路径与哈希不能防止后续覆盖。已有清理缓存语义保持，版本化产物不能落在可清理目录。
- M4 小区影像集合登记一个 `dataset(kind=plot_crop, role=plot_crop)`，`path_rel` 指向源影像分割目录；`meta.items` 与 `index.json` 一致，含小区 ID、短码、相对路径、尺寸与范围；`meta.count` 为小区数，`size_bytes` 为裁片与 `index.json` 之和，`thumbnail_rel` 指向拼图缩略图。读取接口见 12 §3。
- 数据库里存**相对路径**，工作区移动后仍可打开；外部引用的文件另记绝对路径并检测丢失。
- "备份"= 压缩 `yzpt.db` + 选定子目录；"清理缓存"只动 `cache/` 与 `plots/`。
- 应用级设置不放工作区（见 02 §5）。

## 6. 迁移与版本

- Alembic 管理 schema。`backend/app/db.py` 已改为比较工作区 current revision 与实际目标 head；需要升级才通过 SQLite backup API 创建一致性备份，再迁移。已验证真实 `0001` 样本升级至 `0002`、迁移故障恢复以及移动目录后重开。
- 使用 SQLite backup API 或等价一致性方式处理 WAL，不在仍有写入时只复制主 `.db` 文件。记录备份路径、源/目标版本；迁移失败保留原库和备份，不继续写半升级工作区。必须用实际 `0001` 样本验证升级、失败恢复、搬移目录后重开。
- 旧版数据**不兼容**（D-07）；`dic_district`/`dic_district_town`（行政区划字典，约 3 千条）可作为**种子数据**复用——它是行政区划码选择的来源，建议导出为 `resources/seed/district.json` 随包提供。
- 字典与种子（品种字典、传感器预设如 MS600、色带、分级方法）放 `resources/seed/`，首次建库时灌入。

## 7. Agent、产物与训练的增量数据契约

### 7.1 A1/A2 运行与副作用

下表约束业务语义，不预先要求每项都拆成独立 SQL 表；现有实体可以渐进扩展。需要唯一性、顺序读取和事务更新的字段须有数据库约束/索引，不能只放一个不可查询的 JSON 对话块。Pydantic 的内部存储格式保留 SDK 版本信息，通过适配器与应用记录关联。

| 对象 | 最低信息与约束 |
|---|---|
| Session / conversation | 工作区、标题、当前 Run、创建/更新时间；一个会话包含前后相接的多次 Run |
| AgentRun | 目标、工作区身份与 epoch、输入快照、模型配置引用、预算/用量、状态、父/根/后继关联、起止时间和结果；具体字段/状态遵循 13 §5.1 |
| 消息 / checkpoint | 会话/Run、稳定序号、角色、内容或大内容引用、序列化版本、完整性；不存模型密钥 |
| control_request | 唯一 request_id、action、目标 Run、payload hash、pending/acknowledged、结果与后继引用；状态确认与事件在同一事务 |
| tool_effect | operation_key、输入摘要、Run/tool_call、状态、Job/产物引用、错误；工作区内 operation_key 唯一 |
| run_event | 工作区内持久单调 event_id、schema_version、UTC 时间、关联对象与载荷；统一事件目录见 13 §5.2 |
| Job 扩展 | operation_key、调用来源、Run/根与共享归属、执行环境、期限/受控持续运行策略、进程身份、取消、发布状态；支持后继 Run 关联已有 Job |
| Artifact | 稳定 ID、类型、不可变相对路径、大小、哈希、输入版本、生成 Job/Run、校验/发布状态；同一发布请求不可重复登记 |
| 对象 revision / Proposal | 目标 ID、基础业务 revision、草稿 revision、差异、校验与应用结果；冲突检查在后端原子完成 |

Run ID、模型 tool_call_id、业务 operation_key、Job ID、event_id 和 UIMessage ID 各有职责，不互相替代。客户端重试携带同一 request_id；不同参数重用同一键返回冲突。前驱续跑采用唯一后继约束，不能因双击或两个客户端同时请求而产生两个运行。

快照读取返回事件游标与对象 revision；订阅从该游标后接续，不能漏掉快照与订阅间的事件。同一 SQLite 内的效果记录、业务状态变更与对应事件必须在同一事务提交；发送 SSE 放在提交后。文件发布不在数据库事务内，按 §7.2 单独对账。大日志/栅格/模型文件不写入事件载荷，引用带保留策略的文件或分段日志。

### 7.2 文件发布与不可变输入

暂存输出与正式输出分开：写入→检查结构/完整性→生成 manifest→发布→幂等登记。数据库事务无法包住文件系统动作，因此需要可恢复的发布记录；重启检查完成标记、哈希与已登记对象后决定补登记或清理，不能凭目录存在就认定成功。

已发布的算法、Agent 和训练结果使用独立版本路径，如 `results/agent/<run_id>/`、`results/algorithms/<algorithm_run_id>/`、`results/training/<training_run_id>/`。这些是拟定的新路径，不迁移或删除现有 `results/<run_id>/`。存量相对路径继续有效。训练数据可放 `results/snapshots/<snapshot_id>/`；复现记录保存工作区相对引用，不依赖作者机器盘符。

一个输入快照至少固定源数据版本、CRS/分辨率/波段含义、nodata、预处理参数、小区几何及属性版本、文件清单和内容哈希。冻结方式可采用复制或经验证的内容寻址存储；不要用仍会被原位覆盖的硬链接作为不可变保证。外部原始数据不能复制时明确标记引用策略，使用前验证内容，缺失或变化则停止该计算并说明原因。

### 7.3 A4 的科学结果与 Recipe

`algorithm_run` 与 `agent_run` 分开：前者是确定输入和参数的一次算法执行，后者记录自主任务过程。测量值必须指向真实算法执行及其产物；Agent 的文字结论不能直接写成没有计算来源的 `plot_measurement`。

逐小区测量新增算法/公式版本、有效像元数、掩膜与阈值定义、单位、质量标志、失败/缺失原因及输入 revision。影像未覆盖、全部 nodata 或有效观测像元数为 0 时记为缺失；有有效观测像元而植被像元数为 0 时，覆盖度是合法的 0，不能误记为缺失。如果 ExG 仅在植被子集上汇总，该子集没有样本时其统计值另记缺失。覆盖度和 ExG 的具体口径随已验证的算法版本记录，跨批次比较先核对口径。

Recipe 保存方法名称/版本、参数、输入类型与前提、算法/脚本/模型版本、源 Run/结果、验证状态和资源要求；引用不可变内容。Recipe 可复放成功方法，Agent 也可根据新输入调整并生成新版本；它不控制所有任务的推理步骤。Skill 是方法知识，Run 是实际过程，Recipe 是可复现做法，三者不可合并成同一段聊天记录。

### 7.4 A6 的训练与模型来源

| 对象 | 必需来源信息 |
|---|---|
| TrainingSnapshot | 样本/标注清单、来源观测和小区、预处理版本、标签定义、内容哈希、缺失/剔除说明 |
| SplitManifest | train/validation/test 的稳定样本 ID、分组键、随机种子与划分版本；预处理拟合只使用训练集 |
| TrainingRun | 快照/划分、模型架构与初始化权重、超参数、解释器/依赖版本、GPU/驱动、种子、Job、日志、checkpoint 和停止原因 |
| EvaluationRun | 固定评估数据、候选模型、指标定义/单位、阈值、样本数、预测与失败样例；与训练过程分开 |
| ModelCandidate | 权重哈希、适用任务/输入形状、来源 TrainingRun/EvaluationRun、导出格式、兼容性测试与状态 |
| ModelSelection | 哪项算法/任务选择了哪个版本、何时选择、人工或 Agent 来源；保留前一版本供回退 |

同一地块/航次/物理小区的相关切片应按研究泛化目标成组划分，不能随机打散后宣称独立测试。跨日期或跨试验评估要记录划分依据与实际样本量。训练可复现指输入与方法可重建；涉及 GPU 非确定算子时记录限制，不承诺跨机器权重逐字节一致。

候选训练完成、ONNX 导出、兼容性验证和默认模型切换是不同记录。现有 `model_library.py` 的 `plot_segmentation`、NCHW/通道/输出形状及哈希校验继续生效；扩展任务类型需要真实训练与推理链共同支持。


