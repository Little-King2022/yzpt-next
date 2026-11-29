---
name: data-import
description: 当用户要求从本地目录批量导入 RGB、DSM、plot_mask，按日期创建观测、续导或核验已有导入时使用。涵盖源文件盘点、日期与影像配对、持久 Job、矢量保存为数字小区、RGB 预览与图层顺序核验。
---

# 多日期影像与数字小区导入

目标是可继续、可核验的真实业务数据。按实际情况调整计划；不要把历史站点的日期、数量、传感器或路径作为默认值。

## 盘点与绑定

1. 加载 `data_import`，用 `read_import_context` 核对项目、实验、传感器、观测和已有数据；有 `next_offset` 时翻页。
2. 对用户指定绝对目录调用 `list_import_directory`；逐层读取实际子目录并翻页。工作区的 `list_files/read_file` 不接受外部源文件路径。不要为盘点创建原生脚本或读取 Agent 检查点。
3. 用 `inspect_import_source` 检查 TIFF 波段数、类型、CRS、像元大小、nodata，检查矢量格式、字段、要素数和 Shapefile 的 `.shp/.shx/.dbf/.prj` 文件族。缺 CRS 或 sidecar 时先解决，不猜投影。文件名含 mask 不代表它一定是矢量。
4. 形成清单：`observed_on, source_group, data_role, absolute_path, source_signature, target_observation_id, job_id, state`。使用 `native_files.write_file` 保存任务清单，以便恢复。日期取可信采集记录、目录或文件名；不要把文件修改时间当采集日期。来源冲突或同日已有多个观测时提出具体问题。
5. 一天一次观测仅在用户要求该口径时执行：`ensure_import_experiment` → `ensure_daily_observation`。同日多 RGB/DSM 放同一观测，用 source_group 区分同日不同田块/航带。读取已有传感器 ID；DSM 的单波段高程不等于 RGB，也不证明是相对株高。

## 执行与恢复

- 用 `submit_data_import` 提交 RGB/DSM/栅格 mask；使用明确的 data_role 和稳定的 source_group。保留原文件，不把 GB 像元放进对话。
- 矢量用 `submit_plot_mask_import`。提交后调用 `await_jobs` 结束本轮，作业完成后自动继续；成功后再调用 `save_imported_plot_mask` 保存数字小区。单次核对状态可用 `read_job`，禁止循环查询。
- 栅格 mask 不能直接当多边形保存；现有工具没有通用栅格转小区能力，先确认标签语义和转换方案，再用受管代码/Job 生成可核验矢量；不能声称已完成。
- 大数据始终通过持久 Job；受理后记录 job_id。继续时核对回调结果和现有数据，只补缺项；源签名相同会复用作业，参数或文件变化时先核对。
- 数字小区只保存到空观测；保留源属性和 source_feature_id，不覆盖已有小区或人工草稿。已有小区应核验或通过领域工具沿用，不能直接写 SQLite。
- 标准 plot_code 由领域服务分配。相同数量或相同编码不能证明同一物理小区；复用掩膜必须检查 CRS、空间覆盖和源 ID 对应。跨期对应不清楚时保留为未核验，不靠要素顺序猜测。

## 验证与交付

1. 每个目标观测调用 `audit_import_observation`：核对导入 Job 终态、文件存在、保存的小区数量/版本、空/无效几何、重复编码、RGB 缩略图与栅格顺序。
2. RGB 应在 DSM 上方。需要调整时用 `arrange_observation_rasters` 传入该观测**全部**栅格 ID，自上而下；回读核对。它只重排影像，数字小区与其他图层保持原位；需要移动数字小区图层时加载 `display_order`，用 `arrange_observation_layers`（小区 ID 为 `plots`）。不要为显示问题重复导入影像或重建小区。
3. 核对跨期源 ID 与编码映射，区分“观测小区记录数”和“实验内唯一小区编码数”。需要详细属性时按需读已保存小区；摘要未验证的项不能标为通过。
4. 报告用日期表列 RGB/DSM/矢量/已保存小区及 Job/数据引用，单独列失败、待处理和未验证项。不能把历史的 3 日期、9 Job 或 90 小区复制成结果。
5. metadata 与 geometry 通过不等于 GUI 验收。实际地图边界、定位、点击选择、RGB 卡片和时间线需真实界面验证；无界面控制能力时明确待人工检查。像素级配准、DSM 垂直基准另行核验。
6. 使用 `show_classic_page` 提供目标实验概览或观测地图入口；多期入口用一次 `show_classic_pages`。直接传入已保存 ID，不手写 OpenUI 程序。工具返回 `status=rendered` 后按钮已发布，简短收尾，等待用户点击；不重复渲染或创建测试界面。

## 推荐任务提示词

“把 `<源目录>` 导入当前项目的 `<实验>`，一天一次观测，同日可含多组 RGB/DSM。先加载 data-import，读取现状并保存源清单，使用 data_import 工具和持久 Job；将矢量 plot_mask 保存为数字小区，保护已有数据和草稿。可恢复地补齐缺项，核对每个 Job、小区、RGB 预览和顺序，报告证据和仍未验证的项目。”
