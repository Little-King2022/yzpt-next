# 12 · M4 预处理：实现规格

日期：2026-11-15。本文保留 **M4 预处理已实现阶段的规格**，功能 ID 见 01 的表型数据处理范围，决策 D-34 – D-42 见本文 §2 与 00；实际完成记录及验证限制见 [10](10-m1-m3-delivery.md)。

> 2026-11-16：后续顺序由 [08 的 A0–A7](08-roadmap.md) 覆盖旧 M 排期，Agent 通过 [13](13-agent-harness.md) 的共同领域能力调用已有预处理；Classic/Agent 的工作区与后台完成行为以 [14](14-agent-workbench.md) 为准。本文不是要求重做 M4，也不表示其产物已经具备 A4/A6 的研究快照和训练版本契约。

M4 历史出口标准：**小区分割产物可被算法消费；批处理进任务中心。**

## 1. 范围

| 功能 ID | 命令 | 本期 |
|---|---|---|
| F-PRE-01 | 格式转换 | 实现 |
| F-PRE-02 | 标准统一 | 实现 |
| F-PRE-03 | 田块拼接 | 实现 |
| F-PRE-04 | 小区分割 | 实现（主线关键） |
| F-GIS-01 | 影像裁剪（范围 / 掩膜） | 实现 |
| F-GIS-02 | 投影转换 | 实现 |
| F-GIS-03 | 重采样 | 实现 |
| F-GIS-04 | 数据合成（波段合成） | 实现 |
| F-PRE-05 | 辐射校正 | `flag: stub`（03 §12） |
| F-PRE-06 | 几何校正 | `flag: stub`，控制点组件 |
| F-PRE-07 | 空间配准 | `flag: stub`，与 F-PRE-06 共用控制点组件 |
| F-GIS-14 | 大气校正 | `flag: wip` |

M4 不实现 F-GIS-05 及以后的 P1/P2 工具，也不纳入 F-GIS-15；长期范围仍以 01 为准。`stub/wip` 不能注册成 Agent 可执行能力。

## 2. 决策

| ID | 决策 |
|---|---|
| D-34 | Ribbon 新增选项卡 **数据处理**（位于"数字小区"之后）。分组：**预处理**：**小区分割**（大）、**田块拼接**（大）、格式转换、标准统一 · **校正**：辐射校正、几何校正、空间配准（stub）、大气校正（wip） · **空间工具**：影像裁剪、投影转换、重采样、数据合成。全部"图标 + 名称"（D-31），降级规则同现有 Ribbon。 |
| D-35 | 工具界面 = 一个通用的**非模态工具窗口**（03 §8 的形态，M5 算法对话框将复用它）：输入区（数据集选择器，可多选，缩略图 + CRS 标签）、参数区、输出区（名称/目标观测）、底栏（运行 / 取消）。各工具的参数用 TS 声明（`apps/desktop/src/app/tools.ts`），通用组件渲染；后端用 Pydantic 逐工具校验。不写说明文字（D-22）。 |
| D-36 | 后端统一作业类型 `preprocess`，`params.tool` ∈ `convert / standardize / mosaic / plot_split / clip / reproject / resample / stack`。**一次批处理 = 一个作业**，作业内逐项处理并上报总体进度（"第 i/n 项"），结果 `result.items[]` 记每项状态与产出。M4 不含父子作业树，后续按 A 路线图与 F-ANA-15 扩展。单项失败不终止其余项；全部失败作业为 failed，部分失败为 succeeded 并在结果中标出失败项。发布前取消不登记产出（暂存目录机制）；已成功发布的结果不因后来停止 Agent 而回滚。 |
| D-37 | 产出：工作区内的栅格产出一律写成 COG（`rasters/<dataset_id>.tif`），登记为 `dataset`，`role: "derived"`，`meta.provenance = {tool, params, inputs:[dataset_id…], job_id, versions}`；默认归属输入所在观测，可在输出区改为同实验的其他观测。作业完成后第一个产出自动加入地图并成为当前图层（11 §2.7），其余在资源管理器与数据目录可见。 |
| D-38 | **小区分割**：输入 = 一个栅格数据集 + 该观测**已保存**的小区（全部 / 当前选中）；参数：外扩缓冲（m，可为负）、掩膜外部为 nodata（开关，默认开）、输出格式固定 GeoTIFF（分块、deflate）。小区几何 CRS 与影像不同时先重投影。输出 `plots/<observation_id>/<source_dataset_id>/<plot_code>.tif` + 同目录 `index.json`；登记**一个** `dataset`：`kind: "plot_crop"`、`role: "plot_crop"`、`path_rel` 指向该目录、`meta.items = [{plot_id, plot_code, path_rel, width, height, bounds}]`、`meta.source_dataset_id`。同一源影像重复分割时替换旧产物（可再生）。`plot_crop` 不进入地图图层树：资源管理器在所属观测下列出一行（名称与小区数量），选中后检查器显示缩略图（最多 16 个小区的拼图）、数量、大小、源影像、坐标系，以及按小区编码列出的像元尺寸（点击定位到地图并选中该小区），并提供“打开文件夹”；登记时写入 `size_bytes`（裁片与 `index.json` 之和）、`thumbnail_rel` 与 `meta.count`，旧记录在读取数据目录时回填 `size_bytes` 与 `meta.count`；数据目录与资源管理器的每个数据集行均提供“打开文件夹”。提供后端读取函数 `plot_crops(observation_id, source_dataset_id?)` 供 M5 逐小区算法消费。 |
| D-39 | **格式转换**：输入 = 工作区数据集或外部文件；输出 = 外部文件夹，格式 GeoTIFF / COG / ERDAS IMG / ENVI / PNG / JPEG（PNG/JPEG 仅 8 位 1/3/4 波段，否则按拉伸转 8 位）；可选"加入当前观测"（走现有导入流程转 COG）。**标准统一**：对多个数据集统一 CRS、分辨率、重采样方法、数据类型、nodata，并按命名模板（`{observation}`、`{date}`、`{sensor}`、`{name}`）命名产出。 |
| D-40 | 坐标系选择器：常用列表（WGS 84 EPSG:4326、CGCS2000 EPSG:4490、CGCS2000 3° 高斯带按影像中心自动推荐、WGS 84 UTM 按中心自动推荐、Web Mercator 3857）+ EPSG 代码/名称搜索（pyproj 数据库，后端 `GET /crs?q=`）。 |
| D-41 | 按用户要求于 2026-11-15 修订：`import / vector_import / vector_export / preprocess` 在作业启动、取得实际 CPU 槽位后，由父进程按总内存与当前可用内存计算缓存。自动公式 `clamp(available_mb × 0.15 / cpu_slots, 256, min(2048, total_mb × 0.10))`，向下取整到 64 MB 倍数；设置 → 运行环境 可切换自动/手动，手动整数范围 `128..total_mb // 2`。优先级为开发环境 `YZPT_JOB_GDAL_CACHE` > 手动 > 自动。预算随 runtime 写入作业并在 worker 首次 GDAL 导入前设置；API 384 MB、auto_label 原行为保持。 |
| D-42 | 开发阶段不设内存上限。02 §8 的空闲内存预算（≤ 800 MB）为规划期估计，已取消；E2E 与 `accept_m4.py` 只记录内存实测值，不作通过/失败判定。最低硬件要求仍待 O-09。 |

### 2.1 后续接入的现行约束

D-37 的自动激活图层是 M4 历史行为；A3 后完成事件只更新对应任务、产物与状态栏，显式查看/跟随才改变当前文档，不能抢走人工编辑焦点。D-35 的工具窗继续服务 Classic，Agent 调用同一服务而非模拟点击窗口。

D-38 的 `plot_crop` 是**可替换、可再生的裁片集合**，不能仅凭其目录或 dataset ID 就当作不可变研究输入。A4 的测量/Recipe 与 A6 的训练需绑定输入数据内容、小区几何 revision、参数及文件 hash，并保存可复核的快照/artifact；缓存重复分割或清理不得破坏这些已登记版本。保留当前裁片接口，不要求先重构全部预处理才能接入 Agent。

Agent 读取 D-36 的结果必须检查逐项状态和告警，不能把 Job `succeeded` 等同于所有小区均成功。持久事件、幂等提交、发布对账与新运行身份按 13 增量实现，本文的 M4 Job 不因此自动获得恢复执行能力。

## 3. 后端

### 3.1 结构

```
backend/app/preprocess/
  __init__.py      run(root, params, progress) 按 tool 分派
  kernel.py        共享内核：open/warp(WarpedVRT)/write_cog/clip/mask/merge/resample/stack
  tools.py         各工具的 Pydantic 参数模型 + 逐项执行
  plot_crops.py    小区分割与 plot_crops() 读取
```

- 在 `jobs.worker` 中增加 `preprocess` 分派；`Jobs._run` 支持结果中的 `datasets: [...]`（多产出）与 `staged`，保持现有单 `dataset` 行为。
- **大文件**：全部窗口化 / 分块处理；重投影用 `WarpedVRT` + 分块写；拼接用 `rasterio.merge` 的窗口参数或分块；不得把 GB 级整景读入内存。COG 写出复用 `gis.py` 中导入流程的 COG 生成方式（抽成内核函数，导入也改用它）。
- 每个工具每处理一块/一项调用 `progress`；取消依赖现有进程终止 + 暂存目录清理。
- 统计、缩略图：产出数据集与导入一致（复用导入中的统计/缩略图代码）。
- 拼接：输入 CRS 不同则统一到第一个输入的 CRS；分辨率可选 最高 / 最低 / 第一个 / 自定义；重叠取值 first / last / min / max；波段数不一致报"人话"错误。
- 波段合成：多个输入（各自可选波段）按列表顺序合成；网格不同则对齐到第一个输入；波段描述写入产出；可选择为产出指定传感器配置。
- 裁剪：范围（地图上框选的 bbox + CRS）或掩膜（小区图层全部/选中、田块、矢量数据集、外部 shp/gpkg/geojson）；掩膜外 nodata 开关。
- 错误：`UserError` 中文人话；技术细节 `logger.exception`。

### 3.2 API

- `POST /jobs`（`type: "preprocess"`）沿用现有提交方式；请求体经 Pydantic 判别联合按 `tool` 校验。
- `GET /crs?q=&near=lon,lat` → `[{code, name, kind, recommended}]`。
- `GET /plot-crops?observation_id=` → 产物摘要（供检查器与 M5）。
- `POST /datasets/{id}:reveal` → 204；在系统文件管理器中显示数据集文件（`plot_crop` 为其目录）。
- 改动后运行 `pnpm api:generate`，**不手写** `schema.d.ts`。

### 3.3 占位工具的草稿

辐射校正 / 几何校正 / 空间配准的界面状态存为工作区草稿（已有 `draft` 实体），键 `tool:<id>:<observation_id>`；控制点导入导出为 CSV（`id,src_x,src_y,dst_x,dst_y`）。不新增任何执行端点。

## 4. 前端

- `ribbon/manifest.ts` 新增选项卡（D-34）；`app/commands.ts` 新增命令，带 `featureId`、`flag`、`when`（需打开项目且有观测；小区分割需该观测有已保存小区与栅格）。
- `dialogs/ToolWindow.vue`（通用非模态窗口）+ `app/tools.ts`（工具声明）+ 通用控件：数据集选择器、坐标系选择器、分辨率输入（数值 + 单位后缀）、重采样方法、波段列表（拖动排序）。
- 地图交互：裁剪的"地图框选范围"；控制点"从地图取点"（复用 MapView 交互模式，Esc 取消）。
- 占位窗口（D-21 / 03 §12）：`dialogs/CorrectionWindow.vue` 三种模式；控制点表（行内编辑、选中行与地图点联动、添加/删除/清空/取点/导入/导出、撤销重做）；底栏 保存 / 撤销 / 重做 / 执行（禁用）/ 取消；标题旁"开发中"标签。
- M4 任务完成行为见 D-37；后续 UI 按 14 的查看/跟随规则接入，失败项在任务中心可展开查看。
- 观测检查器显示"小区影像 n"；数据目录显示 `derived` 与 `plot_crop` 的来源（工具、输入）。
- 所有文案进 `app/i18n.ts`（zh-CN），遵守 D-22。

## 5. 测试与验收

以下是 M4 的历史验收场景与后续预处理代码变更的回归依据，不表示每项已通过；执行结果见 10。仅修改指导文档时不重跑这些算法或 GPU 测试。接入 Agent 后还需按 08/13/14 验证事件、版本绑定与模式交接。

- 后端 pytest（`backend/tests/test_preprocess.py` 等）：以代码生成的小栅格为夹具（含**中文与空格路径**、不同 CRS、多波段 uint16、nodata）；逐工具断言 CRS、transform、尺寸、波段数/描述、像元值抽检、COG 有效性（overview + 分块）；小区分割断言每个小区一个文件、像元落在多边形内、`index.json` 与 `meta.items` 一致、重复分割替换旧产物；批处理部分失败；取消后无登记产出与残留文件。
- 前端 Vitest：命令 `when`/`flag`、工具声明到表单的校验、控制点表撤销重做。
- E2E：网格小区保存 → 小区分割 → 检查器显示数量；重采样产物可查看（M4 原场景自动加入地图，A3 起验证不抢焦点及显式查看）；几何校正占位窗口可添加控制点、撤销且执行按钮禁用。
- M4 代码交付检查：`pnpm typecheck`、`pnpm test`、`pnpm lint`、`pnpm backend:test`、`pnpm test:e2e`；记录实际运行与结果，不根据规格文字宣称通过。
- 真实数据（可选，私有）：用 `artifacts/real-acceptance` 中的真实 1.045 GB 多光谱 COG 跑一次投影转换与小区分割，记录耗时与峰值内存到 10 的 M4 小节；不提交真实数据。

## 6. 交付回写

本节记录 M4 当时的交付动作，版本 `0.3.0` 已是当前基线；不因更新本文重复修改版本或新增已通过记录。后续 A 阶段按 08、15 回写状态。

- 01：更新状态表（F-PRE-01..07、F-GIS-01..04、F-GIS-14）。
- 10：新增「M4 预处理（0.3.0）」小节：实现、验证命令与结果、未覆盖项。
- 根 `package.json` 与桌面包版本 → 0.3.0。

