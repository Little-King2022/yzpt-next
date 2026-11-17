# 01 · 功能清单与迁移范围

> 2026-11-18：下一轮工作流优化建议见 [22](22-workflow-review.md)、[23](23-workflow-product-spec.md)、[24](24-workflow-implementation-plan.md)。新增目标是单试验多期表型到材料鉴选的闭环，不是全量育种管理系统；W0–W5均未实施。下文保留稳定功能ID，当前代码事实以17/18/21及22的固定提交审查为准。

本文维护功能范围和稳定 ID（`F-模块-序号`），供路线图、测试与提交引用。2026-11-16 起，产品方向以 D-43–D-52 为准，A0–A7保留能力分组，当前增量顺序以 [08-roadmap.md](08-roadmap.md) 的W0–W5及24任务卡为准；下文 M0–M10 是历史模块分组，不是必须顺序执行的开发阶段。新增 Agent 与训练范围见 §7，实际完成以当前状态和交付记录为准。

## 当前实现状态（2026-11-16）

| 功能 ID | 状态 |
|---|---|
| F-APP-01..07 | M1 核心已实现；自动桌面验证，系统拖拽/Snap/多屏人工回归待补 |
| F-PRJ-01..06 | 已实现；CRUD、继承、传感器、COG/表格/点云导入；真实 1.045 GB 影像通过桌面验证；层级上下文与自动编号已调整 |
| F-PLT-01..08 | 已实现；旋转矩形、顶点修改、撤销重做、保存重开通过鼠标回归；真实旧模型 CUDA/CPU、旧解码器对照及 GPU 取消通过；人工农业精度另验 |
| F-DAT-01..02 | 已实现目录、元数据、导入、重命名接口、软删除 |
| F-GEO-01..08 | 已实现导航/图层/查询/量测/栅格与矢量样式/属性表；真实 GB 级首屏和交互已实测，2 GB+ 专项仍属 M0 |
| F-SYS-02 | 关于已实现；F-SYS-11 取消（D-33） |
| F-SYS-03 | 部分实现：处理缓存自动/手动、内存数据、开发环境覆盖；其他运行环境配置后续实现（修订 D-41） |
| F-PRE-01..04 | M4 已实现：六种格式转换、批量标准统一、田块拼接、小区分割；一个作业记录逐项结果；小区产物为可供 M5 消费的目录与索引 |
| F-GIS-01..04 | M4 已实现：范围/掩膜裁剪、投影转换、重采样、按序波段合成；窗口化 IO、COG、统计/缩略图与来源登记 |
| F-PRE-05..07 | M4 已实现交互占位：草稿、控制点编辑/地图取点/CSV/撤销重做；`stub`，执行禁用，无执行端点 |
| F-GIS-14 | `wip`，保留大气校正入口，不执行 |
| F-ANA-01、F-ANA-14..16、覆盖度/ExG | 2026-11-17：真实穗数 ONNX、波段公式、批量解析/分区统计与测量/Recipe 已实现；光谱输入与QC口径见 [17](17-m5-m6-phenotyping.md)，不表示全部旧模型已迁移 |
| F-SEL-01..05、F-SEL-08 | 2026-11-17：相关、指标表线性/岭回归、描述性地理探测器、趋势、品种分布和DOCX报告已实现；栅格回归、疾病等级图与独立科学验收缺口见 17 |
| F-ANA-02..05、F-ANA-07、F-SEL-02 增量 | 2026-11-17 第二批：旧学习模型检测/分类、点云结构候选和真实样本到栅格回归已接入双模式/Job/Harness，见 [18](18-m5-m6-migration.md)；病虫害检测不是等级，生育期不是数值叶龄，经验公式继续待标定 |
| F-AGT-01..08、F-AGT-10 | 已有 A0–A3 首轮实现：模型配置、官方 Harness、共享预处理、Skills、子任务、原生执行、持久运行、双模式和 MCP；真实模型与完整交互验收待补，见 [本轮记录](10-m1-m3-delivery.md#agent-first-delivery) |
| F-AGT-09 / 训练（§7） | 2026-11-17：表型测量与Recipe已实现并做定向验证；训练仍为计划项，ONNX推理不代表训练系统 |
| 交互重构（2026-11-15） | F-PLT-01 改为地图上交互式网格小区；F-PRJ-06 由试验概览页承担；F-DAT-01 元数据并入检查器；见 [11-ux-redesign.md](11-ux-redesign.md) |

验证证据与限制见 [10-m1-m3-delivery.md](10-m1-m3-delivery.md)。

## 1. 分级定义

| 级别 | 含义 |
|---|---|
| **P0** | 核心交付范围；当前增量先后按08/24的W任务。Agent 可根据输入直接进入可执行环节，不强迫所有任务走完整业务链 |
| **P1** | v1.x 紧随其后，主线跑通后补齐 |
| **P2** | 后续迭代，价值明确但不阻塞验收 |
| **开发中** | 保留 Ribbon 入口，命令 `flag: wip`：显示"开发中"标签，点击不执行。**不写假数据**（决策 D-06） |
| **界面占位** | 命令 `flag: stub`：打开**完整的交互界面**（表单、控制点表等），执行动作禁用，不产生结果、不写假数据；算法后续接入（决策 D-21）。目前仅辐射校正、几何校正、空间配准 |
| **不迁移** | 旧版遗留 / 小麦时代 / 与单机桌面无关 |

旧状态含义：**真实** = 有真实算法/数据处理；**演示** = 固定结果展示；**半成品** = 能打开但闭环未完成；**空壳** = 只有窗体或空函数。

## 2. 选定依据（为什么是这个范围）

1. **V2.0 设计稿**（`DOC\参考资料\250218-...pdf`）给出了桌面端 7 个一级模块：项目管理、数字小区管理、表型数据处理、模型管理、参数解析、表型筛选、系统维护。这是产品口径。
2. 旧版实际装配了 **9 个功能页**（`frmMain.initControl()`）：项目管理（`ProjectUI`）、地图操作、数字小区管理（`SZXQGL`）、表型数据处理（`BXSJCL`，25 个按钮）、参数解析（`CSJX`）、表型筛选（`BXSX`）、专题制图（`DataZTZT`）、数据工具（`DatatToolUI`）、系统维护（`HelpToolUI`）。
3. `BXSJCL` 的 25 个按钮里，只有**格式转换、标准统一、辐射校正、几何校正、空间配准、田块拼接、小区分割** 7 项出现在 V2.0 设计稿；其余 18 项（缓冲区、空间插值、影像分类、重分类、地形校正……）是旧 GIS 平台遗留的**通用栅格/矢量工具**，旧实现几乎全部依赖 ArcObjects/`Geoprocessor`。它们对水稻表型主线价值有限，降为 P1/P2，统一放进"空间工具"组。
4. 旧代码里被注释掉的页面（麦田、光谱指数、长势监测、作业处方、生产力预测、农情报告、施肥决策模型管理、空间分析、`YZPT.Menu.XMGL` 项目管理）是小麦时代功能，**不迁移**。
5. 真实性判断来自 `CODE\YZPT\README.md`、`红框算法集成台账.md` 以及本次对 `BXSJCL` 各窗体的代码指纹（行数、是否调用 ArcObjects）检查。**红框算法在台账中只做过脚本级验证，未做 UI 全量回归**，新版必须补"黄金样例"。

## 3. 功能清单

### M0 应用壳与通用能力

| ID | 功能 | 旧实现 | 级别 | 新实现要点 |
|---|---|---|---|---|
| F-APP-01 | Ribbon + 文档选项卡 + 停靠面板 + 状态栏 | DevExpress `RibbonControl`、`XtraTabControl(xtcMainView)`、TOC/Catalog 面板 | P0 | Classic 专业操作界面继续保留（03、11）；新增 F-AGT-07 Agent 主工作区，两者共享文档和领域状态 |
| F-APP-02 | 主题（浅/深）、字体、DPI | "Office 2010 Black" 皮肤、`SetProcessDPIAware` | P0 | CSS 变量 token；Electron 自带高 DPI |
| F-APP-03 | 命令系统（统一命令、快捷键、启用条件、feature flag） | 各 `*ItemClick` 事件散落 | P0 | 03 §3；Ribbon/右键菜单/快捷键共用同一命令注册表 |
| F-APP-04 | 后端进程管理、健康检查、日志 | 无（进程内） | P0 | 02 §5 |
| F-APP-05 | **任务中心**（底部面板 + 文档页） | `ucBatchAnalysisForm`、`task_info`、隐藏的新建/删除/监控按钮（半成品） | P0 | 04 §3；统一所有耗时操作，替代旧版模态进度条 |
| F-APP-06 | 文件对话框 / 拖拽导入 | `OpenFileDialog` 等 | P0 | 主进程原生对话框，仅回传路径 |
| F-APP-07 | 错误与通知（人话提示 + 日志） | `TraceHandler`、`Applog.log` | P0 | RFC 7807 problem+json；渲染端统一 toast / 详情抽屉 |
| F-APP-08 | 真实数据演示模式 | 新增（D-65） | P1 | 真实种子、独立文件副本、七场景、重置和返回原项目；Classic / Agentic 共用；见 [19](19-demo-mode.md) |

### M1 项目管理（项目 → 实验 → 观测）

| ID | 功能 | 旧实现 | 级别 | 新实现要点 |
|---|---|---|---|---|
| F-PRJ-01 | 新建 / 打开 / 最近项目（**项目 = 工作区文件夹**） | 旧"工程"=mxd；`data_projectlist.F_WorkSpace` | P0 | 工作区含 `yzpt.db`、`rasters/`、`vectors/`、`results/`、`reports/`；见 06 §5 |
| F-PRJ-02 | 实验管理：新建 / 打开 / 列表 / 参数（品种、土壤、气候、施肥、灌溉、田块数量/密度/尺寸） | `ProjectlUI`、`FrmAddProject`、`UCProject`；表 `data_projectlist`（**旧库把"实验"叫 project**） | P0 | 06 §3；旧库没有真正的"项目"层，新模型补上 |
| F-PRJ-03 | 观测管理：新建 / 打开 / 列表 / 参数（时间、地点、相机传感器、飞行参数） | `FrmObserve`、`UCObserve`；表 `data_observation`（传感器如 `MS600`） | P0 | 传感器参数改为结构化**传感器配置**（波段顺序/名称），供算法自动选波段 |
| F-PRJ-04 | 属性继承：项目→实验→观测，子级可覆盖（仅对本次生效） | V2.0 设计稿 | P0 | 06 §4 |
| F-PRJ-05 | 导入观测数据（影像 → COG、点云、表格） | `ImportData`、`DataOper` | P0 | 05 §3：校验 → 转 COG → 建金字塔 → 缩略图 → 入目录 |
| F-PRJ-06 | 实验/观测列表视图（含检索、缩略图） | 数据视图页 | P0 | AG Grid 文档页 |

### M2 数字小区管理（核心业务）

| ID | 功能 | 旧实现 | 级别 | 新实现要点 |
|---|---|---|---|---|
| F-PLT-01 | 新建数字小区（小区模板：空间信息 + 属性信息） | `FormNewRegion`、`Template\小区\小区空模板.shp` | P0 | 向导：选实验/观测/田块 → 生成模板 |
| F-PLT-02 | 应用数字小区（模板匹配、属性继承） | `FrmCopyRegion` | P0 | 在新观测中复用已有小区几何并继承属性，**沿用同一小区编码**（跨观测对齐键） |
| F-PLT-03 | **自动标注**（检测小区边界） | `btnZDBZ` → `redbox\scripts\plot_auto_label_shp.py`（真实，YOLO 系，设计稿为 YOLOv11） | P0 | 算法插件 `plot_auto_label`；输入 tif，输出小区多边形；受 O-02 约束 |
| F-PLT-04 | **手动标注 / 编辑**（绘制、修改、捕捉、删除、撤销重做、属性编辑、目标图层） | ArcObjects Editor：开始/停止/保存编辑、勾画、属性等命令 | P0 | OpenLayers Draw/Modify/Snap + 命令栈；05 §5 |
| F-PLT-05 | 小区数据编辑（属性表） | `SZXQGL` 页内"小区数据编辑"按钮 / 属性表 | P0 | AG Grid，与地图选择联动 |
| F-PLT-06 | 小区编码生成 | 现网短码 `320682RGT01F01P001`（设计稿的长码不采用） | P0 | 06 §4.1；决策 D-20 |
| F-PLT-07 | 预览小区图层 / 保存数字小区 | 设计稿 | P0 | 事务保存 |
| F-PLT-08 | 导入/导出小区（shp / gpkg / geojson） | 数据输出、转 shp | P0 | pyogrio |
| F-PLT-09 | CAD 转 Shp | `SZXQGL` 页内按钮 | P2 | 视需求；GDAL 支持 DXF |

### M3 表型数据处理

**数据标准化 / 图像预处理（V2.0 设计稿内）**

| ID | 功能 | 旧实现（状态） | 级别 | 新实现要点 |
|---|---|---|---|---|
| F-PRE-01 | 格式转换 | `FrmRaster2OtherFormat`（267 行，ArcObjects） | P0 | rasterio/GDAL；常见格式 → GeoTIFF/COG |
| F-PRE-02 | 标准统一（批量标准化：投影/分辨率/命名） | `FrmBatchStandard`（305 行，ArcObjects） | P0 | 批量作业，进任务中心 |
| F-PRE-03 | 田块拼接（镶嵌） | `FrmRasterMosaic`（379 行） | P0 | `rasterio.merge` / 重采样策略可选 |
| F-PRE-04 | **小区分割**（按小区多边形批量裁剪影像） | `btnGF` 实际打开的是与"影像裁剪"**同一个窗体 `FrmClipRaster`**，并没有"按小区批量分割"的实现 | P0 | **新增能力，不是移植**：输出 `plots/<observation>/<source_dataset>/<小区码>.tif` 与 `index.json`（D-38）；为逐小区算法提供输入 |
| F-PRE-05 | 辐射校正 | `FrmFSJZ`（**空壳**，33 行） | **界面占位** | 决策 D-21：只做交互界面（`flag: stub`），算法与参数待定；规格见 03 §12 |
| F-PRE-06 | 几何校正（控制点） | `FrmGeoreferencing`（682 行；设计稿标"开发中"） | **界面占位** | 决策 D-21：控制点表等交互界面先行，校正算法后续（后续可用 GDAL warp）；规格见 03 §12 |
| F-PRE-07 | 空间配准 | `BXSJCL.barRegistration_ItemClick`（未细读实现；设计稿截图为控制点表） | **界面占位** | 决策 D-21；与 F-PRE-06 共用控制点组件；规格见 03 §12 |

**通用空间工具（旧 GIS 遗留，设计稿外）**

| ID | 功能 | 旧实现 | 级别 | 新实现要点 |
|---|---|---|---|---|
| F-GIS-01 | 影像裁剪（按范围 / 按掩膜） | `FrmMaskRasterNew`（132 行）、`FrmClipRaster` | P0 | `rasterio.mask`（与 F-PRE-04 共用内核） |
| F-GIS-02 | 投影转换 | `FrmRasterProject` | P0 | `rasterio.warp`；pyproj（含 CGCS2000） |
| F-GIS-03 | 栅格重采样 | `FrmResample` | P0 | |
| F-GIS-04 | 数据合成（波段合成） | `FrmDataSynthetic` | P0 | 多单波段 → 多波段（如 5 波段 RedEdge） |
| F-GIS-05 | 重分类 | `FrmReclassify` | P1 | numpy |
| F-GIS-06 | 要素提取 | `FeatureExtract` | P1 | |
| F-GIS-07 | Excel 转 Shp | `FrmExcelToShp`（459 行） | P1 | 表格按小区码连接到小区几何；也服务观测数据导入 |
| F-GIS-08 | 矢量转栅格 / 栅格转矢量 | `FrmVector2Raster`、`FrmRaster2Vector` | P1 | rasterio.features |
| F-GIS-09 | 缓冲区 | `FrmBufferAnalyst` | P1 | shapely |
| F-GIS-10 | 空间插值 | `FrmInterpolation`（785 行） | P2 | scipy / 视需求 |
| F-GIS-11 | 影像分类 | `FrmImageClassification`（686 行，`RF_classify.py`） | P2 | sklearn |
| F-GIS-12 | 地形校正 | `FrmTerrainCorrected` | P2 | 需 DEM，水稻平地场景价值低 |
| F-GIS-13 | 栅格编辑 | `Mh.RsToolForm.Raster` | P2 | |
| F-GIS-14 | 大气校正 | `FrmAtmosphericCorrect`（**隐藏，19 行空壳**） | 开发中 | 仅 `wip` 入口；将来若做，可与辐射校正（F-PRE-05）合并考虑 |
| F-GIS-15 | 生态区划分析 | `frmProjectMainTest`（20 行测试窗体，**不在设计稿内**） | 开发中（建议删除） | 与水稻表型主线无关，建议向用户确认后直接不迁移 |

### M4 模型管理（V2.0 设计稿有，旧版未装配）

| ID | 功能 | 旧实现 | 级别 | 新实现要点 |
|---|---|---|---|---|
| F-MDL-01 | 算法库（列表、分类、版本、说明、示例） | `RiceRedBoxAlgorithmCatalog`（C# 硬编码） | P0 | 由 manifest 驱动（04 §4）；参数解析各按钮都从这里取 |
| F-MDL-02 | 参数预设（模型调参 → 保存/复用） | 设计稿"参数调整/参数保存" | P1 | 预设存库，运行对话框可选 |
| F-MDL-03 | 模型文件管理（权重导入、校验、版本） | `redbox\models\*` 文件夹 | P1 | 当前已具备 ONNX 自动标注模型库；其他任务类型、训练候选与晋升在 A6 扩展，保留现有形状与哈希校验 |
| F-MDL-04 | 自定义脚本（高级面板：编辑并运行 Python） | WheatTraits 窗体的"高级"面板 | P2 | 人工脚本编辑器仍后置；Agent 原生代码执行是独立的 F-AGT-05/P0，D-45 已确定，不受本条或沙箱前置条件阻塞 |

### M5 参数解析

算法按**算法插件**统一接入，按钮 → 算法 ID 的映射见 04 §6。旧红框 14 算法在台账中为"真实"，但仅脚本级验证。

| ID | 功能（旧按钮） | 旧状态 | 级别 | 算法 ID（建议） |
|---|---|---|---|---|
| F-ANA-01 | 穗数识别 | 真实（红框 `panicle_count`） | P0 | `panicle_count` |
| F-ANA-02 | 茎蘖数识别 | 真实（`tiller_count`） | P0 | `tiller_count` |
| F-ANA-03 | 叶长/叶宽/叶倾角（点云） | 真实（`leaf_length_width_angle`，open3d） | P0 | `leaf_length_width_angle` |
| F-ANA-04 | 病虫害检测：病害等级 / 虫害等级 / 倒伏 | 真实（`disease_level`、`insect_level`、`lodging`） | P0 | 同左；三个按钮 + 一个分组 |
| F-ANA-05 | 叶龄识别 | 真实（`leaf_age`） | P0 | `leaf_age` |
| F-ANA-06 | 叶色分析 | 真实（`leaf_color`，2 波段） | P1 | `leaf_color` |
| F-ANA-07 | 生育期识别 | 真实（`phenology_stage`；设计稿 YOLO 系） | P0 | `phenology_stage` |
| F-ANA-08 | 叶面积指数 LAI | 真实（`lai_raster`，2 波段） | P0 | `lai_raster` |
| F-ANA-09 | 氮素营养分析 | 真实（`lnc_raster`，5 波段 RedEdge） | P0 | `lnc_raster` |
| F-ANA-10 | 氮累积量 LNA | 真实（`lna_raster`） | P0 | `lna_raster` |
| F-ANA-11 | 产量 | 真实（`yield_raster`） | P0 | `yield_raster` |
| F-ANA-12 | 籽粒品质分析 | 真实（`gpc_raster`） | P1 | `gpc_raster` |
| F-ANA-13 | 生物量分析 | 旧窗体 `FrmWheatTraits_LDM` 真实，但脚本是小麦/卫星时代的 | P1 | 待确认可用于水稻 UAV 的脚本（`UAV_rededge_Para _AGB.py` 等） |
| F-ANA-14 | 可拓展参数（波段运算 / 红框算法总入口） | `FrmBandMath`（走闭源 COM `DVC_BandMath`）+ 红框总入口 | P0 | 波段运算用 numpy 表达式自研，替换闭源 COM；总入口并入算法库 |
| F-ANA-15 | **批量解析**（对观测内全部小区 × 选定算法批量执行；实时进度；任务监控；保存/上传结果） | `ucBatchAnalysisForm`（真实数据层 + 半成品交互） | P0 | = 任务中心 + "逐小区批处理"作业类型（04 §3.3） |
| F-ANA-16 | **分区统计**（把算法输出栅格按小区统计 mean/min/max/std 入库） | 旧表 `data_zonaldata`（0 行，未形成流程） | P0 | **主线关键环节**：是"表型筛选"的数据来源；见 06 |
| F-ANA-17 | 品种识别 | 演示（`YZPTCommon`） | 开发中 | O-07 |
| F-ANA-18 | 水分状况分析 | 演示（`FrmWheatTraits_CWC`） | 开发中 | O-07 |
| F-ANA-19 | 蛋白质含量 / 淀粉含量 | 旧窗体存在，**菜单已不显示** | 开发中 | O-07 |
| F-ANA-20 | 冠层叶绿素 CCC | 窗体真实，**菜单未挂出** | P2 | 与 F-ANA-13 同类，需求确认后再加 |
| F-ANA-21 | 数据上传（参数解析页） | 未实现 | 开发中 | O-10 |

### M6 表型筛选

| ID | 功能 | 旧实现（状态） | 级别 | 新实现要点 |
|---|---|---|---|---|
| F-SEL-01 | 相关性分析 | 实际入口是 `FrmRSquareLinear`（栅格 R² 矩阵，导出 csv，真实）；`FrmCorrelationAnalyze` 半成品未启用 | P0 | **以小区级指标表为数据源**（F-ANA-16 的结果），输出相关矩阵热图 + 导出；保留"按栅格"作为次要入口 |
| F-SEL-02 | 回归分析 | `FrmForecast` → `GeoDetectorLibrary.GeoForecast`（真实，样本 shp + 环境因子栅格） | P0 | Python 重写（sklearn / statsmodels），支持样本点 + 因子栅格与小区级指标两种输入 |
| F-SEL-03 | 地理探测器 | `GeoDetectorLibrary.GeoDetector`（库里有，界面入口有限） | P1 | `geodetector` 思路自实现 |
| F-SEL-04 | 生长趋势图 | `FrmArticulture`（Excel→折线/散点/柱状，真实） | P0 | 数据源改为库内多观测时间序列；ECharts；导出 PNG |
| F-SEL-05 | 品种分布图 | `FrmMapSetting`（读预制 `TempData\品种.tif`，**依赖预制数据**） | P0 | **改为按小区属性分类渲染**（真实数据驱动，不再依赖预制 tif） |
| F-SEL-06 | 病虫害分析图 | 同上（`病害.tif`） | P0 | 按小区的病虫害等级分级设色 |
| F-SEL-07 | 叶面卷曲指数 / 叶面积动态曲线 | `FrmYMZS`（半成品：下拉数据未装载） | P1 | 基于 F-ANA-16 时间序列重做 |
| F-SEL-08 | 分析报告（新建 / 查看 / 生成 / 进度） | `ucReportForm`、`ReportTool`、表 `T_REPORT`（真实） | P0 | python-docx/docxtpl，模板在 `resources/templates/report` |
| F-SEL-09 | 数据上传 | 未实现 | 开发中 | O-10 |

### M7 专题制图

| ID | 功能 | 旧实现 | 级别 | 新实现要点 |
|---|---|---|---|---|
| F-MAP-EXP-01 | **专题图输出：导出地图图片 + 简易图框**（标题/图例/比例尺/指北针，PNG/PDF） | `FrmMapExport`、`ExportMapCommand` | P0 | 05 §7 |
| F-MAP-EXP-02 | 专题图制作（版面编辑：拖拽元素、模板） | `PageLayoutControl`（91 个文件涉及）、58 个 `.mxd` 模板 | P2 | 决策 D-08：后置 |
| F-MAP-EXP-03 | 模板管理 | `frmTemplateManage`、表 `T_BIZ_MXDTEMPLATE`（60 条 mxd 模板，**不可复用**） | P2 | 新模板用 JSON 描述 |
| F-MAP-EXP-04 | 打印 | `DataZTZT` | P2 | `webContents.print` |

### M8 数据管理（目录）

| ID | 功能 | 旧实现 | 级别 | 新实现要点 |
|---|---|---|---|---|
| F-DAT-01 | 数据目录树 + 元数据面板 + 缩略图 | `DatatToolUI`、`UCCatalogTree`、`UCMetadata`；表 `data_catalog`、`T_MET_*` | P0 | 按"项目/实验/观测/数据类型"组织，不再用自由目录 |
| F-DAT-02 | 添加 / 批量添加 / 删除 / 编辑数据 | 同上 | P0 | 导入走 F-PRJ-05 |
| F-DAT-03 | 数据检索（时间、关键字） | 数据视图检索栏 | P1 | SQLite FTS 或简单 LIKE |
| F-DAT-04 | 添加 / 删除 / 编辑目录、刷新 | 同上 | P2 | 目录改为受控结构后，自由目录价值下降 |

### M9 通用地图操作（地图文档的工具）

| ID | 功能 | 旧实现 | 级别 |
|---|---|---|---|
| F-GEO-01 | 缩放 / 漫游 / 全图 / 前后视图 / 缩放至 100% / 转到坐标 | `MapToolbarUI` | P0 |
| F-GEO-02 | 图层树（显隐、顺序、缩放至图层、移除、透明度） | TOC 控件、图层右键菜单 | P0 |
| F-GEO-03 | 信息查询（Identify）、选择要素、清除选择 | 同上 | P0 |
| F-GEO-04 | 距离 / 面积量测 | 距离量测 | P0 |
| F-GEO-05 | 影像渲染：波段组合、拉伸、色带、透明 | `ImageStretchTool`、`BandSelectDialog`、`RenderLayerCommand` | P0 |
| F-GEO-06 | 矢量渲染：单一 / 分类 / 分级、标注 | `RenderLayerCommand`、`LabelFeatureLayerCommand` | P0 |
| F-GEO-07 | 属性表 | `SeeSelectLayerAttributeTable` | P0 |
| F-GEO-08 | 影像信息 / 波段选择 | `ImageInfoDialog` | P0 |
| F-GEO-09 | 卷帘 | `SwipeLayerTool` | P1 |
| F-GEO-10 | 鹰眼 | `EagleCommand` | P1 |
| F-GEO-11 | 设置当前窗口投影 / 图层转 shp | `ChangeMapPrjCommand` 等 | P1 |
| F-GEO-12 | 光栅效果 | `RasterEffectTool` | P2 |
| F-GEO-13 | 点云查看（三维，用于叶长叶宽点云结果；three.js，**新增能力**） | 无（旧版只出文本） | P1 |

### M10 系统维护

| ID | 功能 | 旧实现 | 级别 | 新实现要点 |
|---|---|---|---|---|
| ~~F-SYS-01~~ | ~~软件授权~~ | `LicenseValidator`（AES + 机器指纹 + NTP 校时）、`授权工具.exe`；V2.0 设计稿"软件授权" | **不迁移** | 决策 D-33：当前私有自用，不做授权；取代设计稿对授权的要求 |
| ~~F-SYS-11~~ | ~~关于 → 开源许可与第三方声明~~ | 无 | — | 取消：私有项目不考虑许可证（D-33） |
| F-SYS-02 | 关于 | `btnAbout` | P0 | |
| F-SYS-03 | **运行环境设置**（GPU/CUDA 检测、模型目录、工作区默认路径、外观） | 旧"数据库配置/服务器配置" | P0 | **部分实现**：设置 → 运行环境 的处理缓存（自适应自动/手动、内存数据、环境变量覆盖）；其余运行环境设置待后续实现 |
| F-SYS-04 | 帮助文档（用户手册 PDF） | `用户手册.pdf` | P1 | |
| F-SYS-05 | 操作日志 | `log_dataoperation`（0 行）、`Applog.log` | P1 | 应用日志 + 业务审计两层 |
| F-SYS-06 | 数据备份（工作区打包） | `DatabaseBackup` | P1 | 打包 `yzpt.db` + 结果为 zip |
| F-SYS-07 | 在线帮助 / 问题反馈 | 打开 `http://yzpt.snfarming.com/page/*.html` | P2 | 仅链接，视是否仍在线 |
| F-SYS-08 | 软件更新 | 设计稿列出 | P2 | `electron-updater`，支持离线包 |
| F-SYS-09 | 语言切换 | `Language` 窗体 | 不迁移（v1） | 仅 zh-CN；文案已走 i18n，将来可加 |
| F-SYS-10 | 数据库配置 / 服务器配置 | `DBConfig`、`ServiceConfig` | 不迁移 | 被 F-SYS-03 取代 |

## 4. 明确不迁移的内容

| 内容 | 原因 |
|---|---|
| 小麦时代页面：麦田、光谱指数、长势监测、作业处方、生产力预测、农情报告、施肥决策与模型管理、空间分析、`YZPT.Menu.XMGL` | 在 `frmMain` 中已被注释；与水稻育种主线无关 |
| 高港定制版 `CSJXGaoGang` / `BXSXGaoGang` | 另一套业务文案，当前主程序未启用 |
| `wheat_traits` 下卫星/小麦脚本（`Gaofen_*`、`S2_*`、`Hspec_ZY1_*`、`Landsat_*`、`UAV_Hspec_*` 等数十个） | 小麦遥感监测时代遗产；仅在需求确认后个别挖回（如 F-ANA-13） |
| 三维球（Globe/Scene）、Oracle/MySQL/Access/DDTek 数据访问、`SharpKml`（KML） | 单机场景无用；KML 导出如需要作为 P2 |
| 闭源 COM：`DVCom`、`DVBusinessCom`、`DVGeoProcess` 等 | 仅 `FrmBandMath` 一处用到，用 numpy 替换 |
| 旧版 `.mxd` / `.lyr` / `Styles\*.style` | ArcGIS 私有格式，样式改用 JSON（05 §6） |
| 软件授权：注册码、机器指纹、`授权工具.exe`、`Registion/LL.Register` | 私有自用，不做授权（D-33） |
| 旧版随包的闭源/商业组件：DevExpress、Aspose、ArcGIS Engine 运行时、`DDTek`、`DVCom*` 等 | 不带入新仓库；新栈不需要 |
| `yzptweb` 静态原型 | D-01 不做 Web 端；仅可借鉴 ECharts 图表样式 |

## 5. 分阶段验收与原有完整业务范围

首个 Agent 交付是 A2+A3：用户在主工作区描述任务，Harness 调用已有预处理能力，实际 Job 完成并登记产物；过程可以取消、重连、切换 Classic 并保留人工编辑。A4 再完成 RGB 正射影像、已保存小区、植被掩膜、覆盖度/ExG、逐小区指标与地图证据的科学闭环，规则见 08 §3。不能把“先迁完全部算法”设为 Agent 的前置任务。

下面保留原有完整业务覆盖目标，供 A5 之后逐项验收，不是 A0–A4 的交付门槛，也不是 LLM 必须照走的固定工作流：

1. 新建项目（工作区）→ 新建实验 → 新建观测，填写传感器参数。
2. 导入一景 UAV 正射影像（GB 级）→ 自动转 COG → 地图流畅显示。
3. 新建数字小区模板 → **自动标注**生成小区 → 手动修正 → 保存，生成小区码。
4. 小区分割 → 运行 ≥ 5 个参数解析算法（建议：LAI、氮素营养、产量、穗数、生育期），任务中心可见进度，可取消，GPU 在用。
5. 分区统计入库 → 相关性分析 / 回归分析 / 生长趋势图 / 品种分布图。
6. 生成分析报告（docx）→ 导出专题地图图片。

## 6. 待用户确认的范围问题

- 生态区划分析（F-GIS-15）：建议直接不迁移，是否同意？
- 生物量分析（F-ANA-13）、冠层叶绿素（F-ANA-20）：水稻是否需要，用哪套脚本？
- 通用空间工具里的 P1/P2 项，是否有用户明确需要的？没有则按此优先级推迟。

## 7. Agent 主导平台新增范围（2026-11-16，完成状态见文首）

| ID | 能力 | 级别 / 阶段 | 可验收结果 |
|---|---|---|---|
| F-AGT-01 | Pydantic AI Harness 与模型配置 | P0 · A0/A2 | 单一 Python Agent 主控；可配置 provider/model/base URL/凭据引用；模型缺失时 Classic 可用 |
| F-AGT-02 | 共享领域能力 | P0 · A1 | GUI、Agent、MCP 调用同一类型化服务；能力发现只返回真实可用项与输入约束 |
| F-AGT-03 | Skills | P0 · A2 | 按需发现、加载领域指南与资源，记录来源、版本和哈希；不把 Skill 写成强制业务 DAG |
| F-AGT-04 | 按需 Sub Agents | P0 · A2 | 独立子上下文、父子关联、任务预算与取消传播；按任务需要委派，不固定多人角色流水线 |
| F-AGT-05 | 原生代码执行 | P0 · A0/A2 | 受管 Python/PowerShell 与原生子进程；日志、超时、取消、工作目录和结果登记；不引入代码沙箱 |
| F-AGT-06 | Session / Run 持久与恢复 | P0 · A1/A2 | 消息、事件、工具副作用与 Job 关联可追溯；中断后对账，续跑不重复提交 |
| F-AGT-07 | Agent / Classic 工作台 | P0 · A3 | Agent 主导任务与证据工作区；完整 Classic；共享选择、草稿与撤销，切换不重跑且后台完成不抢焦点 |
| F-AGT-08 | MCP client / server | P0 · A2 | 接入已配置 MCP 服务，并向其他 Agent 暴露领域能力；同一契约、稳定资源引用和任务查询 |
| F-AGT-09 | Recipe 与复现 | P0 · A4 | 保存已验证的输入、方法、参数、算法/模型版本与结果关系；支持重放，不成为固定推理框架 |
| F-AGT-10 | 运行观测与评估 | P0 · A2 起持续 | 用量、耗时、工具事实、失败原因、任务质量与恢复场景有真实证据 |
| F-ANA-22 | RGB 覆盖度 / ExG | P0 · A4 | 有效像元口径明确；掩膜、逐小区统计、QC、数据表和地图联动，缺失值不冒充零 |
| F-ANA-23 | DSM 冠层高度 | P1 · A5 | 验证地面参考、垂直基准、空间配准与单位；条件不足时报告缺失，不能把 DSM 高程直接叫株高 |
| F-TRN-01 | 训练数据快照 | P0 · A6 | 影像、标注、处理参数和分组划分可追溯，缓存清理不破坏训练输入 |
| F-TRN-02 | 原生训练 Job | P0 · A6 | 使用实际可用训练器；GPU 调度、日志、checkpoint、取消和退出完整；不依赖守护进程派生不受支持的 worker |
| F-TRN-03 | 独立评估 | P0 · A6 | 按试验/小区/日期等适合泛化目标的分组划分，避免同源切片泄漏；报告指标和失败样例 |
| F-TRN-04 | 候选模型与晋升 | P0 · A6 | 候选登记、兼容性/推理回归、适用范围和切换默认版本分开；保留回退版本 |

新功能细则见 [13-agent-harness.md](13-agent-harness.md)、[14-agent-workbench.md](14-agent-workbench.md) 和 [15-agent-implementation-guide.md](15-agent-implementation-guide.md)。本表不把尚未实现的能力加入可执行工具注册表。


