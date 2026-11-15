# M1–M3 实现与验证记录

日期：2026-11-10；版本：0.1.0。本次补充真实影像、真实模型与桌面交互验收，并按 D-23 调整业务流程。

## 本轮结果

| 阶段 | 已实现与验证 | 边界 |
|---|---|---|
| M1 骨架 | Electron 安全壳、Ribbon/命令/主题/停靠、FastAPI 随机端口与 Bearer、SSE 作业、SQLite/WAL/Alembic、取消/退出清理、后端崩溃恢复；桌面新建到整应用重开通过 | M0 的 100 次启停、M7 安装器及干净机器仍单独验收 |
| M2 数据与地图 | 真实 1,044,801,286 字节五波段影像后台转 COG、统计、缩略图和切片；真实桌面完整视窗、平移与内存实测；图层渲染与属性表通过 | 该影像为十进制 1.045 GB，未冒称满足 M0 的 2 GB+ 样本要求 |
| M3 数字小区 | 旧项目真实 RGB 航拍与原始 ONNX 权重运行 CUDA/CPU 标注；旧解码器对照；待确认图层；旋转矩形、顶点拖动、撤销/重做、短码、保存重载和 GPKG 导出通过 | CPU/GPU 及新旧算法一致性不等于农业准确率，仍需人工真值 |

没有修改或构建旧 `CODE/`，没有 Vue 重构建。真实输入、空间结果、模型、剖析及截图只保存在忽略目录；没有初始化 Git、SVN 提交或发布。

## 流程重构

- **四层上下文**：项目是工作区；实验承载试验设计；观测是一次采集；图层归属观测。项目树显示层级标签，当前观测下直接显示图层，面包屑同步到图层。切换实验会清空旧观测的图层、田块、选中项和编辑历史，避免混用。
- **默认自动编码**：项目 PRJ01、实验 T01、观测 R01、田块 F01 在后端锁内分配；删除的编码仍保留。支持高级参数自定义编码；不反向解析小区码，也不改变既有小区编码。
- **减少创建步骤**：选择项目目录带入名称；观测预填日期名称，沿用当前实验、前次传感器和位置。常用项默认展开，编码、试验细节及 JSON 覆盖参数折叠。首次并入/保存小区自动创建田块。
- **编辑连续性**：数字小区页直接提供选择要素；绘制后自动选中新小区，可继续修改。旋转矩形按起点、方向、宽度三点绘制，有即时轮廓、阶段标签与 Esc 取消；使用真正的线草图完成后转换为 Polygon，避免旧实现中几何类型冲突。
- **模型选择**：原生文件选择后自动计算 SHA-256；来源、许可、设备与参数随作业记录。公开许可未确认的旧模型使用“本地私有验证”，不默认冒称 AGPL。
- **资源管理**：CUDA 能力检测放到短进程，API 不常驻 CUDA DLL；只有推理子进程加载运行库。图层显隐/透明/顺序复用现有瓦片源，删除或换渲染参数时释放旧资源，单层缓存预算为 128 个瓦片。

## 真实数据与模型

真实文件来自用户已有旧版配套演示数据，原件只读。工作区使用新导入的 COG。

| 输入 | 规格 | 实测 |
|---|---|---|
| RGB 航拍 | 754,826,714 字节；15230×24584；RGBA uint8；EPSG:4326 | COG 导入 47.62 秒；后台任务、进度可见 |
| 多光谱影像 | 1,044,801,286 字节；10285×6892；5 波段 uint16；EPSG:4326 | COG 导入 16.37 秒；后台任务、进度可见 |
| 旧小区模型 | 原始 ONNX，248,530,349 字节；NCHW 1×3×960×960；检测头与掩膜头 | 与旧配置同用置信度 0.45、NMS 0.25；原始权重不复制进源码 |

自动标注支持整景和重叠分块。整景用有界缩略读取恢复原生坐标，避免整幅 GB 影像进入推理内存。修复原型掩膜裁剪顺序和经纬度小面积多边形的 IoU 去重；坐标还原使用实际整数 letterbox 偏移，消除旧实现奇数填充的半像素偏移。

| 自动标注验证 | 结果 |
|---|---|
| GPU/CPU 有效小区 | 均为 28 个；几何有效、原生 CRS 保留 |
| GPU 实际执行 | ORT 剖析记录 479 个 CUDAExecutionProvider 节点事件 |
| CPU 实际执行 | 551 个 CPUExecutionProvider 节点事件 |
| GPU/CPU 对应几何 IoU | 最小 0.99369，中位 1.0，平均 0.999775 |
| 含模型加载、进程启动和后处理的单次总耗时 | GPU 6.54 秒，CPU 6.50 秒；此单次冷作业没有总耗时加速，不把节点上 GPU 等同于整作业提速 |
| 与原始旧解码器对照 | 同一真实 COG 缩略输入；均为 28 个；最小 IoU 0.96003，中位 0.98360，平均 0.97970；差异包含整数填充坐标还原修正 |
| 保存与交换 | 28 个唯一短码；GPKG 110,592 字节；关闭项目重开后几何、属性、CRS 和 revision 一致 |

旧解码器仅在私有验收工具中只读执行其类，避开 CLI 写文件与旧 venv；原始类和输入 RGB 张量的哈希、旧结果、新结果及剖析均已固化到私有验收目录。没有人工标注真值，因此不报告召回率、精确率或农业准确率。

## CUDA 与许可边界

本机 RTX 3060 12 GB、驱动 610.88。当前 ORT 1.31.1 需要 CUDA 13，系统旧 Toolkit 11.3 无法提供对应 DLL。按用户本轮要求，安装独立 NVIDIA 可选运行库至 `%LOCALAPPDATA%/YZPT/runtime/cuda-13`，不改系统 Toolkit、全局 PATH 或旧 venv。每个推理 spawn 子进程保留 DLL 搜索目录句柄，避免 cuDNN 延迟加载失败；CUDA 不可用时明确显示 CPU 回退。

`resources/tools/setup_cuda.py` 固定官方包版本，运行时目录保留原许可与来源、版本、wheel SHA-256 清单。六个 NVIDIA 运行库不属于 AGPL 源码依赖，也不随源码分发。381 项开源依赖扫描仍单独通过。

## 桌面性能与取消实测

以下为同机最新回归，使用真实 1.045 GB COG。清除 Chromium HTTP 缓存，并重新创建页面瓦片源；没有清除操作系统文件缓存。计时包含图层显隐的 API 往返，以 OpenLayers 完整视窗 `rendercomplete` 为终点。帧率只统计鼠标平移过程的 92 个 rAF 帧。

| 项目 | 结果 | 验收 |
|---|---|---|
| 首个瓦片响应 | 206.77 ms | 真实 HTTP 200 |
| 完整视窗 | 547.40 ms | ≤1.5 s，通过 |
| 平移平均帧率 | 32.55 FPS | ≥30 FPS，通过 |
| 完成浏览、编辑、真实标注预览后的空闲内存 | 710.71 MiB | Electron 主进程+渲染进程+后端工作集；不含 GPU/Utility 与算法子进程，≤800 MiB，通过 |
| 连续交互内存问题 | 原约 904 MiB；分离 CUDA 探测、复用及释放图层后约 698–711 MiB | 实测修复；未使用强制 GC 或裁剪工作集来制造数据 |
| 20 个真实瓦片请求 | P50 66.30 ms，P95 97.66 ms，最大 100.00 ms | 多级缩放、中文工作区 |
| 真实 GPU 任务取消 | 0.79 秒；子进程已退出，状态 cancelled，无部分结果入库 | 通过 |
| 取消前/峰值/取消后显存 | 3445 / 5632 / 3469 MiB | WDDM 整卡计数，含桌面其他进程；回到基线+24 MiB |

桌面场景对首屏、帧率和空闲内存已加入实际预算断言。以上不是长期稳定性测试，也不替代 2 GB+ 影像或其他硬件验收。

## 验证入口与证据

| 命令 | 覆盖 |
|---|---|
| `pnpm typecheck` / `pnpm test` | strict TS、命令条件、历史、Ribbon、Vue 模板、主题对比度、旋转矩形几何；27 项前端测试 |
| `pnpm backend:test` | 安全/路径/CRUD/继承/并发分配编码/几何事务/短码/COG/三种矢量格式/取消/ONNX 协议与经纬度去重；36 项测试 |
| `pnpm test:e2e` | 两个真实 Electron 场景：隔离生成输入的完整流程与恢复；私有真实影像的浏览、旋转矩形、顶点修改、撤销重做、保存重载、层级切换、真实模型文件选择与待确认图层 |
| `pnpm lint` | ESLint、ruff、密钥/非 LFS 大文件守卫（许可证检查已按 D-33 移除） |
| `resources/tools/accept_real.py` | 真实数据导入、CUDA/CPU 标注、剖析、几何一致性、唯一编码、GPKG、关闭重开 |
| `resources/tools/accept_legacy.py` | 相同真实输入的新旧算法对照；旧类/输入张量哈希、私有旧结果固化 |
| `resources/tools/accept_runtime.py` | 真实瓦片响应与真实模型 GPU 取消、进程退出和显存释放 |

执行真实输入验收前先用 `probe_real_inputs.py <模型路径> <旧版数据目录>` 建立本机私有输入清单；之后顺序运行 `accept_real.py`、`accept_legacy.py`、`accept_runtime.py`、`pnpm test:e2e`。这些工具会写入 `artifacts/real-acceptance` 中由工具创建的验收工作区，勿指向用户生产项目。没有私有输入清单时，普通自动测试仍可运行，真实桌面场景跳过。

私有证据：`artifacts/real-acceptance/report.json`、`desktop-metrics.json`、`process-memory.json`、`legacy-predictions.geojson`、`predictions-*.geojson`、`profiles/`、`auto-review.png`、`rotated-preview.png`、`desktop-real.png`。基础布局截图仍在 `artifacts/desktop-1366-light.png`、`desktop-1920-light.png`、`desktop-dark.png`。

## 后续专项

- 人工标注真值及农业精度；模型与训练数据的公开权属确认。
- M0 严格 2 GB+ 样本、100 次启停、冷启动与完整资源预算专项；当前 GB 样本实测不能替代不同硬件和长期压力测试。
- M7 安装器、干净 Win10/11、人工系统 Snap/拖入、多屏 DPI 回归。

M4–M8 功能不计入本次 M1–M3 交付。

## 0.2.0 交互重构（2026-11-15）

依据 [11-ux-redesign.md](11-ux-redesign.md)（D-26 – D-30）重写渲染进程界面层；数据模型、编码规则、作业系统与算法不变。

| 变化 | 实现 |
|---|---|
| 起点 | 未打开项目时显示起始页（新建 / 打开 / 最近项目）；打开项目恢复上次观测与视图 |
| 工作台 | 资源管理器（试验 ▸ 按日期排序的观测 ▸ 图层）+ dockview 文档区 + 检查器；侧栏可调宽、可收起并记入设置 |
| 试验概览 | 指标卡、观测时间轴、带缩略图与数据完备度的观测卡片、试验设计就地编辑 |
| 新建观测 | 一个对话框完成日期/传感器/名称/影像；同试验已有小区时默认沿用（F-PLT-02）；导入完成自动成为当前图层 |
| 网格小区 | 影像上三点框定 → 检查器设行列/行距/列距/编号（行优先、蛇形）/田块 → 实时预览并显示单个小区尺寸 → 生成（可撤销，带 `row`/`col`）；框定后可拖动整体位置 |
| 自动标注 | 模型首次添加后记入设置（SHA-256、来源、许可）；候选在检查器审阅：置信度直方图 + 阈值，低于阈值的候选淡化，一键并入/放弃 |
| 图层与小区 | 栅格：真彩色/假彩色/单波段预设、波段、拉伸、色带、不透明度即时生效，元数据与分波段统计；小区：单一/分类/分级样式、图例、标注随比例尺显隐 |
| Ribbon | 选项卡改为 开始 / 数字小区 / 视图 + 上下文"影像"；大按钮与带名称的横排按钮三行堆叠，按优先级降级为下拉；不使用仅图标按钮（D-31）；下拉菜单浮于文档区之上 |
| 模型库 | 自动标注改为插件式模型库（D-32）：添加模型 = 校验 YOLO 分割 ONNX 后装入用户模型库，显示结构/输入/类别/sha256/来源/许可，默认阈值取自模型；旧版 YOLO11x-seg 小区模型已装入本机用户模型库（私有验证，不入库不分发） |
| 右键菜单 | 实验/观测行与概览卡片、图层行、小区图层、候选小区、地图上的小区与空白处、属性表与数据目录行；与 Ribbon 共用命令注册表，键盘可上下选择、Esc 关闭 |
| 删除 | 实验/观测级联软删除，确认框给出所含观测/小区/数据数量 |
| 视觉 | 新 token（浅/深），Element Plus/AG Grid/dockview 统一映射；地图小区默认琥珀色描边，选中青色 |

后端增量：`GET /observation-stats`、`GET /{experiments|observations}/{id}/delete-preview`、`DELETE …?cascade=true`、设置 `preferences`。API 进程限制 GDAL 块缓存（384 MB，作业子进程恢复默认）；地图栅格层按影像范围设置最小缩放级，不再在影像只有几个像素大时读取 GB 级影像的低分辨率瓦片——该路径曾使 API 进程常驻内存升至约 4 GB，修复后真实数据全流程中保持约 150 MB。

验证（同机）：`pnpm typecheck`、`pnpm test`（56 项，新增网格几何、Ribbon 降级、命令注册）、`pnpm lint`、`pnpm backend:test`（38 项，新增统计与级联删除、偏好设置）、`pnpm licenses:check`（381 项）均通过。`pnpm test:e2e` 两个场景通过：合成影像全流程（起始页 → 项目 → 实验 → 带影像的观测 → 网格 12 个小区 → 属性编辑撤销重做 → 保存 → 第二次观测沿用小区 → 主题 → 后端崩溃恢复 → 重开）；私有真实影像（首屏 ≤1.5 s、平移 ≥30 FPS、空闲内存 <800 MiB 断言、旋转矩形、顶点修改、保存重载、真实 ONNX 自动标注 28 个候选进入审阅）。截图：`artifacts/desktop-start.png`、`desktop-imagery.png`、`desktop-grid.png`、`desktop-overview.png`、`desktop-1366-light.png`、`desktop-1920-light.png`、`desktop-dark.png`。

未覆盖：人工 Snap/多屏 DPI 回归；网格小区一次框定一个矩形区块（多区块需多次框定）；田间种植表（品种/重复按行列批量导入）尚未实现，暂用属性表批量赋值。


## M4 预处理（0.3.0）

日期：2026-11-15。依据 [12-m4-preprocessing.md](12-m4-preprocessing.md)（D-34–D-41）。

| 功能 | 实现 |
|---|---|
| F-PRE-01 格式转换 | 工作区栅格或原生选择的外部文件；GeoTIFF、COG、ERDAS IMG、ENVI、PNG、JPEG；高位深影像窗口化拉伸到 8 位；外部文件及 GDAL sidecar 在成功时发布；可同时转 COG 加入观测 |
| F-PRE-02 标准统一 | 批量 CRS、分辨率、重采样、数据类型、NoData、命名模板；逐项失败隔离与参数范围校验 |
| F-PRE-03 田块拼接 | 不同 CRS 对齐到首幅 CRS；最高/最低/首幅/自定义分辨率；first/last/min/max 重叠策略；按块读写 |
| F-PRE-04 小区分割 | 已保存的小区全部/选中；米制正负缓冲、几何重投影、外部 NoData；分块 deflate GeoTIFF；`plots/<observation>/<source>/`、`index.json` 与 `meta.items`；同源重做替换；`plot_crops()` 与 `GET /plot-crops` 供后续算法读取 |
| F-GIS-01..04 | 地图 bbox、已保存小区/田块、矢量数据集或外部掩膜裁剪；投影转换、重采样；按输入及波段列表顺序合成，异网格对齐到首幅，保留波段描述，可选传感器配置 |
| F-PRE-05..07 / F-GIS-14 | 三种非模态校正草稿窗口；控制点增删改/清空/地图取点/CSV/撤销重做；`draft` 键 `tool:<id>:<observation_id>`；校正执行禁用，无执行 API；大气校正仅 `wip` |
| 共用界面与作业 | 数据处理 Ribbon；声明式工具表单、数据集缩略图/CRS、EPSG 搜索与中心推荐、分辨率/重采样/可排序波段控件；一个批处理一个 `preprocess` 作业，`items[]` 显示失败项；事务登记多个产出、文件发布失败回滚、取消清理暂存；首个栅格自动选中，其余默认隐藏；检查器小区影像数、数据目录来源 |

后端 API 类型通过 `pnpm api:generate` 重新生成；没有手改 `schema.d.ts`，没有运行 Vue 构建，没有提交或推送，也没有修改旧 `CODE/`。

首次交付验证（本机，未构建 Vue 应用；复核结果见后文）：

| 命令 | 实测结果 |
|---|---|
| `pnpm typecheck` | 通过，退出码 0 |
| `pnpm test` | 5 个测试文件，66 项通过，2.16 秒 |
| `pnpm lint` | 通过；ESLint、ruff、源码守卫 0 问题 |
| `pnpm backend:test` | 66 项通过，95.92 秒；115 条依赖/既有 API 弃用告警，无失败 |
| `pnpm test:e2e` | 2 个场景通过，1.3 分钟；合成全流程含 M4 40.3 秒，私有真实影像回归 35.6 秒 |
| `pnpm api:generate` | 通过，OpenAPI 与 TS 类型由命令生成 |
| `git diff --check` | 通过；仅有 Windows CRLF 规范化提示 |

新增测试覆盖：八种工具、六种外部格式、中文/空格路径、uint16 多波段、不同 CRS、分块 COG/overview、像元及波段描述、负缓冲/掩膜、索引一致与重复替换、逐项部分失败/全部失败、多个产物、排队与运行取消、外部文件发布取消及同名冲突保留原件。桌面覆盖小区分割数量、重采样自动选中、框选范围/Esc、控制点取点/撤销重做/禁用执行/草稿重开。证据：忽略目录 `artifacts/m4-progress.md`、`artifacts/desktop-m4-correction.png` 与 Playwright 报告。

边界与偏差：

- 现有田块实体没有独立边界；田块掩膜采用该田块已保存小区的几何并集。建议后续定义田块边界的采集/编辑流程；需要独立边界时可先选择外部矢量掩膜。

- JPEG 不能存储 alpha，四波段影像导出为 RGB；PNG 保留四波段。非 1/3/4 波段的外部图片导出取首三个波段（不足三波段取首波段），再按有界样本 min/max 拉伸到 8 位。建议保留格式能力限制，后续如需任意通道映射可扩展转换表单。
- 共享 COG 块大小由 512 调为 256，以让小尺寸产物仍分块并生成 overview；处理窗口保持至多 512×512。极小影像可能无需 overview。
- 外部转换遇到同名现有文件会失败并回滚本作业新发布文件，保留原件。没有增加覆盖现有文件的授权流程。
- 真实 1.045 GB 影像专项已在主管复核第 1 轮执行，结果见下；第 2 轮固定缓存的历史结果保留；第 4 轮按用户要求改为自适应/手动，最新阈值为实际缓存预算 + 1024 MiB，见后文。人工 Snap/多屏 DPI 验收仍未执行。


M4 文件清单（不含主管已提供的 00 决策登记与 12 需求规格）：

| 分组 | 新增 / 修改 |
|---|---|
| 后端 | 新增 `app/preprocess/{__init__,kernel,tools,plot_crops,crs}.py`；修改 `app/{api,gis,jobs,plots,schemas}.py`、`pyproject.toml`、`uv.lock` |
| 前端 | 新增 `app/{tools,controlPoints}.ts`、`dialogs/{ToolWindow,ToolFrame,CorrectionWindow}.vue`、`dialogs/controls/{DatasetPicker,CrsPicker,BandList}.vue`；修改 `app/{commands,i18n}.ts`、`ribbon/manifest.ts`、`stores/workbench.ts`、`map/MapView.vue`、`dialogs/Dialogs.vue`、`documents/{TaskCenter,DataGrid}.vue`、`explorer/ExplorerPanel.vue`、`inspector/ObservationInspector.vue`、`electron/main/index.ts` |
| 生成文件 | `resources/openapi.json`、`apps/desktop/src/api/schema.d.ts` |
| 测试 | 新增 `backend/tests/test_preprocess.py`、`apps/desktop/tests/unit/preprocess.test.ts`；修改 `backend/tests/test_fields_state.py`、`apps/desktop/tests/e2e/desktop.spec.ts` |
| 文档 / 版本 | `README.md`、`docs/{01-scope,06-data-model,10-m1-m3-delivery}.md`、根与桌面 `package.json`；进度日志 `artifacts/m4-progress.md`（git-ignored） |


### 主管复核第 1–2 轮（历史；缓存方案已由第 4 轮替换）

分辨率安全修复：`kernel.raster_tool` 先计算无指定分辨率的原生等效目标网格，拒绝细于原生 1/4 的请求（`目标分辨率过细 / resolution_too_fine`），拼接以所有输入重投影后的最细分辨率为基准；输出超过 2^32 像元在创建文件前拒绝（`输出影像过大 / output_too_large`）。

新增 `GET /crs/resolution?dataset_id=&crs=`，返回 `{resolution, unit, geographic}`，单位来自 pyproj 轴定义。前端更换首个输入或目标 CRS 后获取并重置分辨率，加载时禁用运行，忽略过期响应；用实际单位显示 ° / m / 其他单位，删除 EPSG 正则判断。地理 CRS 默认优先推荐的 CGCS2000 三度高斯，其次 UTM；投影 CRS 保持原值。API 类型已重新生成。

真实专项脚本：`uv run --project backend python resources/tools/accept_m4.py`（`PYTHONUTF8=1`）。`psutil 7.2.2` 仅作为开发依赖通过 uv 添加。脚本仅在 `artifacts/real-acceptance` 写入，使用独立工作区及已导入 COG 的硬链接（读取模式）；没有改动原始影像。第 1 轮保留默认缓存，第 2 轮按主管决策 D-41 在 worker 代码中设置 512 MB；没有用 shell GDAL_CACHEMAX、改变采样口径或改线程数来调整测量。用 psutil 每 20 ms 采样 worker 的绝对 RSS，并取 Windows `peak_wset` 与采样峰值的较大值，不减基线。墙钟包含提交、spawn、处理、发布和清理；输出大小为主 COG 或裁片目录（含 index.json），不含缩略图/临时文件。阈值预先设为 1.5 GiB = 1,610,612,736 字节。

输入为真实 1,044,801,286 字节原始多光谱影像对应的已导入 10285×6892、5 波段 uint16 COG，以及真实 15230×24584 RGBA COG。小区采用已留存原始 GPU 自动标注的全部 28 个结果，未按运行结果筛选；先保存到本轮独立验收观测，再执行小区分割。单波段 B1/B5 先分别通过后端作业提取为 COG，再用两个单波段 COG 合成。

本轮验证了缓存假设：物理内存 68,439,576,576 字节，GDAL 默认块缓存为 3,421,978,828 字节（5%），旧 worker 会移除 API 的 384 MB（402,653,184 字节）上限。多光谱 COG 的 IMAGE_STRUCTURE 为 `LAYOUT=COG, COMPRESSION=DEFLATE, INTERLEAVE=PIXEL`，其像素块包含全部五个波段，单波段读取仍需解压该块。D-41 四种 IO 作业的新进程有效缓存均为 536,870,912 字节；auto_label 原行为保留。前后采样口径、输入与内容检查相同。

以下用第 2 轮 512 MB 复测替换原验收值，同时保留第 1 轮对照：

| 作业 | 原默认缓存：秒 / 峰值 MiB | D-41：秒 / 峰值 MiB | D-41 峰值（字节） | 主产物（字节） | 结果 |
|---|---:|---:|---:|---:|---|
| 多光谱 → EPSG:4549 | 43.080 / 1623.734 | 50.236 / 738.754 | 774,639,616 | 759,372,677 | 空间/像元/内存均通过 |
| RGB 28 小区分割 | 20.334 / 622.781 | 23.663 / 621.941 | 652,152,832 | 170,274,602 | 空间/像元/内存均通过 |
| 多光谱 B1 提取 | 14.994 / 1667.477 | 16.312 / 687.730 | 721,137,664 | 146,892,559 | 空间/像元/内存均通过 |
| 多光谱 B5 提取 | 14.953 / 1667.031 | 17.264 / 686.965 | 720,334,848 | 149,325,401 | 空间/像元/内存均通过 |
| B1 + B5 合成 | 19.730 / 760.617 | 23.960 / 709.906 | 744,390,656 | 302,230,537 | 空间/像元/内存均通过 |

空间与内容核查：

- 重投影为 EPSG:4549，10334×6965、5 波段；输出 COG 的 CRS、transform、尺寸与独立 `calculate_default_transform` 结果一致，COG 布局/分块/overview 有效。将输出外包矩形变回源 CRS 后，四侧差值为 `[-1.032403581291419e-5, -1.3154137505466679e-5, 1.0439532573514043e-5, 1.310852442770738e-5]` 度，约 `[-48.7883, -73.1635, 49.3341, 72.9098]` 个源像元；这是投影后轴对齐外包矩形的回转扩张，**不宣称亚像元范围一致**。预先使用“对应源范围 5% + 两个源像元”检查外包范围，结果通过；精确输出网格另外逐项核对通过。
- 28 个裁片为 D-38 规定的分块 deflate GeoTIFF，不把它们冒称为 COG；每个均有地理参考，`index.json` 与登记项一致。逐块用独立 Shapely 点面判断检查全部 66,040,271 个有效像元中心，越界像元 0；数值容差为 1e-6 个源像元，源像元抽检不一致 0。
- 两个单波段提取产物及最终两波段产物均为有效 COG；合成网格与源影像一致，波段描述与 B1/B5 一致。逐块比较全部 141,768,440 个波段值，不一致 0。
- 两个原始已导入 COG 的 SHA256 前后完全一致。

**第 2 轮专项命令退出码 0，所有作业通过**。最高峰值为重投影的 774,639,616 字节（738.754 MiB），低于 1.5 GiB；B1/B5 峰值分别为 721,137,664 / 720,334,848 字节。第 1 轮对应的 1,702,608,896 / 1,748,475,904 / 1,748,008,960 字节超限记录保留于原报告。显式块缓存预算使整景读取峰值降低约 55%–59%，小窗裁片峰值变化很小，测量支持未限制的块缓存是主要原因；本轮无需触发“仍超限时按阶段追踪分配”的分支。

首轮还保留了一次使用当前保存的全部 49 个小区的报告：28 项成功、21 项因与 RGB 无重叠失败，整体作业按部分成功返回；验收因输入集合不全覆盖而失败。没有静默过滤这些小区，随后明确改用需求允许的原始 28 个自动标注结果。首轮重投影/B1/B5 峰值分别为 1,704,132,608 / 1,747,668,992 / 1,747,693,568 字节，同样超限。

其他已记录限制：按主管要求，本轮不修改无 nodata 的拼接语义：对齐 VRT 使用 nodata=0，真实零像元可能在重叠合并时被掩蔽。真实 RGB 处理中还出现 `NodataShadowWarning`（nodata 覆盖 alpha 掩膜）；本轮记录而未改变该行为。

私有证据：512 MB 复测 `artifacts/real-acceptance/m4/20261115T144407263469Z/report.json`、`artifacts/real-acceptance/m4-report.json`、`artifacts/real-acceptance/m4-review2-console.log`；默认缓存对照 `artifacts/real-acceptance/m4/20261115T142807857486Z/report.json`；首轮 `artifacts/real-acceptance/m4/20261115T142307421128Z/report.json`。报告含 worker PID/采样数量/采样 RSS/Windows 峰值、全部产物空间信息、每个小区核查和失败项。

第 1 轮完整回归：`pnpm typecheck` 通过；`pnpm test` 67 项/5 个文件通过（2.76 秒）；`pnpm lint` 通过；`pnpm backend:test` 73 项通过（98.99 秒、125 条弃用告警）；`pnpm api:generate` 通过。`pnpm test:e2e` 2 个场景通过（1.2 分钟；合成 M4 流程 36.7 秒，私有真实影像回归 35.0 秒），新增 EPSG:4269 单位切换/分辨率重置检查。

本轮文件：后端 `app/preprocess/kernel.py`、`app/api.py`、`app/schemas.py`、`tests/test_preprocess.py`、`pyproject.toml`、`uv.lock`；前端新增 `src/app/crs.ts`，修改 `src/dialogs/ToolWindow.vue`、`src/dialogs/controls/CrsPicker.vue`、`tests/unit/preprocess.test.ts`、`tests/e2e/desktop.spec.ts`；生成 `resources/openapi.json` 与 `src/api/schema.d.ts`；新增 `resources/tools/accept_m4.py`；更新本文与 `artifacts/m4-progress.md`。


### 第 2 轮固定 512 MB 导入回归与验证（历史）

- `jobs.configure_worker_environment` 在 worker 入口首先执行：`import / vector_import / vector_export / preprocess` 使用 `GDAL_CACHEMAX=512`，可由 `YZPT_JOB_GDAL_CACHE` 覆盖；API 384 MB 不变，auto_label 仍移除继承的 API 专用上限。新增 9 项测试，含新进程实测缓存字节数及所有作业类型、覆盖值、auto_label 原行为。
- `resources/tools/accept_real.py --import-only` 强制在新的私有工作区重新导入原始 1,044,801,286 字节多光谱文件，不复用已有产物、不运行模型；记录 wall time、worker 绝对峰值、原件 size/mtime、COG 元数据及相对历史 M2 基线的变化。没有清除操作系统文件缓存；这是与历史基线比较，不宣称同版本严格冷缓存 A/B。
- 实测导入 **18.337525 秒**，相对 16.37 秒为 **+12.019%**，未超过 +25%（20.4625 秒）；worker 峰值 690,683,904 字节（658.688 MiB）。产物 758,857,620 字节，10285×6892、5 波段、EPSG:4326，有效 COG，原件 size/mtime 不变；命令退出码 0。没有改变 512 MB 上限。
- 导入证据：`artifacts/real-acceptance/import-cache/1794754098118388000/report.json`、`artifacts/real-acceptance/import-cache-report.json`、`artifacts/real-acceptance/import-review2-console.log`。缓存探针：`artifacts/real-acceptance/m4-cache-baseline.json` / `m4-cache-after.json`。

第 2 轮验证（所有命令退出码均为 0）：

| 命令 | 结果 |
|---|---|
| `pnpm typecheck` | 通过 |
| `pnpm test` | 67 项 / 5 个文件通过，2.52 秒 |
| `pnpm lint` | ESLint、ruff、源码守卫通过，0 问题 |
| `pnpm backend:test` | 82 项通过，99.84 秒；125 条弃用告警 |
| `pnpm test:e2e` | 2 个场景通过，1.2 分钟（合成流程 38.4 秒，私有真实影像 33.0 秒） |
| `uv run --project backend python resources/tools/accept_m4.py` | 通过，全部真实作业低于 1.5 GiB，空间/像元检查通过 |
| `uv run --project backend python resources/tools/accept_real.py --import-only` | 通过，18.337525 秒，较 16.37 秒 +12.019%，低于 +25% |
| `ruff check resources/tools/accept_real.py resources/tools/accept_m4.py` / `git diff --check` | 通过 |

API 未变，本轮不重写生成类型。没有提交、推送或 Vue 构建。此前的超预算问题已由固定 worker 缓存解决；无 nodata 拼接零值语义和 RGB nodata/alpha 告警仍保留原行为。

本轮文件：`backend/app/jobs.py`、`backend/app/__main__.py`（仅缓存说明注释）、新增 `backend/tests/test_worker_environment.py`、`resources/tools/accept_m4.py`（缓存配置/INTERLEAVE 记录）、`resources/tools/accept_real.py`（隔离导入模式）、`docs/00-decisions.md`、`docs/12-m4-preprocessing.md`、本文及忽略的 `artifacts/m4-progress.md`。


### 第 4 轮：自适应缓存与设置（2026-11-15 用户要求修订 D-41）

固定 512 MB 不再是默认策略。`backend/app/resources.py` 使用运行依赖 psutil 实测总内存和当前可用内存（MiB），自动预算为 `clamp(available_mb × 0.15 / cpu_slots, 256, min(2048, total_mb × 0.10))`，向下取整至 64 MB 倍数；手动整数范围 `128..total_mb//2`，优先级 `YZPT_JOB_GDAL_CACHE > manual > auto`。实际 CPU 槽数由 `Jobs.cpu_slots` 提供，信号量也使用该属性。预算在父进程拿到槽位后、spawn 前计算，而非提交时计算；`runtime={gdal_cache_mb,mode,available_mb,env_override}` 与 `params._runtime` 随作业保存并记录日志。worker 只采用这个启动快照，四种 IO 作业设置 GDAL 环境；API 384 MB 与 auto_label 原行为保留。

`GET /system/resources` 提供 total/available、CPU 槽数、自动与实际缓存、模式和环境覆盖状态；`SettingsView/Update.jobs` 持久化自动/手动设置。手动越界返回中文 `缓存大小超出范围`。Backstage → 设置 → 运行环境 显示内存数据，打开页面刷新；自动为只读值、手动为 MB 数值输入并随修改保存；环境覆盖时显示“环境变量”标签和实际值、禁用控件。项目属性改用文件夹图标。所有界面文案集中在 i18n；F-SYS-03 仅标记处理缓存部分实现。

验收脚本新增 `--cache-mode auto|manual --cache-mb`，通过真实设置 API 选择模式，不用 shell 缓存覆盖；每个作业读取其记录的实际 runtime，将阈值设为 `(effective_cache_mb + 1024) × 1024²` 字节。原固定 1.5 GiB 阈值只属于历史方案。两次运行的输入、28 个原始自动标注小区、采样方法、空间和像元核查不变；未为通过测量调节任何参数。每项报告保留启动时可用内存、实际缓存、模式、阈值、峰值和耗时。

自动模式（命令退出码 0，全部核查通过）：

| 作业 | 启动可用 MB | 实际缓存 MB | 阈值 MiB | 墙钟秒 | 峰值 MiB / 字节 | 主产物字节 |
|---|---:|---:|---:|---:|---:|---:|
| 多光谱重投影 EPSG:4549 | 34,691 | 2048 | 3072 | 40.609822 | 1622.961 / 1,701,797,888 | 759,372,677 |
| RGB 28 小区分割 | 33,975 | 2048 | 3072 | 20.011737 | 622.922 / 653,180,928 | 170,274,602 |
| B1 提取 | 34,299 | 2048 | 3072 | 15.684894 | 1665.312 / 1,746,206,720 | 146,892,559 |
| B5 提取 | 34,380 | 2048 | 3072 | 15.217502 | 1666.793 / 1,747,759,104 | 149,325,401 |
| B1+B5 合成 | 34,350 | 2048 | 3072 | 21.647325 | 760.180 / 797,106,176 | 302,230,537 |

手动 512 MB（命令退出码 0，全部核查通过）：

| 作业 | 启动可用 MB | 实际缓存 MB | 阈值 MiB | 墙钟秒 | 峰值 MiB / 字节 | 主产物字节 |
|---|---:|---:|---:|---:|---:|---:|
| 多光谱重投影 EPSG:4549 | 34,759 | 512 | 1536 | 57.180667 | 739.629 / 775,557,120 | 759,372,677 |
| RGB 28 小区分割 | 33,243 | 512 | 1536 | 23.249181 | 622.785 / 653,037,568 | 170,274,602 |
| B1 提取 | 34,253 | 512 | 1536 | 15.099106 | 686.496 / 719,843,328 | 146,892,559 |
| B5 提取 | 34,367 | 512 | 1536 | 14.873042 | 687.211 / 720,592,896 | 149,325,401 |
| B1+B5 合成 | 34,349 | 512 | 1536 | 21.258524 | 709.266 / 743,718,912 | 302,230,537 |

两种模式对照（同一输入，秒 / 峰值 MiB）：

| 作业 | 自动 | 手动 512 MB |
|---|---:|---:|
| 多光谱重投影 EPSG:4549 | 40.610 / 1622.961 | 57.181 / 739.629 |
| RGB 28 小区分割 | 20.012 / 622.922 | 23.249 / 622.785 |
| B1 提取 | 15.685 / 1665.312 | 15.099 / 686.496 |
| B5 提取 | 15.218 / 1666.793 | 14.873 / 687.211 |
| B1+B5 合成 | 21.647 / 760.180 | 21.259 / 709.266 |

本机总内存 65,269 MB，自动运行打开时可用 34,685 MB，每个作业实际预算均为 2048 MB（env_override=false）；手动运行每个作业实际预算均为 512 MB（env_override=false）。自动阈值 3,221,225,472 字节，手动阈值 1,610,612,736 字节。自动峰值较高符合修订策略，不能把它宣称为仍低于历史 1.5 GiB。

两种模式均通过：5 波段重投影 COG 网格/回转范围、28 裁片的所有有效像元中心面内检查（越界 0，索引一致）、B1/B5 单波段与合成 COG 有效性、141,768,440 个合成波段值对比（不一致 0）。两份原始已导入 COG 的 SHA256 均保持不变。原 nodata/零值与 RGB alpha 告警仍是既有记录，本轮未改变。

- 自动证据：`artifacts/real-acceptance/m4/20261115T151353663666Z/report.json`。

- 手动证据：`artifacts/real-acceptance/m4/20261115T151746769369Z/report.json`。

汇总报告：`artifacts/real-acceptance/m4-auto-report.json`、`m4-manual-512-report.json`；完整日志：`m4-round4-auto-console.log`、`m4-round4-manual-512-console.log`。所有真实产物在忽略目录内，未改动原始影像。

第 4 轮验证（最终运行退出码均为 0）：

| 命令 | 结果 |
|---|---|
| `pnpm typecheck` | 通过 |
| `pnpm test` | 83 项 / 6 个文件通过，2.56 秒 |
| `pnpm lint` | ESLint、ruff、源码守卫通过，0 问题 |
| `pnpm backend:test` | 100 项通过，100.89 秒；126 条弃用告警 |
| `pnpm test:e2e` | 2 个场景通过，1.3 分钟（合成流程 38.0 秒，私有真实影像 36.2 秒） |
| `uv run --project backend python resources/tools/accept_m4.py --cache-mode auto` | 5 个真实作业及空间/像元核查通过 |
| `uv run --project backend python resources/tools/accept_m4.py --cache-mode manual --cache-mb 512` | 5 个真实作业及空间/像元核查通过 |
| `pnpm api:generate` | 通过，OpenAPI 与前端类型重新生成，没有手改 schema.d.ts |

E2E 首轮两项失败也保留记录：合成流程在小区选择检查器中等待 `.plot-crop-count strong`，60 秒超时；流程增加地图空白处点击，清除选择后再核查观测统计。真实场景首轮空闲内存 804.0546875 MiB，超过既有 `<800 MiB` 断言；完整重跑为 774.40625 MiB 并通过，后端工作集 187,473,920 字节。没有放宽断言、调整缓存或修剪工作集，仍存在接近该内存边界的运行波动。设置 E2E 覆盖切换手动、输入 512、关闭后重新打开验证持久化，并恢复自动。

本轮文件：新增 `backend/app/resources.py`、`backend/tests/test_resources.py`、`apps/desktop/src/app/settings.ts`、`apps/desktop/src/settings/SettingsPage.vue`、`apps/desktop/tests/unit/settings.test.ts`；修改 `backend/app/{jobs,api,schemas}.py`、`backend/tests/test_worker_environment.py`、`backend/pyproject.toml`/`uv.lock`（psutil 改为运行依赖）、`src/ribbon/Backstage.vue`、`src/app/{commands,i18n}.ts`、`tests/e2e/desktop.spec.ts`、`resources/tools/accept_m4.py`（双模式/动态阈值）、`accept_real.py`（读取作业实际 runtime 以免报告旧固定值）；生成 OpenAPI/schema.d.ts；更新文档 00/01/12/本文及进度日志。

内存判定（D-42，2026-11-16）：真实场景 E2E 空闲内存多次落在 797–804 MiB（M3 约 710 MiB），在 800 MiB 断言附近波动。按用户决定，开发阶段取消内存上限：E2E 输出 Electron 各进程与后端工作集明细，`accept_m4.py` 超出“缓存 + 1 GiB”时只记入 `notes`，均不再判失败。
