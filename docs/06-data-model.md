# 06 · 数据模型

> M1–M3 落地说明（2026-11-10）：当前物理 schema 版本 `0001`。项目/实验/观测/传感器/田块/数据集/模板/字段定义/作业/草稿/视图状态/审计以 SQLAlchemy `entity(kind, parent_id, code, name, data JSON, timestamps, deleted_at)` 存储，保留概念模型的分层与结构化字段；小区使用独立 `plot` 表及观测/田块外键、观测内短码唯一约束。实体编码另有作用域唯一索引，业务引用在服务入口校验。下文概念稿用于后续规范化扩展，不代表已建出所有 M5/M6 表。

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
**audit_log**：`id, at, action, target, detail_json`（对应旧 `log_dataoperation`，单机无用户字段）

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

- M4 小区影像集合登记一个 `dataset(kind=plot_crop, role=plot_crop)`，`path_rel` 指向源影像分割目录；`meta.items` 与 `index.json` 一致，含小区 ID、短码、相对路径、尺寸与范围；`meta.count` 为小区数，`size_bytes` 为裁片与 `index.json` 之和，`thumbnail_rel` 指向拼图缩略图。读取接口见 12 §3。
- 数据库里存**相对路径**，工作区移动后仍可打开；外部引用的文件另记绝对路径并检测丢失。
- "备份"= 压缩 `yzpt.db` + 选定子目录；"清理缓存"只动 `cache/` 与 `plots/`。
- 应用级设置不放工作区（见 02 §5）。

## 6. 迁移与版本

- Alembic 管理 schema；每次打开工作区检查版本，**向前自动迁移前先备份 `yzpt.db`**。
- 旧版数据**不兼容**（D-07）；`dic_district`/`dic_district_town`（行政区划字典，约 3 千条）可作为**种子数据**复用——它是行政区划码选择的来源，建议导出为 `resources/seed/district.json` 随包提供。
- 字典与种子（品种字典、传感器预设如 MS600、色带、分级方法）放 `resources/seed/`，首次建库时灌入。
