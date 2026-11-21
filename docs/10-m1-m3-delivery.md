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

<a id="agent-first-delivery"></a>

## 2026-11-16 · Agent A0–A3 首轮实现

范围：D-43–D-52、F-AGT-01..08 / F-AGT-10，复用已有 F-PRE/F-GIS 能力。开工时本地 main `09bac42`、工作区干净；`git fetch origin` 后确认仅落后指导文档提交，fast-forward 到 `f43063b`，本地/远端同步后开始实现。本轮未执行提交或推送。Manager 负责架构、审查和集成，三个 coding_engineer 分别负责 Harness/领域工具、Vue 双模式、Windows executor/持久任务/MCP；发现的实现问题交回原负责人修复。

### 依赖与原生平台

| 项目 | 实际版本 / 结果 |
|---|---|
| Windows / Python | 本机 Windows x64，Python 3.11.15；受管解释器 `backend/.venv/Scripts/python.exe` |
| Node / pnpm / uv | 24.15.0 / 10.28.0 / 0.10.9 |
| Pydantic / FastAPI | 2.14.3 / 0.162.2 |
| Pydantic AI / Harness | `pydantic-ai-slim[mcp,openai]==2.68.0` / `pydantic-ai-harness[skills]==0.68.0` |
| Vue / AI SDK UI | Vue 3.5.45、`ai==7.0.173`、`@ai-sdk/vue==4.0.173` |
| 流协议 | 安装源码接受 `sdk_version=5/6/7`；应用显式指定 7，使用 UI message stream v1；Python→真实 HTTP provider 协议→Vue 消费由测试核查 |
| MCP | 2.3.0，实际入口 `mcp.server.MCPServer`；不是旧版 FastMCP v1 API |
| 既有 GIS / ONNX | rasterio 1.4.4、pyproj 3.7.2、geopandas 1.2.0、onnxruntime-gpu 1.31.1；保留已有计算环境 |

`uv sync --directory backend --frozen`、`pnpm install --frozen-lockfile` 均通过，Python 依赖导入和版本探针通过。没有跟踪上游 main，也未引入第二套 TypeScript Agent、Docker 或 WSL。发布包的 `LocalWorkspaceBackend` 在 Windows 实例化抛出 POSIX 限制；应用使用薄的原生工具和 `NativeSkillWorkspace`，主循环仍为官方 Pydantic。环境探针在忽略目录 `artifacts/agent-validation/dependencies.json`。

### 已接入的行为

- `services/observations.py` 查询已保存观测、数据集、波段和 revision，只投影有界元信息；`services/preprocessing.py` 是 Classic、Agent 和 MCP 的共同预处理入口。校正 stub 没有作为可执行算法暴露。
- `agent/runtime.py` 使用官方 Planning、Skills、SubAgents、ToolOutputLimits、SlidingWindowCompaction、StepPersistence 和延迟加载 Toolset。LLM 决定调用方式，无关键词到固定业务流水线的映射。内置三个 Skills 分别覆盖观测检查、预处理、质量核验；内置/用户/项目覆盖有来源和哈希记录。
- 模型配置固定到每次 Run，支持 provider/model/base URL/凭据引用及调用、token、时长预算；密钥只在后端解析。Windows DPAPI 测试验证密文文件与同用户读取，API 不返回明文。子任务使用独立 SDK 上下文，记录父/根关系与摘要，纳入预算及取消范围。
- Session、Run、SDK 消息快照、控制请求、工具效果、Job、Artifact 与事件落 SQLite。继续创建唯一后继 Run，对账已经受理的 Job；传输重连仅回放已存流，不重做工具。运行中补充输入先写入持久 inbox，由官方 SDK 在可用边界消费。
- `0002` 迁移比较实际 current/head，通过 SQLite backup API 备份；失败恢复先前数据库。工作区 ID 跨搬移保持，epoch 随打开生命周期改变，旧回调不能写入新工作区。
- 原生命令使用明确解释器与 `shell=False`；Python UTF-8、PowerShell wrapper/BOM、完整脚本/日志/manifest、输出截断、期限与取消。Windows Job Object 在恢复挂起子进程前绑定，父进程退出回收后代；长执行进入 Job，退出应用会回收进程。
- 发布日志协调文件移动与数据库事务：未登记文件保留为可辨认的未完成结果；已登记结果、artifact、效果和终态事件同事务写入。重复 operation key 返回同一 Job，不把不同意图的相同参数永久去重。
- MCP server 挂载回环后端 `/api/v1/mcp/`，独立校验 Bearer；MCP client 只连接显式启用的 HTTP/stdio 配置，复用官方工具生命周期。外部客户端调用与内置工具共用领域校验和 Job。
- Agent 为主工作区，Classic 提取为共享专业视图；布局 v2→v3 迁移，旧用户先保留 Classic、新用户默认 Agent。会话、公开计划、工具、子任务、产物卡片读取后端事实；地图复用原实例，选择、草稿、撤销和任务仍在共享 store。产物文本有界分页预览，大影像只传 dataset 引用并显式打开地图。

### 验收证据与修复

受控模型仅用于自动化测试，产品没有假模型或固定成功结果。Python FunctionModel 检查 Harness 行为；Electron E2E 的本地 OpenAI-compatible HTTP 服务检查真正的 provider 请求/工具往返与 Vue 协议。这两者均不等于真实供应商模型能力验收。

| 检查 | 观察结果 |
|---|---|
| 只读真实数据 | 从既有私有验收工作区做 SQLite 一致性备份，在独立中文目录查询：1 个观测、2 个数据集，登记字节数共 1,806,047,385；原库哈希不变。只读元信息，不宣称已重算像元 |
| 中文路径原生命令 | Python 和 PowerShell 7/5.1；中文 stdout/stderr、退出码 7、日志截断与完整文件、timeout/cancel/async cancel 均有实际进程检查 |
| owner 异常退出 | 独立 owner 进程启动脚本与孙进程后被结束，两个后代均已消失，remaining_processes 为空；证据在 `artifacts/agent-validation/父进程 中断 */report.json` |
| 迁移 / 恢复 | 实际 `0001` 测试 schema→`0002`、一致性备份、注入迁移异常恢复、搬移目录重开；不是只断言备份函数被调用 |
| 发布 / 幂等 | 子进程在文件移动后、DB 提交后分别 `os._exit`；重开恢复旧文件或保留完整新登记。响应丢失重试同一 Job；并发连接只生成一个后继 Run |
| 真实 MCP | MCP SDK HTTP client 发现/读数/提交/查询；共享 resample 实际产出 512×512 COG，像元值 2000，重复 key 返回同一 Job；中文路径 stdio 关闭且不继承模型 Key |
| 控制与历史 | active input 不重建 Run；父 Run 取消回收已结束子任务提交的长 Job，独立 Classic Job 不受影响；超过 1,000 条事件的终态流完整回放 |
| UI 与 Classic | 最终综合回归结果见下表；截图与测试输出在忽略的 `artifacts/`，不将测试影像或供应商密钥纳入源码 |

审查中修复了终态先于末尾流片段、继续时新产物导致错误 revision 冲突、成功发布重复写 `job.finished`、清理未成功就丢弃进程归属等问题。Classic 曾在恢复快照后从游标 0 重放历史事件，重新放回已审阅候选，导致实验切换弹出未保存提示；已改为同锁快照/游标接续及事件去重，不通过 E2E 自动丢弃草稿绕过。未修改原始影像或旧 `../CODE`。

综合回归：

| 命令 | 结果 |
|---|---|
| `uv sync --directory backend --frozen` | 通过，130 个包已审计；导入与版本探针通过 |
| `pnpm install --frozen-lockfile` | 通过，锁文件无需更新；保留原有 electron-winstaller 脚本未批准提示，本轮未改变脚本策略 |
| `pnpm api:generate` | 通过，OpenAPI 与 TypeScript 同步生成，没有手写 `schema.d.ts` |
| `pnpm typecheck` | 通过 |
| `pnpm test` | 97 项 / 9 个文件通过，包含真实 Python fixture 的 Vue SDK 解码与运行中 input 请求分支 |
| `pnpm backend:test` | 修复旧测试 setup 后全量 146 项通过，173.68 秒，131 条既有/依赖弃用告警；日志 `artifacts/agent-validation/backend-final-verified.log` |
| 退出生命周期补测（全量之后的小修） | runtime+harness 14 项通过（20.90 秒），显式暂停/取消与 shutdown 竞争 2 项通过（6.21 秒）；正常退出记 `interrupted/application_shutdown`，已有控制确认不被覆盖 |
| `pnpm lint` | ESLint、ruff、源码守卫通过，0 问题 |
| Electron Playwright（Vite 开发模式，分场景） | Classic 最终 55.3 秒、Agent HTTP 23.2 秒、真实影像 40.3 秒分别通过；没有将之前整组失败记录改成整组通过 |
| `git diff --check` / 文档文件链接 | 通过；没有将忽略目录中的影像、日志或模型配置加入源码 |

全量后端首轮为 143 passed / 1 failed（188.93 秒）：旧 `test_cancel_during_external_publication_rolls_back` 手工构造的私有 control 缺少新 `binding` 字段。已将 setup 改为真实持久 Job 与工作区绑定，保留原始取消回滚断言，并增强无 artifact、journal rolled_back、Job 未发布检查；没有弱化生产 epoch 校验。父 Run 消费同根子任务已登记派生 COG 的回归也已加入，原输入快照不变。未绑定观测的 Run 可以只读查询，写入预处理要求先建立固定输入的新任务。

全量通过后的退出专项先复现了活动模型在正常关应用时误记 `failed/model_request_failed`，再做最小修复：未存在显式控制时标记 shutdown，保存中断与可用快照；已经发出的 pause/cancel 继续按其请求确认。官方 `RunCancelled` 与 asyncio 取消均纳入子任务取消分类。此修复使用上述相关测试组验证，没有把此前 146 项全量记录改成新增测试后的全量数量。

候选显示补验修复了旧 `MapView` 在 pending 到达时无条件 fit 的行为：后台到达只更新图层，用户点击“查看结果”才定位。最终 Classic 场景以真实已导入 TIFF、已存在网格几何构造测试候选，在未保存编辑时核查相机、几何、选择、dirty 与撤销/重做均不变；显式查看后相机改变，前一视图可恢复。后续 M4、双模式和重启步骤全部通过，产品没有加入测试候选或固定演示结果。

桌面中间轮的失败包括：本地 HTTP fixture 将 Harness 追加的 user-channel `<plan_reminder>` 当成最新用户目标、截图前未显式激活 Agent 自己保存的地图 tab，以及真实场景视口更新 1,686 ms（与后端全量并行）/ 1,586.3 ms（独立运行）超过既有 1,500 ms 门槛。源码和纯内存复现确认 SDK 保留了新用户目标；fixture 改为统一使用最后一个真实测试目标的索引/内容，并断言该目标确实存在于 provider 请求。期间还修复了 Agent 快照与 Classic 事件同时写共享 Job 列表的竞争，Job 更新改由工作台订阅统一负责。

性能检查保持原门槛，增加有 run ID 的瓦片/快照网络时序、点击、地图 ready、相机/尺寸与忙状态诊断；指标在断言前保存，失败不能遗留上一轮成功指标冒充本轮结果。已知原测试在实际 click 前计时，且最后读取会被后续重绘覆盖的最新 ready mark；这些是需要时间线验证的测量风险，不能仅凭静态分析宣布性能通过。

诊断轮 `2026-11-16T05-20-21-700Z` 未改变原计时算法与 1,500 ms 门槛：首瓦片 350.3 ms、完整视口 1,169.3 ms、98 帧/57.0 FPS、页面错误 0；浏览器实际 click 在计时后 86.7 ms，最后目标瓦片完成 908.3 ms，随后地图完成渲染。视口阶段没有证据证明额外重绘造成先前超限，保留性能波动结论，不承诺每次都低于门槛。本轮总空闲工作集 848.3 MiB，仅记录（D-42）。真实影像旋转矩形、顶点编辑、撤销/重做、保存重开一致、作用域切换、历史候选不复活及实际 ONNX 28 候选审阅均通过。

`artifacts/real-acceptance/desktop-render-diagnostics.json`、`desktop-metrics.json`、`process-memory.json` 记录本轮 run ID；`artifacts/agent-{1366,1920}-{light,dark}.png` 为实际合成 TIFF 与 12 小区的地图视图，四张已目视核查。`agent-http-*` 截图为真实 HTTP 协议和元信息工具/计划，空影像符合该测试工作区本来没有影像的事实。中文输入法采用 composition 自动化，未将其写成人工输入法验收。

### 未验证与后续任务

1. **A0.2 真实供应商模型请求尚未验证。** 用户选择随后提供模型配置；未借用 Codex 登录、无关凭据或默认供应商账号。接到 provider、model ID、base URL 和凭据引用后，先做独立工作区只读 smoke，再验证自主预处理、缺少输入、失败调整、用量与产物事实。
2. A2/A3 为首轮开发实现，尚未标记完整 Agent 平台交付。Proposal 的差异应用、复杂人工接管/跨 revision 纠偏、真实模型任务评估仍待补齐；会话侧栏宽度目前固定，Run 状态显示在 Agent 导航/会话，尚未纳入全屏状态栏。自动化 IME composition 保护不等于人工真实中文输入法验收。
3. `package_windows.mjs` 已增加新依赖导入检查和 Skills 资源，但本轮未构建 Vue 或安装包；干净 Windows、无开发工具、安装后解释器/资源发现、升级与完整退出重开验收仍属 A0.3/A7 待验部分。
4. A4 覆盖度/ExG、TraitMeasurement、Recipe、训练与独立农业准确率评估未实现或未验收。已有真实影像和 ONNX 回归不替代农业真值。
5. 短原生命令在崩溃且无法确认工具返回时保留 `unknown_after_crash`，不自动重放任意脚本；这不是任意外部副作用的 exactly-once 保证。现有长 Job 可继续独立运行，但完成后自动唤醒已结束 Agent 的策略尚未实现，当前通过显式继续/查询对账。

<a id="agent-first-usage"></a>

### 本轮运行与配置

仍用仓库根目录 `pnpm dev` 启动；无模型配置时使用 Classic。当前在 **设置 → 模型** 新建供应商档案，选择 OpenAI 或 OpenAI Compatible 接口，填写 API 地址与密钥并保存，再获取或手动添加模型。选择模型并启用供应商后保存。每次运行使用启动时的模型配置。检测仅访问模型列表接口，不发起对话请求。

旧单模型设置和环境变量不导入。新密钥以明文保存在应用数据目录下的 `credentials/`，不使用系统凭据库，在界面和 API 中不回显。已保存的系统凭据仍可读取；重新录入的密钥使用新方式。修改 API 地址的协议、主机或端口后须重新输入密钥。供应商和模型可分别启用，Agentic 输入框的选择器切换下一轮模型；跨模型只沿用公开文本，不传递供应商私有续跑状态。续跑状态仍单独加密，不依赖 Windows。

MCP client 配置通过已鉴权的 `GET/PUT /api/v1/agent/mcp-connections` 管理，每项显式 `enabled`；HTTP 使用 url 与可选 `YZPT_MCP_*KEY/TOKEN` 环境引用，stdio 使用绝对可执行路径、参数及可选绝对 cwd。MCP server 与现有后端共享回环地址和随机 Bearer 凭据；FastAPI 普通路由鉴权不能替代 mount 鉴权，本轮单独覆盖了无/错 token 拒绝。第三方远程服务需使用用户实际配置另验，不宣称任意服务已兼容。

内置 Skills 位于 `resources/agent-skills`；用户目录由设置 `agent_skills_directory` 指定，项目目录为 `.agent-skills`。同名优先项目→用户→内置，来源与冲突记录保留；缺资源明确失败。原生脚本使用真实 Windows 权限，工作目录和 Job Object 是运行管理机制，不提供 OS 沙箱。

<a id="agent-minimax-acceptance"></a>

## 2026-11-16 · MiniMax 真实模型补验（A0.2）

本节追加后续事实，不覆盖上节当时“未配置真实模型”的记录。用户明确授权使用本机 OpenCode 的 `minimax-m3.1-flash`。再次 fetch 后 HEAD 与 origin/main 均为 `f43063b`，ahead/behind 为 0/0；实施改动仍未提交或推送。

### 模型与配置

- 使用 OpenCode 中已有 `minimax-cn-coding-plan` 凭据，正式模型 ID 为 `MiniMax-M3.1-Flash`。应用使用既有 `openai-compatible` 路径和 `https://api.minimax.cn/v1`；[MiniMax 官方接口说明](https://platform.minimax.cn/docs/api-reference/text-openai-api)确认该模型、工具调用和 `reasoning_content` 回传要求。未更换 Agent 框架或增加第二套编排。
- 已备份 `%APPDATA%\YZPT\settings.json`，仅合并 `agent_model`；Key 由后端写入 Windows DPAPI，设置中只存 `windows:opencode-minimax-m31-flash`。其他设置逐值保持，OpenCode 原文件未修改。没有把密钥写入源码、命令行、渲染进程或报告。
- 原有精确依赖版本保持不变：Pydantic AI 2.68.0 / Harness 0.68.0、AI SDK 7 / Vue 4 组合。安装 SDK 的 generic OpenAI provider 已能在同一 Run 回传 `reasoning_content`；新增的是应用存储适配，不是供应商协议补丁。

### 真实联调发现与修复

1. 首次后端和 Vue 联调失败，错误为 `model_request_failed`。模型已经返回完整只读工具调用，公开流与 SDK 快照中的参数也完整，但 SDK 工具效果账本 `tool_effects.jsonl` 出现单独的 `ull}` 残行。真实并行响应和本地复现确认：官方 FileStepStore 将追加操作派发到多个线程，Windows 上无锁追加破坏了 JSONL，读取错误被误认为工具参数错误。
2. `ApplicationStepStore` 在实际同步 worker IO 入口为事件、工具效果读写和快照写入加锁；另用异步锁保护加密协议状态与公开 checkpoint 配对。保持工具本身可以并行执行，不修改 `.venv` 或硬编码业务顺序。已有损坏记录明确报 `agent_checkpoint_corrupt`，不猜补或删除历史。
3. 跨 Run 原先只保留公开历史，会丢失供应商需要的续跑状态。现将完整 SDK 协议状态单独 DPAPI 加密，绑定 Run、模型配置、SDK 版本和公开快照哈希。缺失、损坏或不兼容明确失败；公开数据库历史、SSE、事件、普通日志及产物不包含私有思考内容。文件工具、artifact 查询/预览及 MCP 列表排除内部协议文件。
4. 新增显式只读验收策略，绑定到 Run，继续时继承；仅使用真实元信息、能力发现和只读 Skill/Plan，关闭计算、文件写入、原生命令、MCP client 与子任务。正式用户配置仍保留正常能力；这不是执行沙箱。

### 验收证据

源为既有真实影像验收项目，包含 1 个观测、2 个数据集，记录体积合计 1,806,047,385 字节。验收使用只读 SQLite backup 创建中文路径副本，未复制或处理栅格像元。源数据库/业务元信息指纹前后不变，没有新增计算 Job 或业务产物。

| 检查 | 实际结果 |
|---|---|
| 最小真实连接 | Pydantic Agent 单请求收到中文响应；仅证明凭据与 endpoint 可用 |
| Windows 存储并发 | 64 个并行工具、128 条效果记录与 64 条事件逐行 JSON/唯一 ID 核对通过；损坏账本保留并明确分类 |
| 修复后真实并行工具 | `20261116T060737-ae0188b3`：同一模型响应两个工具索引 0/1，2 次模型请求、2 次工具调用，13.94 秒完成 |
| 最终真实领域与跨 Run | `20261116T060833-ef31bd22`：首 Run 14.54 秒、235 个 UI chunks、3 请求/2 工具；同 Session 后续 Run 再用 3 请求/2 工具，共 6 请求，恢复原协议状态并复核真实数据 |
| 纠偏事实 | 后续 Run 输出的项目 ID、观测 ID、数据集数量与工具值严格相等；流重放一致、相同 request_id 返回原 Run，没有重调 |
| Electron/Vue 真实模型 | 重试 1 passed，50.8 秒；4 请求/4 工具，74 次文本变化采样，重载后 Run/usage/finished_at 不变，创建 Run 的 POST 仅 1 次，JS 错误 0，公开 reasoning chunks 0 |
| 后端集成回归 | 47 passed，72.20 秒；含 runtime、Harness、持久化、MCP、provider、私有文件、验收脚本与共享预处理。另存储专项 2 passed，1.35 秒；不将其写成全量后端重新通过 |
| 前端静态与默认开关 | typecheck、定向 ESLint 通过；未设两个 live 环境变量时实际 1 skipped，不调用供应商 |
| 最终卫生检查 | `pnpm lint`、`git diff --check` 和文档文件链接通过；91 个变更文件未发现本次模型凭据或超过 20 MB 的文件 |

报告在忽略目录 `artifacts/agent-model/20261116T060833-ef31bd22/report.json` 和 `artifacts/live-agent-ui/1794809292345/report.json`。前者包含工具结构化对拍、用量、源哈希和 `follow_up.answer_facts_match=true`。后者同目录有 `live-{1366,1920}-{light,dark}.png`，四张经目视核查；地图展示元信息副本中的真实小区边界，不代表影像像元验收。回归日志为 `artifacts/agent-validation/minimax-regression-final.log`、`minimax-step-store.log`。首失败 `20261116T055317-fde34f44` 与 UI `1794808373108` 原样保留，不以随后成功覆盖。

### 边界与下一任务

A0.2 的真实模型/领域工具/Vue 协议链路已通过。自由文本不能自动等同于事实：一次串行诊断摘要混淆项目 ID 和观测 ID；UI 回答还自行估算分辨率，出现不可靠的单位换算。纠偏轮三个指定字段已通过工具对拍，但不据此声称模型所有解释正确。报告保留 `answer_semantic_review=required`，科学数值仍须实际工具计算和验证。

真实模型自主预处理、原生辅助脚本、子任务、失败调整、复杂人工接管/跨 revision 冲突和 Proposal 仍需 A2/A3 验收。当前会话文本仍为纯文本显示，Markdown 排版属于后续 A3 完善项。A0.3/A7 干净安装环境、人工真实输入法、A4 表型闭环及农业准确率也未因此通过。本轮没有重建 Vue、打包安装程序、提交或推送 Git。

### 复验命令

使用受管 Python；`--preflight` 只检查本机配置和元信息副本，去掉后会实际调用已配置模型。`--follow-up` 增加一次同会话纠偏与协议恢复验证，每 Run 最多 8 请求、180 秒。

```powershell
uv run --project backend python resources/tools/accept_agent_model.py --config-directory "$env:APPDATA\YZPT" --workspace "<实际工作区绝对路径>" --preflight
uv run --project backend python resources/tools/accept_agent_model.py --config-directory "$env:APPDATA\YZPT" --workspace "<实际工作区绝对路径>" --expected-model MiniMax-M3.1-Flash --follow-up
```

可选真实 UI 用例只在显式设置以下两个变量时启用，自动隔离元信息与 DPAPI 密文副本；普通 E2E 默认跳过。该用例针对本次 MiniMax 配置，并在 Vite 开发模式运行。

```powershell
$env:YZPT_LIVE_MODEL_CONFIG = "$env:APPDATA\YZPT"
$env:YZPT_LIVE_WORKSPACE = "<实际工作区绝对路径>"
pnpm test:e2e agent-live.spec.ts
```


<a id="agent-ui-refinement"></a>

## 2026-11-16 · Agent 工作台视觉与 Markdown 补验

基线 `f43063b`，本节在此前未提交的 Agent 基础上增量实现。用户本轮明确授权提交已验收基础与美化，不推送；后续新增 A2/A3 工作单独保留未提交。

- Agent 会话占主要宽度，任务导航、居中正文和浮起的输入区域形成清晰层级；地图作为可收起的证据区，Classic 保持原布局与编辑功能。两种主题沿用现有 token，Agent 单独调整表面、圆角和留白。
- 新增 Markdown 标题、列表、引用、表格、代码块与语法高亮。锁定 `markdown-it 15.0.3`、`DOMPurify 3.4.18`、`highlight.js 11.12.0`、`@types/markdown-it 14.2.0`；原始 HTML 不执行，远端图片不自动加载，HTTP(S) 链接仅用户点击后经受限 IPC 打开。参考 [DOMPurify](https://github.com/cure53/DOMPurify) 与 [highlight.js](https://highlightjs.org/#usage) 官方接口。
- 工具行显示真实开始/完成/失败状态，展开后呈现关键结果和可继续展开的输入/输出；公开计划显示步骤与实际状态，不从结束状态臆造全部步骤成功。加入内容进入、活动呼吸和状态过渡动效，遵守 `prefers-reduced-motion`。供应商私有 reasoning 仍不展示。
- 模型配置弹窗使用统一圆角与字段间距；消息支持复制；用户向上阅读时保留滚动位置。中文组合键不提交，Shift+Enter 换行。
- `pnpm typecheck`、前端 101 项单测通过；Markdown 协议测试覆盖未闭合代码块、HTML/危险链接、表格与高亮。Electron 开发模式 E2E 验证真实 HTTP 工具、Markdown DOM、模式切换、续读、取消和中文组合事件；没有运行 Vue build。
- 真实 MiniMax UI 补验：`artifacts/live-agent-ui/1794813051766/report.json`，Run `01M7HK3TRZ0CRXB96P96AT473T`，4 次模型请求、4 次工具调用，46.2 秒用例通过；来源业务元信息哈希未变，重载未新增请求。1366×768、1920×1080 深浅主题截图在同目录；实际消息包含 Markdown 表格，地图为真实保存小区（元信息副本未复制影像像元）。

限制：自动化组合键事件不是人工中文输入法验收；截图改进不构成科学答案准确率验证。真实自主预处理、原生命令与 Proposal/冲突/接管按下一节补验，不能用本节只读结果替代。

最终回归：后端 `uv run --directory backend pytest -q` 为 **162 passed / 133 warnings / 189.85 s**；前端类型、lint/source guard 通过。最终 Electron Agent / Classic 两用例 **2 passed**（24.0 s / 56.4 s）。中间失败保留说明：热更新期间测试动态导入的 API 实例落到 Vite，改为直接使用桌面提供的后端连接查询；随后格式化将双语句点击事件生成无效 Vue 表达式，改为具名方法后开发服务器及完整回归通过。检查 98 个待提交文件无当前模型密钥、无大于 20 MiB 新文件，`git diff --check` 通过。自动化界面检查均在 Vite 开发模式，未构建 Vue。

<a id="agent-compute-proposals"></a>

## 2026-11-16 · A2 自主计算与 A3 Proposal / 人工接管补验

已验收 Agent 基础及前述美化按用户授权提交为 **`933e0a1`**；未推送。本节全部新增代码、生成类型、测试与记录留在工作区，未提交。实施前远端同步基线为 `f43063b`，本地现领先该基线 1 个提交。沿用已锁定的 Pydantic AI / Harness / AI SDK Vue 组合，没有重新选框架或构建 Vue。

### 真实 MiniMax 自主预处理与原生执行

使用本机 OpenCode 配置对应的 `MiniMax-M3.1-Flash` 与 DPAPI 凭据引用，正式设置未提高预算。验收脚本 `resources/tools/accept_agent_compute.py` 将实际项目 SQLite 和两幅实际栅格完整复制到 `artifacts/agent-compute/20261116T152018-288dfe/中文 自主处理项目`，不使用硬链接、不改原项目。

目标只指定保持 CRS / 波段 / 类型、最近邻、最长边 900–1024 像元及原生核验，未指定调用序列。模型自主发现能力、加载 Skills、读取真实元数据并选用 `standardize`，分辨率 `6.711429212414e-07` 度。实际 Job `01M7HKQJNZY2WTXF7EJ4MAD92R` 成功，派生数据集 `01M7HKQXRJC95R49XE0N341R2K` 为 **747×1024、4 波段 uint8、EPSG:4326、nodata=0** 的 COG，2,464,279 字节。源图为 15230×24584 的真实 RGB+Alpha 航拍图，不把 Alpha 声称为 NIR。

独立验收使用原图全分辨率、目标 transform 和 nearest 重新计算，显式采用源 Alpha 波段 4；全部像元完全一致，派生文件 SHA-256 为 `bfa9d6ceba35778c61366d7118e0bc609d54fab2becc7a17c669e38c6251e7cc`。原项目数据库与两幅源影像前后哈希相同。

模型生成并实际运行 rasterio 头信息核验脚本，执行 cwd 位于中文/空格路径，受管 Python 解释器、脚本、execution.json、stdout/stderr 均留档。成功执行退出码 0，中文 UTF-8 无解码错误。续跑中另一个 SQL 核验辅助脚本首次语法错误退出 1，模型改写后成功；失败记录没有被删除。整条续跑链只对应一个预处理 Job，重播未新增计算。

| 记录 / Run | 实际结果 |
|---|---|
| `20261116T152018-288dfe` / `01M7HKN6X85E313TV1Y4013E1M` | Job 和首个原生脚本已成功，随后预算耗尽；当时失败分支未记录完整用量，不能据此估算总费用 |
| `20261116T152701-85da07` / `01M7HM1EV6Q4GQ22DS4E6KXCMZ` | 保留既有 Job，辅助脚本修正后成功；仍预算耗尽，记录 111213 输入 / 4494 输出 token、4 请求、5 工具调用 |
| `20261116T153025-b9f6f9` / `01M7HM7PV15FKCKTCN8FA5V8FJ` | 模型猜测不存在的文件路径，原实现直接失败；现将普通路径缺失作为 ModelRetry 反馈，受保护路径仍拒绝 |
| `20261116T153315-75c45f` / `01M7HMCXQ14CKD352FTWDZH9NA` | 显式提高该次续跑预算后模型完成，71.5 秒，162344 输入 / 5253 输出 token、4 请求、5 工具调用；不修改全局配置 |
| `20261116T153734-ffe8d7/report.json` | 离线复核通过，无新增模型请求；像元一致率 1.0、原项目未改、重播无新 Job |

中间验收器故障也保留：`152632-d50ec2` 在续跑前错误尝试从原项目复制派生文件，修正后才继续；`153315-75c45f` 的首次参考计算忽略 Alpha，产生 51 个值差异。改为与实际 GDAL warp 一致的 Alpha 口径后为零差异，没有放宽容差或修改产物。

实现补强：所有结束分支记录已测用量；`:continue` 支持显式、有界预算并以控制请求摘要去重，模型身份不变。Vue 在预算耗尽后提供续跑预算窗口。首轮缺失的用量不补造。

### Proposal、版本冲突与人工接管

- 新增小区 Proposal 共享服务与工具：按观测绑定、已保存 revision、全观测草稿哈希及人工接管状态校验；已授权且无冲突时直接应用。名称/自定义属性按部分字段合并，省略 geometry 保留边界；标识与计算字段不可直接改写。
- 写入通过现有 `Plots.save`，小区保存、revision、提议状态和领域事件同一事务提交；重复请求只对应一次应用。无效几何或注入的提交中断不会留下已应用状态。
- Vue 提议卡片显示实际状态；弹窗呈现属性前后值及可选几何叠图。冲突保留原提议与草稿，“基于新版本预览”创建新的待应用提议，不能强制覆盖旧版本。普通保存和人工动作留事件。
- “人工接管”暂停新的推理/调度，已提交 Job 独立继续；切 Classic 保留共享草稿、地图和历史。交回 Agent 不自动恢复旧 Run，下一次提交使用新上下文。应用事件仅在当前观测且无本地编辑时更新共享小区；断线快照补齐遗漏的已保存版本，不强制聚焦地图。
- 小区读取工具支持 ID 筛选和分页，全观测版本令牌不随筛选缩小。工具 schema 明确 `name` 与 `variety` 的区别；独立子 Agent 可加载只读小区上下文，写入仍由主 Agent 提议。

真实模型名称调整使用原项目的另一个**元信息副本**，64 个真实保存小区、初始 revision 40。Run **`01M7HNFKNQZG89K7S227MEZ24F`** 在 24.7 秒内自主调用小区读取与提议工具：仅目标小区增加名称 `·复核`，revision **40→41**，其余属性、全部几何和编号逐项一致。7 次请求 / 10 次工具调用，35152 输入 / 1853 输出 token。提议 `proposal-68b3ec9de7471c2437110ca0bd92a242` 实际已应用；重开结果相同，原项目数据库哈希不变。

证据：模型运行记录 `artifacts/agent-proposal/20261116T155221-797653/report.json`；离线重开复核 `artifacts/agent-proposal/20261116T155416-f34629/report.json`。前者模型和写入均已完成，但验收器未为“重开副本”登记桌面路径授权，因 `path_not_granted` 被标失败；补齐验收器路径授权后对同一副本离线复核通过，没有再次调用模型。更早 `154924-572d1f` 的真实模型失败保留：全量小区结果被截断、字段语义不清晰，委派的检查也未完成；其后才增加筛选/分页、schema 说明与子任务只读入口。这一次失败不能当成 SubAgent 真实业务验收通过。

### 界面及回归证据

Electron 受控 HTTP 模型用例使用真实 FastAPI / SQLite / 地图，覆盖 Markdown、安全文本渲染、流式重连/取消/补充输入、真实 Proposal 保存、脏草稿冲突、Classic 接管保存、rebase 新预览、再次应用、重开与新 Run revision。Classic 用例继续覆盖实际影像、网格、编辑、保存和重开。受控 HTTP 响应与真实 MiniMax 证据分别记录。

检查发现浏览器 `JSON.stringify` 将整数坐标 `500000.0` 输出为 `500000`，原哈希错误认定为脏草稿；现按 JSON 数值等价归一化再比较，含专门回归。截图 `artifacts/agent-proposal-{1366,1920}-{light,dark}.png` 已逐图检查；浅/深主题下弹窗、表格、操作和地图均可见。中文组合键由自动事件检查，仍不等同人工输入法验收。

最终回归：后端 **173 passed / 229 warnings / 222.42 s**，前端 **102 passed / 10 files**；`pnpm typecheck`、`pnpm lint`（含 ruff 与 source guard）、两个验收脚本 ruff、生成 API 类型及 `git diff --check` 通过。Electron Agent / Classic **2 passed**，分别 31.8 s / 59.5 s；活动 Run 接管暂停但 Job 继续的后端实测亦通过。警告为已知 GIS 弃用提示与模拟供应商缺失用量提示，未抹除。28 个新增/变更文件检查无当前凭据原文、无大于 20 MiB 文件；4 份更新文档本地链接目标全部存在。前端检查使用 typecheck、Vitest、ESLint 与 Vite 开发模式 Electron E2E，没有执行 Vue build。

### 复验与未验证项

```powershell
$env:PYTHONUTF8 = '1'
uv run --directory backend python ../resources/tools/accept_agent_compute.py --config-directory "$env:APPDATA\YZPT" --workspace "<实际原项目>"
uv run --directory backend python ../resources/tools/accept_agent_compute.py --config-directory "$env:APPDATA\YZPT" --workspace "<实际原项目>" --resume-workspace "<artifacts 内已有副本>" --resume-run "<未完成 Run>"
# 已完成的链路可加 --verify-only 离线复核，不再请求模型
uv run --directory backend python ../resources/tools/accept_agent_proposal.py --config-directory "$env:APPDATA\YZPT" --workspace "<实际原项目>"
# 同一 Proposal 副本离线复核可加 --verify-report "<已有 report.json>"
```

真实 SubAgent 有价值的独立业务成功样例、人工中文输入法、长期运行资源行为、干净 Windows 安装/升级/无开发工具环境仍未通过；不把当前用例外推为完整 A2/A3 或发布验收。A4 的覆盖度/ExG、Recipe 与农业真值精度仍未实现/未验证。本节没有推送，也没有提交新增 A2/A3 改动。

<a id="agent-count-fix"></a>

## 2026-11-16 · 简单小区计数耗尽预算修复

用户报告「当前一共有多少个数字小区？」失败。实际工作区 `test_projects` 的 Run `01M7HP80AXEJ66GREKPBH8A4S3` 在 33.3 秒后耗尽 8 次请求 / 20 次工具调用预算，53001 输入 / 1724 输出 token。公开工具记录显示：常用只读上下文未包含小区计数，模型绕到 Proposal 读取小区后仍继续遍历 `results/agent/.../steps`，没有及时回答；不是没有小区数据，也不是模型凭据错误。

修复：抽取已保存 `plot` 表的 SQL 聚合计数，Classic 统计与 Agent 读取复用。`read_workspace_context` 直接返回当前绑定观测、各观测与全项目的已保存小区数，总数不受观察列表分页影响；`read_observation` 同步返回 `plot_count`。不读取几何、不统计裁片文件、草稿或候选结果，跨观测合计明确是记录条数而非去重物理小区。补充简单事实查询及时作答、每次新提问刷新统计、避免检索执行日志及无关分析的指引，保留模型自主选工具，未加入关键词匹配或固定 DAG。预算异常的 SSE 错误文案同步显示「推理预算已耗尽」，不再误报连接失败。

真实复验脚本 `resources/tools/accept_agent_count.py` 使用原项目元信息副本、同一 MiniMax、正常完整工具集合和**未提高的 8 请求 / 20 工具 / 100000 token / 180 秒**预算。原项目数据库前后哈希一致，没有新 Job。最终记录 `artifacts/agent-count/20261116T161515-b869d8/report.json`：

| 场景 | 结果 | 模型请求 / 工具调用 | 耗时 |
|---|---|---|---|
| 原问题原文，新会话 | 当前观测 120、另一观测 81，项目合计 201 条记录 | 2 / 1，仅 `read_workspace_context` | 7.7 s |
| 同会话追问整个项目 | 201 条记录 | 2 / 1，仅 `read_workspace_context` | 6.1 s |
| 原失败 Run 的真实历史续跑（隔离副本中保留加密协议上下文） | completed，当前 120、项目 201；不再搜索文件目录 | 2 / 3，只读领域工具 | 16.9 s |

早期复验记录亦保留：`161155-d7405b` 为验收脚本 SQLite URI 参数遗漏，未发出模型请求；`161223-88049b` 两次真实查询通过；`161356-7dfdfb` 模型追问复用了旧计数，被「本轮必须刷新证据」断言拦截，补充刷新指引后最终三场景通过。原失败任务状态不回写为成功，副本续跑产生独立后继。续跑回答仍有多余传感器解释，计数经 SQL 对拍，但不据此宣称任意自由文本均正确。

检查：相关 Agent / Classic 小区测试 **31 passed**；补充预算错误流与计数回归 **3 passed**；新增回归覆盖 52 个观测跨页总数、空观测、无绑定观测、草稿与裁片排除、共享 Classic 统计以及一次读取完成计数。类型检查、ruff、生成 API 与 `git diff --check` 通过。未构建 Vue，未提交/推送；正在运行的开发版 Python 后端需重启应用加载新代码。

<a id="agent-context-tools"></a>

## 2026-11-16 · 项目知识、脚本工具复用与上下文压缩

用户指出四项 Harness 缺口后，本轮本人实现前后端增量，没有另行委派或更换框架。保留现有 A2/A3 未提交修改；没有提交、推送或构建 Vue。依赖继续使用锁定的 Pydantic AI 2.68.0 / Harness 0.68.0 和 AI SDK 7 协议，没有新增依赖。

- **项目上下文**：系统指令补充真实数据层级、保存版本/草稿、工具职责、查询路径、Windows 执行与 Job 边界。请求时重新注入绑定、已受理 Job 和工具目录。脚本接口给出实际表结构与关系（experiment→project、field→observation、sensor 实体），有回归核对，不能由模型猜测。
- **工具自建和复用**：原生 Python `run(parameters, context)` 脚本经真实执行、完整 JSON 校验后登记，内容寻址保存源码，SQLite 保存版本/参数示例/验证引用。新会话可发现和执行；每次保留输入、源码、日志、解释器/退出码证据并校验哈希。失败脚本不发布。这里只开放查询/聚合契约；原生脚本不是安全隔离，业务写入仍使用版本化领域工具。没有把样例结果或验收脚本预置到用户项目。
- **预算**：新默认 128 请求、512 工具、累计 4,000,000 token、1,800 秒。上下文独立为 256,000 token、70% 压缩。本机 MiniMax 配置已备份并更新为相同执行预算、1,000,000 上下文；依据官方规格，不是百万 token 满窗实测。其他已有自定义配置和历史 Run 快照不擅自改写。
- **压缩和恢复**：官方摘要 + 近期工具配对保留；摘要失败回退确定性裁剪。临近累计额度主动压缩/提醒收尾；硬上限保存不再调用模型的恢复检查点。供应商上下文错误最多一次压缩重试，重试准备阶段明确使用压缩后的历史。摘要计费计入原 Run，所有压缩均不清零额度、不重交 Job。确定性裁剪可能丢失旧细节，原执行记录仍在。
- **Vue**：占用估计、压缩状态/次数、模型配置中折叠的上下文/预算参数、脚本工具中文标题，API 类型重新生成。计数错误不再统一显示模糊的模型连接失败。

### 真实 MiniMax 与数据核验

项目来源 `test_projects`，只读备份数据库至中文/空格路径测试项目后运行正常 Harness 和真实模型。主报告 `artifacts/agent-context/20261116T163939-47d76b/report.json` 为 **passed**：

| 场景 | 真实结果 | 请求 / 工具 | 耗时 |
|---|---|---|---|
| 自主创作与登记查询工具 | 模型生成 `count_saved_plots_by_observation`，以实际 SQL 返回两观测 81 / 120、合计 201，登记并验证全部/单观测参数 | 8 / 9 | 45.4 s |
| 无历史的新会话复用 | 自动发现持久目录，调用已登记版本，当前观测 120，无再次注册 | 3 / 3 | 8.4 s |
| 长上下文压缩后续答 | 明确标注的重复压力文本，不是虚构业务数据；32,768 测试窗口、50% 触发，消息文本估计 55,860→17,926 token，真实摘要后只调用一次领域读取，回答 120 / 201 | 3 / 1，含摘要请求 | 14.8 s |

最终报告记录原项目文件哈希、原项目领域行和副本领域行均未改变。上一轮 `20261116T163404-1ad94f` 三个模型场景也完成，但原项目在测试期间保存了 `view_state/audit`，整体数据库哈希变化，原报告仍保留 failed；随后加入独立领域行指纹核验并重新运行，没有把文件哈希变化隐瞒为未变化。

原问题另做最终真实回归：`artifacts/agent-count/20261116T164255-d71b65/report.json` **passed**。“当前一共有多少个数字小区？”首答当前观测 **120**，项目 **201** 另标口径；2 请求 / 1 领域工具，9.7 秒。项目总数追问再次读取实时数据，2 请求 / 1 工具，3.9 秒。没有执行日志遍历或计算 Job。

### 回归与限制

- 后端全量：**180 passed / 247 warnings**，234.32 秒。随后修正供应商错误重试的历史传递并增加故障测试，相关 **21 passed**；最后补实际数据关系、计数口径和超过 20 次工具调用的预算核对，专项 **10 passed**；受控模型以 25 次请求完成 24 次真实领域读取。警告为既有 GIS 弃用提示和测试供应商缺 usage 提示。
- 新测试覆盖中文路径执行、登记失败不发布、新参数实际重算、多个版本、哈希篡改拒绝、只读模式拒绝、工具配对、真实摘要调用用量累计、摘要故障保底、硬额度检查点、上下文错误只重试一次及实际缩短发送历史。最初发现 SDK 会从原请求重建重试上下文，已通过 `prepare_model_request` 修正，保留故障测试防止回归。
- 前端 **102 passed**，typecheck、ESLint/ruff/source guard、生成 API 与 diff 检查通过。Electron Agent 流/重连/取消/Proposal 联合回归 **1 passed（33.5 秒）**；Classic 创建→影像→小区→编辑→保存重开 **1 passed（约 1 分钟）**。Agent 初跑仅失败于旧通用错误文本断言，更新为实际服务错误后复验通过。
- 已检查 1366×768 浅色真实 E2E 截图，上下文标签、Markdown 和地图共同显示；其余既有深浅/1920 截图由同一次回归生成。没有运行 Vue 构建。
- 未验：百万 token 满窗、长期科研会话的语义保真、任意生成脚本的科学正确性、真实 SubAgent 独立科研效果、人工输入法与干净安装机。当前工具是项目内 Python 工具，未新增 JS 执行器或跨项目全局工具市场。

开发版旧 Python 后端不会热更新，运行中的应用需重启才能使用新实现和新配置。新预算不会修改历史失败 Run；需要继续旧任务时由续跑对话框创建有明确预算的后继。

<a id="agent-library"></a>

## 2026-11-16 · 工具库、业务命名与基础事实直答

基线仍为 `933e0a1`，本次与既有 A2/A3 增量保留工作区，未提交或推送。对应 A2.2/A2.3 的工具管理与上下文、A3 工作台；未推进 A4 算法范围。

### 实际改动

- Agent 侧栏新增工具库页面：分类、搜索、真实来源/状态/版本、详情和源码。项目 Python 脚本支持新增、修改后原生验证、启停和注销；项目 Skills 支持编辑 `SKILL.md`、启停和归档删除；MCP 支持 HTTP/stdio 配置增改删、启停和读取远端工具元数据。内置工具/内置及用户目录 Skills 只提供启停，内置实现不在 GUI 改写/删除。`load_capability` 作为必需入口不可停用。
- 脚本为 `.agent-tools/<业务名称>/<sha256>/<业务名称>.py`，中文显示名独立保存；哈希用于校验和版本。打开项目时校验并迁移旧哈希文件名，同时保留旧文件供历史证据引用。修改有 revision 冲突检查，停用后的新版本不会静默启用；删除记录不删除执行证据。
- 每次请求注入新鲜项目事实：当前实验/观测名称及 ID、实验和观测数量、当前观测影像、分范围小区计数。支持只选实验；无选中对象时不擅自选第一项。明确项目 → 实验 → 观测 → 影像，以及跨生育期复用的小区编码关系。当前存储仍是按观测保存几何与属性，不将重复记录数当作物理小区数。
- 按用户最新要求，测试只在默认窗口、浅色模式检查功能，移除深色对比度用例、主题切换断言、多尺寸调整与截图循环。同步 AGENTS、03、14、15；历史截图和交付结果原样保留。`agent-live.spec.ts` 也移除该矩阵，本次没有为这个删除再次调用其真实模型 UI 用例。

### 真实模型和数据

`resources/tools/accept_agent_library.py` 使用本机已配置的 **MiniMax-M3.1-Flash** 和正常 Harness 工具，在 `test_projects` 的中文路径元信息副本验证。报告：`artifacts/agent-library/20261116T174228-793d9d/report.json`，**passed**，源项目领域行指纹保持不变。

五项均 **1 次模型请求 / 0 次工具调用**：绑定观测询问当前实验、仅绑定实验询问名称、当前观测小区数、实验观测次数、在副本重命名后继续同一旧对话询问名称。真实名称为「2025邓州玉米实验」，当前观测 120 条小区记录，实验 2 次观测；跨观测记录合计 201 条，按 `(experiment_id, plot_code)` 去重为 141 个编码。没有新增脚本或计算 Job。重命名只作用于副本；模型正确读取新名，但把变化描述为自己上次遗漏后缀，未据此声称自由文本全部语义正确。

### 回归证据与限制

- 后端全量 `pytest -q --tb=short --junitxml=../artifacts/library-backend.xml`：**189 passed / 253 warnings，288.63 秒**。包括真实中文路径脚本执行、版本冲突、旧哈希迁移、停用影响 Harness、跨观测去重、Skills 实际加载和本地真实 HTTP MCP 发现。MCP 发现只列元数据，不调用业务工具，也不自动启用连接。告警为既有 GIS 弃用与测试供应商用量提示。
- `pnpm test`：**102 passed / 10 files**；`pnpm typecheck`、`pnpm lint`、`pnpm api:generate`、`git diff --check` 通过。移除深色对比度测试前为 103 项；最终数量按更新后的范围记录。
- 默认窗口 Electron E2E：**2 passed，约 2 分钟**。Agent 含真实脚本验证/编辑/启停/删除、Skills/MCP 增改删、流/重连/取消/Proposal/人工接管；Classic 含项目/实验/影像/小区编辑/保存/重开及后端恢复。修复旧 Proposal 测试在重算响应前读取快照的等待时序。日志 `artifacts/library-light-e2e.log`；默认窗口截图 `artifacts/tool-library-light.png` 已目视检查。
- 未运行 Vue 构建。未验证用户外部 MCP 服务的凭据/可达性、干净安装机、长期科研任务和生成脚本的科学正确性；真实独立子任务效果、人工输入法等原未完成项仍保留。管理的是已提供的本地注册和配置，不宣称交付跨项目工具市场。

正在运行的旧后端需重启应用加载；旧脚本迁移在项目重新打开时执行，不中断用户当前会话。

### 2026-11-16 · 授权分步提交

用户随后明确要求分步 commit 并推送远端，覆盖此前本轮“暂不提交/推送”的限制。上文未提交状态保留为验收当时事实。本轮按依赖拆分：

| 提交 | 范围 |
|---|---|
| `6dba7de` | 后端 Harness、业务上下文、可复用脚本/工具库、压缩预算、Proposal/人工接管、后端回归和生成协议 |
| `ba6204f` | Vue 工具库、Proposal/人工接管、上下文与预算显示 |
| `3ffe6bc` | 真实模型验收脚本、默认窗口浅色功能回归，移除深色与尺寸测试矩阵 |
| 本文所在文档提交 | 项目约定、决策、路线图、规格和真实交付记录 |

提交前 `git fetch origin` 确认远端没有额外提交；原 `933e0a1` 是此前获准提交、尚未推送的 Agent 基础。每批暂存均通过 `git diff --cached --check` 和 source guard，未纳入凭据、私有验收数据、影像或生成目录。沿用本节已通过的 189 项后端、102 项前端及 2 条默认窗口 E2E 结果；本次版本整理未修改已验收的产品代码，不重复运行 Vue 构建或模型请求。

<a id="agentic-workspace"></a>

## 2026-11-16 · Agentic 工作区（AG-UI / A2UI、记忆、附件、@ 引用、任务视图）

基线 `155ec3e`，本节改动全部留在工作区，未提交或推送。架构评估、计划与设计见 [16](16-agentic-workspace.md)，决策 D-53–D-58。沿用 Pydantic AI 2.68 / Harness 0.68 编排，没有引入 LangGraph 或第二套编排器，没有构建 Vue。

### 新增依赖

| 依赖 | 版本 | 用途 |
|---|---|---|
| `pydantic-ai-slim[ag-ui]` → `ag-ui-protocol` | 1.0.0 | 官方 `AGUIEventStream` 编码 |
| `pypdf` | 6.21.4 | PDF 页数与按页文本读取 |
| `@ag-ui/core` | 1.0.3 | 前端 AG-UI 事件 schema 校验（1.0.4 发布不足两周，未用） |
| `zod` | 4.6.7 | `@ag-ui/core/schemas` 的可选 peer，已在锁文件中 |

### 实现

- **Agentic 更名**：界面、文案与模式值 `agentic`；旧 `localStorage` 值 `agent` 与布局键自动兼容。旧 `AgentWorkbench`/`AgentConversation`/`ToolActivity`/`SubagentActivity`/`transport.ts` 删除，Proposal、工具库、Markdown、计划、产物组件复用。
- **三栏工作区**（`apps/desktop/src/agentic/`）：左栏导航/会话树/设置，中栏会话与 Composer，右栏进度/产物/文件/子任务/地图/预览；列宽可拖动与键盘调整，左栏可收起，右栏可关闭与最大化，状态按查看者保存。Classic 地图实例经 Teleport 停靠右栏地图视图，不重复创建。
- **AG-UI**：运行时把同一原生事件流分为 AG-UI（主，驱动运行）与 AI SDK UI（兼容）两路；AG-UI 事件以 `agui` 类型持久化，`GET /runs/{id}/agui?after=` 可续传；计划、子任务、A2UI 以标准事件补充；`RUN_ERROR` 只含分类后的中文错误。全局 `/events` 不再推送逐字流事件。旧 Run 从 UI chunk 转换。
- **A2UI**：`render_ui` 工具 + 受信目录校验 + `ACTIVITY_SNAPSHOT`；Vue 递归渲染器；动作经声明校验后回到同一会话。
- **会话**：文件夹增删改、移入/移出、拖放、重命名、置顶、排序、删除确认（Run 与事件保留作证据）；异步自动命名使用 Run 的模型配置，人工命名不被覆盖，可显式重新生成。
- **任务视图**：`GET /runs/{id}/tasks` 以 `toolCallId` 为任务，子 Agent 为子任务；`GET /runs/{id}/executions/{exec}/logs/{stdout|stderr}` 分页读取，不跨 UTF-8 字符截断。
- **附件 / @ 引用 / 记忆**：见 16 §6；Composer 支持文件对话框、拖放、粘贴图片、录音附件、@ 选择器、当前选择标签、模型与推理强度、上下文占用环、停止。
- 另修复：CORS 未允许 `PATCH`，渲染进程的会话移动、置顶与记忆编辑会被浏览器拦截（E2E 发现）。

### 验证

| 检查 | 结果 |
|---|---|
| 新增后端集成 `test_agentic_workspace.py` | 9 passed：AG-UI schema 与顺序校验、游标续传、任务视图、自动命名及人工命名保护、文件夹生命周期、A2UI 校验失败重试与成功渲染、未声明动作与错误来源拒绝、记忆 API/工具/有界召回、PNG/Shapefile/GeoJSON 附件与按需读取、引用检索与不存在引用、日志分页、旧 Run 转换 |
| 既有后端测试 | 首次全量 196 passed / 2 failed：旧测试把异步命名请求当作最后一次任务请求；改为排除命名请求后该文件 3 passed。最终全量见下行 |
| 后端全量（最终） | **198 passed** / 253 warnings，300.6 秒（既有 GIS 弃用与测试供应商用量提示）；日志 `artifacts/agentic/backend-full-2.log` |
| 前端 | `pnpm typecheck`、`pnpm lint`（ESLint、ruff、source guard）通过；`pnpm test` 119 passed / 11 files，新增 AG-UI 用例消费后端真实产出的 `tests/fixtures/pydantic-agui.sse` |
| Electron E2E（Vite 开发模式、默认窗口、浅色） | `agent.spec.ts` + `desktop.spec.ts` 2 passed（58.3 s / 1.0 min）。Agentic 用例覆盖真实 HTTP 模型协议、工具与计划、任务详情、自动命名、Proposal/冲突/人工接管/交回、文件夹持久化、@ 引用、记忆设置、补充输入、取消、失败分类、A2UI 渲染与动作回传、工具库 CRUD；Classic 用例覆盖既有完整流程并在 Agentic 右栏地图中显示真实影像与小区 |
| 卫生 | `git diff --check` 通过；无大于 20 MB 的新文件；未发现凭据 |

中间失败如实记录：E2E 首轮因测试模型对非流式命名请求返回 SSE 而命名未完成（测试夹具问题，已按 OpenAI 非流式格式应答）；次轮发现 CORS 缺 `PATCH`（产品缺陷，已修）；A2UI 首轮因对 Vue 响应式代理调用 `structuredClone` 抛错而界面未挂载（产品缺陷，改为 JSON 克隆）。截图 `artifacts/agentic-{http-light,a2ui,progress,settings-memory,light}.png` 已目视检查。

### 未验证与限制

- 未使用真实供应商模型验证本节新能力（自动命名、A2UI 生成质量、记忆写入判断、附件读取策略）；均为受控模型与真实后端/领域数据的协议与集成验证。
- 语音输入只保存录音附件，没有转写；数学公式未排版；推理强度与视觉输入依赖用户在模型配置中声明。
- 未运行 `agent-live.spec.ts`（需要真实模型配置），仅更新其选择器。人工中文输入法、干净安装机仍未验证。

<a id="agentic-feedback-1"></a>

### 2026-11-16 · 用户反馈第一轮（9 项）

仍未提交。决策 D-59/D-60，设计见 [16 §4、§7](16-agentic-workspace.md)。

| 反馈 | 处理 |
|---|---|
| 1 实时语音转文本（SenseVoice-Small） | 后端 `app/asr.py` + `sherpa-onnx 2.0.1`，前端 `agentic/speech.ts` 切句+增量重解码；`resources/tools/setup_asr.py` 下载官方 int8 模型并校验 SHA-256（`7305f790…8e63`），已安装到本机 `%APPDATA%\YZPT`。模型 237 MB，不入 Git |
| 2 数学公式 | KaTeX 0.16.47 + `@vscode/markdown-it-katex` 1.1.2；支持 `$`/`$$`/`\(\)`/`\[\]`/math 代码块，DOMPurify 开启 MathML/SVG 配置 |
| 3 消息对齐 | 用户右侧气泡，Agent 左对齐无气泡 |
| 4 输入框绿框 | 全局 `:focus-visible` 描边不再作用于 textarea/input |
| 5 无项目时可用 | 主页工作区 + `ActiveRuntime` 路由 + 事件流来源切换；右栏“项目”页；主页工具 `list_recent_projects`，A2UI 项目链接可一键打开 |
| 6 工具库表格 | 表格行：图标、名称、来源与描述、启停开关、操作菜单（详情/编辑/检查 MCP/删除）；打开工具库时隐藏右栏 |
| 7 地图被关闭后无法恢复 | 右栏内隐藏 dockview 自带标签栏（含关闭按钮），由右栏标签/导航选择文档并确保文档存在 |
| 8 设置窗口 | 960 px 双栏重设计：分类导航、分组行式表单、凭据与语音模型状态、底部保存/还原 |
| 9 地图/概览跳到 Classic | 地图、概览、作业均在 Agentic 右栏打开，模式不变 |

另修复：Vite 对 CommonJS 插件的默认导出包装导致渲染进程启动报错（`plugin.apply is not a function`，单测环境未暴露）；一处后端补丁因文件为 CRLF 未生效导致项目打开后事件流异常（已改正并由 E2E 覆盖）；补充输入路由前向后端确认运行状态，避免刚取消的运行被误判为进行中。

验证：后端全量 **201 passed / 253 warnings / 311.4 s**（新增主页模式与 ASR 测试；ASR 用 sherpa-onnx 发布的 5.6 s 中文样例真实转写，含“早上…下午”）；前端 typecheck、lint、`pnpm test` **122 passed**（新增公式渲染）；Electron E2E `agent.spec.ts` + `desktop.spec.ts` **2 passed**（1.1 min / 1.0 min），Agentic 用例以 Chromium 伪造麦克风播放中文样例，输入框实时出现转写文本，并覆盖右栏地图/概览、工具库开关；Classic 用例从 Agentic 主页开始，Classic 无项目时仍为开始页。中间失败：A2UI 动作在运行结束前点击会作为补充输入（产品行为正确，测试改为等待运行结束）。截图 `artifacts/agentic-{home,dictation,panel-map,…}.png` 已目视检查。

限制：语音识别只在本机安装模型后可用，打包脚本尚未自动包含模型；伪造麦克风不等于真实麦克风与环境噪声验收；未用真实供应商模型验证主页对话。

<a id="agentic-a2ui-fix"></a>

### 2026-11-16 · A2UI 真实模型失败修复

用户在 `test_projects` 中用 MiniMax-M3.1-Flash 请求“给我随机生成一个柱状图”，三次 Run 均失败并显示“模型请求失败，请检查模型配置与连接”。从项目数据库读取事件后确认原因不是连接：

1. 模型把信封写成 `"version": 1.0`（数字）、把 `version` 放进 `createSurface` 内，或省略外层；校验要求字符串 `"1.0"`，首次调用被拒。
2. 拒绝以 `ModelRetry` 返回，而 Pydantic AI 每个工具默认只允许 1 次重试；第二次被拒即抛出 `UnexpectedModelBehavior`，整轮 Run 失败，且被归入“模型请求失败”。
3. 目录没有图表组件，模型只能用表格替代柱状图。

修复：信封规范化（见 16 §5）；校验失败改为可纠正的工具结果；附件/记忆工具重试额度 3；`UnexpectedModelBehavior` 显示“模型多次给出无效的工具调用”，供应商流内错误（`ModelAPIError`，本次实测出现 MiniMax `internal_error` 500）显示“模型服务返回错误，可稍后继续运行”；新增受信 `BarChart` 与 Button `text`。用户数据库中记录的 11 次 `render_ui` 输入重放：修复前 11 次全部被拒，修复后 9 次通过，余下 2 次（Button 用 `text`）随新增写法通过。

验证：后端新增 4 项回归（真实信封写法、连续 3 次无效后成功完成、错误分类、组件形状变体），`test_agentic_workspace.py` 15 passed，后端全量 **206 passed**；前端 **123 passed**，typecheck/lint 通过；Electron `agent.spec.ts` 1 passed（BarChart 两条比例 100% / 50%）。真实 MiniMax 在隔离配置副本与临时项目中复验：首轮（预算 128）遇到供应商 500 后失败，但未再因 A2UI 中断；限制 6 次请求的复验 **completed**，2 次请求、1 次 `render_ui` 即渲染 BarChart + DataTable + 重新生成按钮。临时副本（含加密凭据文件副本）已删除；用户原项目未被修改。

<a id="appearance-styles"></a>

### 2026-11-16 · 外观：三种风格与字体选择（D-63）

用户要求整体界面更美观、更专业，三种候选风格都保留、可在设置中切换，字体可选衬线/无衬线并可为 Agent 对话单独选择。

| 项 | 实现 |
|---|---|
| 风格 token | `style.css` 顶部按 `data-style`（mineral / ink / graphite）× `data-theme` 定义 6 组完整颜色；新增 `primary`、`rail-*`、`titlebar-*`、`info-soft`、`data`、`progress-fill`、`icon` 与四级圆角、类型尺度 token；组件内字面圆角统一改为 token |
| 墨绿侧栏 | 标题栏与 Agentic 侧栏使用深色 token；侧栏通过局部重定向 `--yz-text/--yz-hover/...` 让内部控件自动适配 |
| 石墨光谱 | 主按钮、文件选项卡为石墨色；命令图标中性墨色；运行脊线与进度条使用植被指数色阶 |
| 字体 | `harmonyos-sans-sc-webfont-splitted 1.1.0`、`misans 5.0.0`、`@fontsource-variable/noto-sans-sc 5.3.1`、`@fontsource-variable/noto-serif-sc 5.3.1`、`lxgw-wenkai-screen-webfont 1.7.0`；按选择动态注入 @font-face，字形分片按 unicode-range 加载，约增加 35 MB 安装体积 |
| 设置 | Agentic 设置新增“外观”页；Classic 后台设置页顶部同一组件：风格、主题、界面字体、对话字体 |
| 持久化 | `preferences.appearance`（后端设置）；`localStorage` 只作启动防闪烁缓存 |
| 原生标题栏 | 新 IPC `app:chrome` 接收当前 token 计算的覆盖色与背景色（仅接受 `#rrggbb`） |
| 结构调整 | 概览指标改为单条分隔指标条；检查器统计改为同一行的分隔条；面板标题去掉大写/字距；属性表颜色改为引用 token |

验证：`pnpm typecheck`、`pnpm lint` 通过；对比度单测扩展为三种浅色风格（含侧栏、标题栏、主按钮文字）全部 ≥ 4.5:1；新增 `tests/e2e/appearance.spec.ts`（切换风格/对话字体/界面字体/主题、侧栏实际颜色、思源宋体实际加载、清除本地缓存后从后端恢复、三种风格下 Agentic 与 Classic 均无页面错误）通过；`agent.spec.ts` 在石墨光谱下通过；`desktop.spec.ts` 在默认风格与墨绿侧栏下通过（墨绿侧栏首轮在后端重启步骤出现一次“后端未连接”页面错误，复跑未复现）。`YZPT_E2E_REVIEW=1` 时该用例另存三种风格截图到 `artifacts/styles/<style>/`；`YZPT_E2E_STYLE=<style>` 可让既有 e2e 在指定风格下截图。

限制：深色模式按测试范围约定未做截图验收；`tests/unit/agent-input.test.ts` 两项失败为既有问题（`homeScope` 未加入 mock，5d5789f 引入），与本次无关。

<a id="settings-controls-keys"></a>

### 2026-11-17 · 统一设置、控件重做与右键/快捷键（D-64）

用户指出推理强度下拉、会话“更多”菜单、模型设置中的开关与分段、记忆页工具栏、处理缓存等控件观感差，并要求合并两套设置、补全右键菜单与 Delete/Esc/Enter 等快捷键。

| 项 | 实现 |
|---|---|
| 设置窗口 | `settings/SettingsDialog.vue`（Reka Dialog + 垂直 Tabs）：模型、记忆、外观、通用（运行环境）、关于（版本、GPU、快捷键表）；标题栏左侧齿轮按钮、`Ctrl+,`、Classic 后台“设置/关于”、命令 `system.about` 均进入此窗口；删除 `AgenticSettings.vue`、`AboutDialog.vue`，侧栏底部设置入口移除 |
| 控件 | 新依赖 `reka-ui 2.11.0`；`ui/YSelect`、`YSwitch`、`YSegmented`、`YNumber`（± 步进、单位后缀、不吸附步长）、`YDialog`、`ConfirmDialog`；推理强度改为无边框选择框；记忆开关改为分组行；处理缓存为分段 + 数字框，内存显示为占用条 |
| Element Plus | `ui/element.css`：输入框/选择框 30 px 高度与焦点环、弹出层圆角阴影与选中勾、数字框步进、开关几何、滑块、对话框、消息提示统一到 token |
| 确认框 | `app/confirm.ts` + `ui/ConfirmDialog.vue` 替换全部 10 处 `ElMessageBox.confirm`；默认焦点在确认按钮，Enter 确认、Esc 取消，删除类为红色按钮 |
| 右键菜单 | 共享菜单增加选中态、Home/End、Tab 关闭，按键不再穿透到下层快捷键；会话、文件夹、排序、工具库行与“添加”改用共享菜单；记忆条目右键停用/删除；文本框与选中文字的剪切/复制/粘贴/全选菜单；Reka 对话框内点击菜单不再被视为外部点击 |
| 键盘 | 会话与文件夹：Enter、F2、Delete、Esc、方向键、Home/End、菜单键；Classic 资源管理器的实验/观测/图层行：同一套按键，图层 Space 切换可见；工具库行：Enter 详情、Space 启停、Delete 删除；记忆：Delete 删除、Ctrl+Enter/Ctrl+S 保存、Esc 还原 |

验证：`pnpm typecheck`、`pnpm lint` 通过；单测 132 passed，2 项为既有 `homeScope` mock 缺失；`appearance.spec.ts` 新增 Ctrl+, 开关、设置窗口内文本右键菜单（全选生效、Esc 只关菜单）；`agent.spec.ts` 新增会话 F2 重命名后 Esc 取消并恢复焦点、Delete 弹出确认且确认按钮获得焦点、右键菜单键盘导航、文件夹右键菜单；`desktop.spec.ts` 改为经后台进入统一设置、Ctrl+, 重开后缓存值保留（1000 MB 不被步长吸附），新增资源管理器 F2/Esc 与 Delete 确认后取消。

限制：在 Element Plus 对话框之上弹出的确认框，键盘焦点可能被其焦点陷阱抢回，鼠标操作不受影响。深色模式未截图验收。

补充（同日）：其余 18 处 `el-select` 全部换成 Reka 版本——`YSelect` 改为泛型（字符串/数字值、空字符串值、禁用项、右侧说明、徽标、色带预览、可清除），新增 `YCombobox`（可输入筛选、远程搜索、允许新建）用于坐标系选择与作物；位于 Element Plus 对话框内时列表挂载到该对话框，避免焦点陷阱关闭列表。按用户要求本次未运行类型检查、单测与 e2e；`desktop.spec.ts` 中坐标系选择的选项名称可能因“推荐”徽标而需调整。

<a id="agent-supervised-import"></a>

### 2026-11-17 · Supervisor 监督三期真实数据导入（A2/A3）

用户明确要求 supervisor 只向应用内 Agent 发送提示词、监督与建议，不代为执行导入；
缺少能力时允许修改 Harness。实际按此边界执行：电脑 UI 进入 Agentic 后，由主页 Agent
打开既有 `2025ycxm`；项目 Agent 盘点数据、创建实验/观测、提交 Job、保存小区并只读核验。
Supervisor 没有调用生产导入接口或运行生产数据写入脚本。

发现缺口：Classic 已有导入，但 Agent 没有实验/观测/导入工具。新增 `data_import` 延迟工具集，
创建/复用实验和自然日观测，提交 RGB/DSM 与矢量掩膜持久 Job，并通过 `Plots.save` 保存
导入小区。Classic 栅格导入复用新的共享提交服务；非 RGB 波段不继承 RGB 语义；保存源角色、
配对组、源路径及大小/mtime 签名；矢量保留源文件族；重复提交/保存复用已有结果，已有小区
或人工草稿拒绝覆盖。补充工具库与运行活动的中文标签。仅重启空闲后端加载工具，未构建 Vue。

真实环境：既有 `npm run dev`、默认窗口/浅色、MiniMax-M3.1-Flash；数据根目录
`E:\develop\plot2phenome_dataset_builder\data\04_2025_yandu_wheat`；项目路径
`C:\Users\14504\Documents\YZPT\2025ycxm`，显示名“2025盐城小麦实验”。
按本次指定的精确 `plot_mask.shp` 导入，备选 big/small/valid_mask 未导入。

| 观测日期 | observation_id | RGB Job | DSM Job | vector Job | 入库结果 |
|---|---|---|---|---|---|
| 2025-03-20 | `01M7JNE4Y0KK8VTF3Z1E1QFQMC` | `01M7JNEJXTDCN1GQ8JMVRY3CWA` | `01M7JNEJS69M29MTM90Z47YM1A` | `01M7JNF0GCY5Q91B0YGS9DCZEE` | 2 栅格 + 1 矢量源；90 小区，revision 1 |
| 2025-04-02 | `01M7JNE4ZB4GKVZME615Y57YRH` | `01M7JNEJP8HC9RE03RNB6TCX6C` | `01M7JNEJVRSSQ24DAVPASFZVN8` | `01M7JNF0HG2T69WTAZH8ZFEYSE` | 2 栅格 + 1 矢量源；90 小区，revision 1 |
| 2025-05-10 | `01M7JNE505QXKHW056QYDBHX3W` | `01M7JNEJQD072FQ746G9SW1FJD` | `01M7JNEJN56AHJFN8R0MH8M5C0` | `01M7JNF0FK1JXYGW7SC63V57TW` | 2 栅格 + 1 矢量源；90 小区，revision 1 |

九个 Job 全部 `succeeded`。实验 `01M7JNDXCP5XGDCT7TH213BM9P`（`YC2025WHEAT`、小麦），
三次观测均使用既有 RGB 主传感器；DSM 数据集独立标记 `role=dsm`。
Agent 的 `read_observation`、`read_workspace_context` 与原生只读汇总相互核对：
270 条观测小区记录、90 个去重编码；`320902YC2025WHEATF01P001` 至 `P090` 的原始属性
`id` 1–90 跨日期映射一致。导入要素无顶层 id，因此原始 ID 保留在属性 `id`，没有伪造
`source_feature_id`。核验执行 ID 为 `01M7JNJ315H2DD17EKV9F55Y2V`，所属 Run
`01M7JND4XTT7ND7251PK8W5K1D`；脚本、stdout/stderr 和执行清单留在项目 `results/agent/`。
六幅源影像与主 shp 的大小/mtime 和提交签名一致；工作区产生 COG 和三份保留的矢量源副本。
Supervisor 在 UI 查看了真实工具返回（包括 2025-05-10 的 3 数据集、90 小区、revision 1）
和 Agent 最终验收表。

检查：新增导入回归 3 项、GIS 9 项、工具库 5 项均分轮通过；覆盖中文路径、真实 COG 像元/
nodata、角色、Job/产物归属、去重、源文件族保留、自然日歧义和草稿防覆盖。
相关 `ruff`、前端三文件 ESLint、`git diff --check` 通过。
`pnpm typecheck` 被未修改的 `PlotInspector.vue:121` 回调类型错误阻塞
（`string` 回调不兼容 `string | number`）；没有为检查 Vue 运行构建，也没有提交/推送。

限制：DSM 垂直基准/单位未确认，未做像素级配准与株高/表型测量验收；
03-20 与矢量保留源的 CRS 含 unknown vertical 的复合定义，水平为 UTM 50N。
运行期间界面出现 `Unexpected token '<'` 的 JSON 提示；未发现导入 Job 失败或数据缺失，
该界面提示未在本次定位修复。`read_observation` 的既有有界元数据投影仍省略角色和字典式
波段列表，本次角色由 `read_import_context` / 原生只读汇总核对。

<a id="backend-json-transport"></a>

### 2026-11-17 · 反复弹出“后端未连接”的回归修复

用户反馈的是重复错误消息，现场状态栏仍为“就绪”，观测读取正常。真实 Electron
专项测试复现 JSON PUT 失败：前次端口更新修复用 `new Request(newUrl, request)`
重建请求，`Request.body` 被作为 ReadableStream 上传；Chromium 对本机 HTTP/1
服务报 `ERR_ALPN_NEGOTIATION_FAILED`，外层统一转换成“后端未连接”。Node 单测
未覆盖该浏览器行为，因此此前单测通过不足以验收此修复。

`api/client.ts` 现在先将参数请求体保留为 ArrayBuffer，再显式复制 method、headers、
signal 等请求选项并更新端口与 token，写请求只发送一次。`authorizedFetch` 不再给
旧绝对地址重复拼接 origin；取消和请求构造错误不再误报断线，网络错误保留原始 cause。
大影像继续只传路径，不通过渲染进程上传。

检查：4 项 transport 单测、真实 Electron `connection.spec.ts`、`pnpm typecheck`
与相关 ESLint 通过。专项测试在独立临时设置目录中实际中断测试后端，验证旧客户端/
旧绝对地址在端口变化后可用、页面重载后连续 GET/PUT/POST 成功；未操作生产导入。
修正前专项测试捕获上述 ALPN 错误，修正后同一测试通过。生产窗口最后检查期间电脑
锁屏，未继续自动化界面操作。未构建 Vue、未提交或推送。

另复跑既有 `presentation.spec.ts`，时间线/RGB 预览与小区读取步骤通过，但点击地图中心
选中测试小区仍得到 0（预期 1）；该综合选取断言仍待排查，不将其列为本轮通过项。

<a id="import-presentation-fixes"></a>

### 2026-11-17 · 导入显示修复与提交前复验

针对用户反馈补齐实际显示链路：时间线节点与对应观测卡片共享网格列；缩略图按 RGB
语义优先选择，DSM 默认置于其他栅格下方，不再由 Job 完成先后决定。Agent 新工具
`arrange_observation_rasters` 校验该观测完整影像 ID 集合后持久化上下顺序，并发送
`domain.changed`；小区保存也发送版本事件，前端在无人工草稿冲突时刷新已保存小区。
复合 WKT 通过 JSON `/crs:resolve` 解析水平投影，原始完整坐标系定义保留在数据中。
状态栏提取 WKT 名称并限制宽度；完整定义保留在详情与悬停提示中。

生产数据由应用内 Agent 调整三次观测的 RGB/DSM 顺序，未重复导入或替换几何；界面
曾核对 R03 的 90 个小区并选中 P045。后续只读核验执行 `01M7JQBZN8BXJ0TPJ53SQK2GQC`
（Run `01M7JQAW58MHBYJRQ32ZV3CCK2`）正常完成，记录 270 条观测小区、90 个去重编码、
空/无效几何与缺失原始 ID 均为 0，跨日期编码对应关系一致。

提交前定位上述综合测试失败：地图在概览标签后方隐藏时消耗了首次定位标志，显示后
仍停在大范围视图。现在等待非零视口，再在 ResizeObserver 更新尺寸后执行首次定位；
测试等待定位完成后点击实际小区。`presentation.spec.ts` 已通过时间线对齐、实际 RGB
预览解码、复合 CRS 小区加载和点击选中，覆盖了前一节保留的失败记录。

本次复验：相关后端 41 项、前端 5 项通过；`pnpm typecheck`、相关 ESLint/Ruff 通过；
综合显示 E2E 通过，连接专项 E2E 已在 JSON 请求修复后通过。原先的 PlotInspector
回调类型错误也已修正。没有运行 Vue 构建、深色/窗口尺寸矩阵或生产数据导入脚本。
DSM 垂直基准、像素配准和农学准确性仍未验收。

<a id="grid-parallelogram-transforms"></a>

### 2026-11-17 · 网格小区：平行四边形与中心变换

F-PLT-01/F-PLT-04 的 Classic 增量，沿用 A1/A3 共享小区草稿与保存契约。
矩形模式保留，新增连续三个顶点的平行四边形框选；实时预览与生成复用同一几何函数。
增加地块/小区内边距、各小区中心的 X/Y 缩放与错切、逆时针旋转，以及地图 X（东）/
Y（北）平移；斜边的内边距与行列间距按垂直地面距离计算。正内边距收缩、负值扩张；
顺序、单位与局部坐标轴定义见 [05 §5](05-gis-map.md#5-矢量与小区编辑f-plt-04)。
无效参数清空旧预览与尺寸并禁用生成；生成操作提供重置变换，参数随既有偏好保存，
不改变已有小区。没有修改 API/OpenAPI、数据库结构或新增 Agent/MCP 工具。

验证：`pnpm test` 的 162 项前端单测通过，其中几何测试 28 项覆盖斜地块、正负边距、
垂直间距、中心保持、变换组合与退化参数；`pnpm typecheck`、`pnpm lint` 和
`git diff --check` 通过。全量测试曾暴露既有 Agent 输入测试 mock 未保留 `homeScope`
等导出，已改为保留真实模块导出的局部 mock，两项输入重试测试恢复通过。

`pnpm test:e2e desktop.spec.ts` 在默认窗口、浅色模式通过：使用临时中文路径影像，
实际点击框选、切换平行四边形、调整全部参数、验证无效边距恢复和重置，校验生成几何
与预览计算一致（原生 CRS 往返容差为亚毫米级）；继续验证保存、撤销/重做、裁片、
跨观测沿用、后端重启与应用重开，重开后网格参数一致。截图检查确认形状与
参数分组。测试影像是确定性合成样例，不代表真实田间标注精度；地面单位换算采用
局部 Web Mercator 比例，未新增大范围测地或任意四边形能力。未运行 Vue 构建，未提交/推送。

<a id="classic-map-navigation"></a>

### 2026-11-17 · Classic 指北针、卷帘、旋转与量测结束

按用户要求增加 Classic 指北针（随视图旋转、方位角、点击朝北）、按住 V 左键拖动
临时旋转和常驻旋转工具；V + 左/右方向键以 5° 调整。旋转不改变小区几何或原工具，
角度纳入前后视图与工作区保存。修复恢复工作区时观测切换先清空已读取视图的问题，
现在在观测加载完成后恢复相机。旧视图无角度时使用 0。

卷帘入口位于影像 Ribbon 和地图右下：当前观测至少两幅栅格，支持选图、交换、左右/
上下方向、拖动与键盘调整。使用原地图的渲染裁剪，旋转后分隔线仍沿屏幕方向；
临时显隐/顺序不写回图层样式，切换模式还原展示、切换观测结束对比。

用户追加反馈距离量测右键弹出地图菜单。现对量测右键单独处理，右键/Enter 结束
当前草图；右键不增加顶点，不足最小顶点数时取消，结果保留到下次量测/退出工具。
Esc 取消未完成草图，无草图时退出量测，普通地图右键菜单保留。

验证：166 项前端单测、`pnpm typecheck`、`pnpm lint`、`git diff --check` 通过。
默认窗口、浅色模式下 `pnpm test:e2e map-navigation.spec.ts desktop.spec.ts` 两项通过，
覆盖真实临时中文路径 GeoTIFF 导入、V 旋转时绘制/选择/草稿不变、朝北/历史/页面重载、
卷帘端点的实际像素变化、分隔线拖动/横向/交换、图层样式保留、输入和模式切换保护，
以及距离/面积右键结束、未完成量测取消和普通右键菜单恢复。既有 Classic 全流程
继续覆盖网格、编辑、保存、沿用观测、后端重启与应用重开；原空白地图右键测试点
移开了新增指北针控件。已检查 `artifacts/classic-map-swipe.png` 的实际界面。
测试影像为有界合成样例，未把卷帘展示当成田间影像配准验证。未构建 Vue，未提交/推送。

<a id="m5-m6-phenotyping"></a>

## 2026-11-17 · M5/M6 双模式测量与分析

本轮交付 Classic / Agentic 共用的参数解析、覆盖度/ExG与光谱指数、穗数ONNX、安全波段公式、分区统计、Recipe、筛选统计、地图证据、PNG和DOCX报告，并为Harness补充按需科学工具、prompt与两项Skills。详细口径、API、代码位置及未迁移旧算法见 [17](17-m5-m6-phenotyping.md)。

使用“2025盐城小麦实验”隔离副本完成两观测各6小区、36条测量、六类分析和报告；源数据库SHA前后一致。MiniMax真实工具分析成功；穗数真实单小区CPU验证成功但农业准确率未验。新增模块、相关模型库/命令/地图、类型/lint和默认浅色单窗口E2E定向通过，报告逐页渲染检查完成。不跑完整测试、不构建Vue、不做深色或尺寸矩阵，未提交/推送。用户已确认旧版无标定依据的经验公式保留为待标定，本轮使用已实现主线。

<a id="m5-m6-migration"></a>

### 2026-11-17 · 旧模型、点云与栅格回归补齐

后续按用户要求迁移五个旧学习权重并保留倒伏阈值方法，补齐点云结构候选与样本到栅格回归。Classic / Agentic 共用持久 Job、事务发布和结果；Harness 新增六个工具及三项 Skills。经验公式继续待标定。实际输入、科学限制、CPU 回退及导出环境事件详见 [18](18-m5-m6-migration.md)。

真实盐城 RGB 完成五模型数值对拍、六类操作的 API/Job/发布验收；现有田间 LAS 完成导入、单位检查和计算；真实 RGB/DSM 回归输出完整派生网格 COG，保留负验证 R²。MiniMax 实际加载科学技能并创建成功归属 Job，联合验收源数据库 SHA 不变。定向旧模型10项、点云8项、回归8项、工具/MCP2项与默认浅色单窗口 E2E 1项通过，类型/lint/source guard 同步检查。不运行全量测试、不构建 Vue，未提交/推送。

<a id="demo-mode"></a>

### 2026-11-17 · 真实数据自由演示

用户确认真实数据自由演示（D-65）。起始页与标题栏提供入口，常驻演示栏切换七个真实场景；使用独立文件副本，可重置、重开和退出返回原项目及界面模式。原生执行及算法仍复用既有服务与 Harness，不伪造结果或回答。真实种子约98 MiB、120文件，保留两观测、12条不同短码小区记录及科学成果；四张真实栅格窗口逐块像元和逐波段掩膜一致，个人历史与凭据不带入。

后端5项定向检查、真实生命周期/1371条AG-UI回放及默认浅色单窗口E2E 1项（36.4s）通过，源数据库和全部种子文件哈希不变。前端类型、局部lint/模板及API生成通过；不跑全量测试、不构建Vue或新安装包，未提交/推送。详细资源、路径与证据见 [19](19-demo-mode.md)。

<a id="nov17-staged-delivery"></a>

### 2026-11-17 · 导入复盘、技能自建与工作区分步交付

按导入监督对话复盘补充 data-import、适配导入的 create-skills、源目录/头信息读取与导入摘要核验；Agent 可在运行中通过工具库共享服务登记项目技能，保留修订冲突、历史和停用状态，新技能下一 Run 加载。[20](20-import-skills.md)记录来源、流程、Prompt与未验证项。没有改动2025ycxm真实项目数据。

用户随后明确授权工作区全部改动分步提交并推送。代码分组为：

- `60db7db`：导入 Skill、源目录盘点与导入核验工具。
- `23a7f02`：技能创建器及项目技能注册。
- `4cbf291`：表型测量、统计报告、旧学习模型、点云及栅格回归的共享后端、Harness/MCP和6个LFS模型。
- `6fd71f6`：独立真实数据演示生命周期、准备工具与打包资源处理。
- `2efc18b`：Classic/Agentic科学结果、底图和演示导航、生成API类型及UI检查用例。
- 文档另作一次提交；远端同步结果以Git推送后的对账为准。

提交前复验：相关后端109项通过（含导入、技能库、测量/统计/表达式、旧模型、点云、回归和演示）；相关前端两文件9项通过；typecheck、改动范围ESLint/ruff和源码卫生检查通过，重新生成OpenAPI/TS类型。存在依赖弃用警告，没有测试失败。6个新增ONNX均以LFS指针提交，真实影像、演示种子及验收产物不入Git。

本次提交检查没有重跑真实模型自主导入、GUI/E2E、Vue构建或安装包；17/18/19中的早先实测保持其原有范围，不把本次定向检查称为全量平台或农业准确率验收。

<a id="agent-classic-navigation"></a>
## Agent 创建实验的 Classic 同步与页面入口（2026-11-17）

只读核对用户当前项目数据库：“2025邓州玉米试验”及其 8 期观测已保存；故障位于前端列表同步。原 Agent 元数据写入没有列表失效事件，导入完成只刷新影像和统计，Classic 因而继续显示旧实验列表。

- 实验/观测/传感器增删改与层级失效事件同事务持久化；共享工作台收到事件后刷新列表，恢复订阅和切回 Classic 时补读。保留当前选择，异步响应校验项目身份。
- Harness 新增 `show_classic_page`，提供持久化的 `ClassicLink` 按钮。服务端检查真实对象及归属；用户点击时再次校验，定位到目标文档，沿用未保存编辑保护；不创建后续 Run。实验 EntityLink 的概览定位也已补齐。
- 按用户视觉反馈，入口使用内容宽度的浅色按钮、页面图标和右箭头，移除整行外框与下划线。

验证：导入/Agentic 后端 19 项、新增后端 2 项、工作区后端 9 项通过；现有前端 189 项和新增导航单测 9 项通过。Electron 开发模式定向 E2E 通过列表实时更新、不抢选择、Agent 生成按钮、概览/地图定位与无新增 Run；最终按钮外观再次定向截图核对。typecheck、ESLint、ruff 和源码卫生检查通过。未修改真实项目数据，未构建 Vue 或安装包，未提交/推送。受控模型测试验证协议与工具链路，不代表本轮重新验证了真实供应商模型自主导入。

## Classic 入口 Harness 恢复优化（2026-11-18）

只读复盘真实 Run `01M7N0PBSKDJPDJH0J4C2EN34A`：单个按钮首次成功，随后自由生成整组 A2UI 产生 28 次 render_ui、17 次错误，耗时约 312 秒。已加入类型化批量入口、服务端页面选择器、分页导航目录、结构数组归一化、字段级错误恢复、技能与每轮提示词；不存在的观测 ID 返回可恢复重试。最终真实 MiniMax 同场景复验生成 27 个入口，只用 2 次模型请求、1 次工具调用、零错误，约 10.47 秒；源项目与副本业务数据不变。自动化范围、两次探测暴露的额外问题及证据路径详见 [21 · 导航 Harness](21-navigation-harness.md)。未构建 Vue、未提交/推送。

## 附件图片读取、统一卡片与第三方预览（2026-11-18）

只读复盘用户最近的附件 Run：`view_attachment_image` 原先将 PNG 放在工具返回值里，Harness `ToolOutputLimits` 把它序列化为约 150 万字符的 Base64 后截断，模型未收到图片。现改用 `ToolReturn.content` 传递多模态输入，工具返回值只保留摘要。大图片受控回归和当前 MiniMax 的真实图片文字读取分别通过，公开 AG-UI 不再包含图片 Base64；PDF 页面也可通过视觉工具按页读取。

用户气泡与输入框共用 `AttachmentChip`，共享缩略图、格式与大小，历史消息不显示删除按钮。预览目标切换和图片请求增加过期响应保护。

按用户要求采用 GitHub 现有组件，不自行实现 Office/PDF 渲染器：

- [vue-office](https://github.com/501351981/vue-office)：`@vue-office/docx@1.6.3`、`@vue-office/excel@1.7.14`，显式使用 Vue 3 ESM 入口，Word 保留文档呈现，Excel 使用组件自带只读表格与工作表切换。
- 初次接入 [vue-pdf-embed](https://github.com/hrynko/vue-pdf-embed) `2.1.2` 与 `pdfjs-dist@4.10.38`；后续已按下节改用 PDF.js 官方连续阅读组件，移除该 Vue 包与自制翻页按钮。worker、CMap、标准字体继续本地提供，不依赖 CDN。
- TXT/Markdown/CSV/TSV/JSON 等按文本显示，保留 UTF-8、UTF-16、GB18030 解码。音视频使用 Chromium 原生控件。后端仅提供鉴权后的附件内容，单文件预览上限 25 MB；大栅格仍走原有降采样图像预览。新增的原生 Office 文本抽取仅服务模型工具，不作为界面渲染器。

验证：相关后端 20 项通过、1 项真实模型门控默认跳过；开启门控后真实 MiniMax 1 项单独通过。前端单测 203 项、typecheck、lint、源码卫生检查通过。默认浅色单窗口 Electron E2E 通过，覆盖 Word 内容、Excel 工作表切换、PDF 文字/翻页、本地 CMap、WAV 元数据、两处附件卡片以及阻断外网后的预览；未构建 Vue、未生成安装包或验证干净机器。开发服务可用 `YZPT_E2E_PORT` 隔离测试端口及 Vite 缓存。

限制：旧版 `.doc`、加密 PDF 暂不支持；XLS 已按上游要求启用对应解析选项，但本轮桌面 E2E 使用 XLSX。音视频的具体编码兼容性取决于 Chromium，本轮实测 WAV。扩展检查中 `test_events_survive_backend_restart` 仍失败：它假定首个事件是手工发出的 `job.updated`，当前工作区创建时已有事件；本轮未修改该测试及其事件持久化实现。真实项目数据未改动，未提交/推送。

### 2026-11-18 · PDF 复制、连续滚动与预览容器重排修复

按用户实际反馈补验：之前仅检查 PDF DOM 中存在文字，没有验证真实拖选与系统剪贴板；应用 `body { user-select: none }` 阻止文字选择。现使用 [PDF.js](https://github.com/mozilla/pdf.js) 官方 `PDFViewer` 连续阅读组件，启用文字层与选择样式，移除自制分页按钮及 `vue-pdf-embed` 依赖。多页渲染、滚动、选择/复制及页面缩放由官方查看器处理；容器宽度变化重新应用 `page-width`，保留连续阅读结构。

Excel 仍使用 vue-office 的只读组件。通过 `ResizeObserver` 将容器尺寸变化转发给该组件已有的 resize 重排处理，原地更新画布，不重建工作簿；保留当前工作表。PDF 的 observer 在切换附件时释放，异步加载和销毁均处理失效状态。

默认浅色、默认窗口下 Electron E2E 通过：侧栏调整与最大化/还原后 Excel/PDF 实际画布宽度随之变化，Excel 当前工作表保持；PDF 两页连续滚动，无自制翻页按钮；真实鼠标拖选后 Ctrl+C 并核对 Windows 系统剪贴板内容。另对用户之前上传的真实 PDF 副本验证选择和 Ctrl+C，原文件只读、未改动。typecheck、lint、源码卫生检查、203 项前端单测通过。未运行 Vue 构建、未提交或推送；前节列出的既有持久化测试失败未在本次修改范围内。

## 开发者模式（2026-11-18）

按 D-66 增加开发者模式：设置“通用”页开关，标题栏入口与 `Ctrl+Shift+D` 打开开发者面板，含 Agentic 日志、后端日志、主进程日志与运行环境四页；DevTools 由主进程按开发者模式状态放行（按钮、`F12`、`Ctrl+Shift+I`），关闭开发者模式时同时关闭 DevTools。`GET /api/v1/logs` 新增 `limit`（1–5000）并返回文件名与日志目录；主进程日志按字节截取尾部，不整体读入。

验证：新增后端日志尾部 1 项、前端单测 3 项通过，前端单测共 210 项、typecheck、lint、源码卫生检查通过；默认浅色、默认窗口下 Electron E2E `developer.spec.ts` 通过（开关前 DevTools 被拒绝、四页可见、DevTools 打开/关闭、快捷键、重载后保持开启、中文路径）。

限制：Agentic 日志展示后端持久化的 Run 事件，不另行记录模型原始请求/响应；面板为模态窗口，查看时不能同时操作主界面，需要并排观察时使用 DevTools 独立窗口。

### 2026-11-18 · 开发者模式补充

开发者模式下：会话列表右键可复制 Session ID；每条 Agent 回答下方显示 Session ID（可复制）、Token 消耗（总量与输入/输出，K/M/B 单位、最多两位小数，悬停显示缓存命中与请求数）和打开该 Run 的 Agentic 日志入口；开发者面板可移到单独窗口（同一渲染进程入口的 `#developer` 路由，轮询项目与全局快照），已分离时入口与 `Ctrl+Shift+D` 聚焦该窗口并切换到对应 Run，主窗口关闭或关闭开发者模式时一并关闭。

验证：本地受控模型夹具下的 E2E（复制 Session ID、Token 显示、打开 Run 日志、分离窗口与选择同步）在改为 K/M/B 格式前通过；之后的 Token 格式化、事件时间列与类型标签换行调整按用户要求未再运行测试。


### 2026-11-19 听写可用性修复

- SenseVoice 模型已下载并校验，安装到当前 macOS 应用配置目录；安装脚本默认使用 Electron 的平台配置目录。Windows 打包时会校验并包含已安装的语音模型；未安装时明确提示且不声称安装包含模型。
- 录音按实际采样率上传，保留语音起始缓冲，限制中间结果积压；录音期间保护输入文本并替换选中内容，麦克风错误显示中文原因。未安装模型时焦点恢复或定时刷新状态。
- macOS 本机真实模型通过中文样例转写测试，Electron 使用注入的中文音频验证录音、增量转写、选区替换和停止。自动化的模拟麦克风在当前环境返回静音；真实麦克风、现场噪声和 Windows 安装包尚待实测。

## 2026-11-20 · Agentic 首页及会话后续推荐

- 新增只读推荐接口和首页／对话末尾气泡。已接入模型选择、主页隔离、分支校验、数据变化合并刷新、局部重试和失败任务的新一轮发送。协议和点击行为见 [16 · 当前任务推荐](16-agentic-workspace.md#10-当前任务推荐)。
- macOS 默认窗口、浅色模式下，以真实项目副本和当前配置的 `deepseek-flash` 完成首页点选、保留已有草稿、成功后的铅笔编辑、发送新一轮，以及失败后的推荐。第二轮刻意选择副本内无法连接的测试端点，失败后切回真实模型生成排查建议。原项目数据库与供应商设置未用于写入。
- 在该次复验中，首页、成功后、失败后各返回 4 条，各用 1 次推荐模型请求，后端耗时依次为 10.1、24.5、24.5 秒。对照源库核实 R02 有 120 条小区记录、2 个数据集，R01 有 81 条、1 个数据集，已保存表型测量为 0 条。失败后有建议明确指出模型服务错误，并提出保留已有结果、使用当前模型重试。耗时属于这次实测。
- 首次实测发现 DeepSeek 默认思考模式拒绝强制调用结构化输出工具，已改用 Pydantic AI 提示式结构化输出和本地校验。错误场景实测促成了单独的失败事实引用。引用校验能核对对象与能力，可见请求的农学措辞仍依赖模型。
- 受控 Electron 回归在空项目新增试验后看到推荐自动更新，原草稿保留，点铅笔后文本插入光标位置。后端覆盖引用过滤、部分有效结果、作用域、可见分支、并发失效与生成失败；前端覆盖新一轮发送、草稿附件隔离及双击去重。
- 定向后端测试 45 项、前端单测 248 项、3 项受控 Electron 回归和 1 项真实模型 Electron 用例通过，类型检查与 lint 通过。
- 验收范围为 macOS 开发模式；Windows 安装包及其他供应商未在本轮实测。扩展回归中的历史标题测试期望异步响应仅含 `scheduled`，现行响应另含 `session: null`，同一用例在改动前的 `28adef6` 复现。

## 2026-11-20 · Agentic 成果交付与脚本校验

- 只读检查「两套表型结果汇总」的运行记录。一次登记因 Python 第 61 行第 24 列多余缩进失败。另两次原生执行成功，分别返回 42,856 和 226,613 字节的有效 JSON，旧逻辑将 32 KiB 的 stdout 预览截断当成校验失败。三份源码均低于旧的 60,000 字符上限。
- 登记编译反馈包含文件名、行列和具体原因。移除源码字符上限，运行日志与完整 JSON 结果独立保存。脚本支持从会话草稿按哈希登记，较大结果可分页读取。
- 普通对话和历史文本回放默认隐去常见内部标识，用户明确索要时可显示。对话中的成果按钮按实际保存的类型和对象解析，点击进入 Classic 的指定成果集合、测量结果或作业。成果集合详情显示保存时间、观测范围、测量数和来源作业。Agent 可直接读取保存的成果集合范围。
- Agentic 采用官方 Harness 文件读写、搜索、局部替换和差异事件。对话内可展开差异并在右栏编辑完整草稿。代码草稿、版本检查和上游工具来源见 [13 §8.2](13-agent-harness.md#82-会话代码草稿与差异审阅2026-11-20-增量)。
- 只读回放原会话的 179 条文本事件，确认隐藏五处不同的内部标识，保留观测日期、公开观测代码和测量数值。Windows 开发模式下，受控模型 Electron 回归覆盖精确成果及来源作业跳转、草稿差异、编辑保存与版本冲突保留。定向后端测试覆盖超过旧源码上限的大脚本和超过 226,000 字节的完整 JSON 结果。

## 2026-11-20 · 受管后端修订与 Mermaid 恢复

- 真实株高任务通过原生 Python 命令直接修改了 `height.py` 和相关测试。该路径只记录原生执行活动，会话中没有代码差异事件。工作树里的既有修改可从 Git 基线查看。新修订通过会话草稿产生持久差异，并由桌面监督器应用。[Harness 受管修订](13-agent-harness.md#83-后端源码修订与重启2026-11-20)
- 原会话第二张 Mermaid 流程图第 8 行并列了两条独立连线，缺少分隔。渲染器按解析错误位置补充分隔后重试，保留原始文本。以真实会话的图表验证两张图可渲染，受影响的图保留全部 11 条连线。
- Windows 隔离 Electron 验证使用受控模型、真实 Python 服务和中文路径项目。一次修订通过定向 pytest、重启并恢复项目，另一修订因指定测试失败回滚到上一个可用源码版本，桌面重新连接。差异卡、Mermaid 对话和原 Agentic 流程的 Electron 回归通过。后端定向测试 12 项、前端定向单测 15 项通过。

## 2026-11-21 · 11-19 至 11-21 Agent 改动审阅与修复

- DeepSeek 端点改用 Pydantic AI `DeepSeekProvider` 的模型档案，由框架处理 `reasoning_content` 回传与恢复会话的工具调用补字段、思考模式下的强制工具选择限制和 `max_tokens`；保留用户填写的 API 地址。其他 OpenAI 兼容端点与 MiniMax 不变。
- `read_web_page` 改用 Pydantic AI `web_fetch` 转换 Markdown（压缩响应、标题实体解码），新增 `pydantic-ai-slim[web-fetch]` 依赖。按 D-67 允许私网与本机地址（兼容代理 fake-IP 的 198.18.0.0/15），云元数据地址仍拦截；站点图标下载同样不再限制私网。返回字段不变，仅不再取页面 `<link rel=icon>`。
- 永久删除（`delete_files`、`code_delete_file`）改用框架工具审批，删除原提示词正则授权：运行以 `waiting_approval` 结束，对话显示确认卡片，`POST /agent/runs/{id}:approve` 以 `DeferredToolResults` 续跑；拒绝时模型收到拒绝结果，未确认而发新消息时该调用记为 `not_approved`。进度面板显示“等待确认”，处理后原运行置为已完成。
- 修复两个并发问题：不同数据库在两个线程同时执行 alembic 迁移会互相串连接（`no such table: main.plot` / `KeyError: 'script'`），迁移改为进程级串行；外观、地图、附件、办公成果 E2E 在点“创建”后等待 `.conversation`（主页已存在），未等项目真正打开，改为等待 `.agentic-workspace:not(.home)`。地图 E2E 在初始适配动画与视图保存完成前开始操作，导致返回上一视图后栅格低于 `minZoom` 不显示，改为先等待已保存的适配视图。
- 修正 3 个过期的后端测试：标识过滤合并相邻增量后按完整文本校验分页回放；只读分析工具清单加入 `read_phenotype_result_set`；标题接口响应含 `session: null`。`CodeEditor.vue` 改用 CodeMirror `EditorState.lineSeparator` 保留 CRLF。
- 验证：后端全量 440 通过、2 跳过；前端 22 个文件 263 项单测、typecheck、lint 通过；Electron E2E 21 通过、7 跳过（需私有演示数据或 MiniMax 的用例），0 失败，新增确认卡片 E2E 覆盖确认与保留。真实 DeepSeek（`deepseek-flash`、`deepseek-v4-pro`）在线验证：思考模式多步工具调用、去思考内容恢复会话、结构化输出、审批拒绝与确认续跑全部通过；应用内用真实 DeepSeek 跑通推荐用例与永久删除确认流程（使用临时配置与项目副本，未写入原配置和项目）。真实网页读取验证了农业农村部、中国政府网、中国农科院、Python 文档与维基百科。

## 2026-11-21 · 联网搜索结果跑偏修复（D-68）

- 会话 `01M7YC98JVSVXQEBDE7CQN7K1W` 中，模型给出的检索词正确，但 `search_web` 返回的 Bing RSS 结果与查询无关（“Gemini” 返回澳大利亚人、“Gemini 4 Pro benchmark announcement blog.google” 返回语言教学与香港鱼档新闻）。复现确认 `bing.com/search?format=rss` 对自动请求结果不稳定，“水稻 株高 无人机” 在各种参数组合下均无相关结果。该实现自 `ec7fa17` 起即为 Bing RSS，仓库历史中未接入过 DeepSeek 搜索。
- `search_web` 改为：有启用的 DeepSeek 档案与密钥时调用 DeepSeek Search API（`ori_question` 传本轮问题，返回摘要、发布时间、站点图标与排序分数）；否则使用 Pydantic AI `duckduckgo_search_tool`（新增 `duckduckgo` extra）。移除 Bing RSS 解析代码。查询长度上限按 DeepSeek 接口改为 128 字。
- 验证：同一组查询下 DeepSeek Search API 0.4–0.6 秒返回相关结果，DDGS 回退 3–14 秒且相关；以原会话提示词用真实 `deepseek-flash` 重放，14 次搜索全部相关，并读取 Google 官方博客页面后给出带链接的时间线（46.6 秒）。后端定向测试覆盖请求体、结果映射、错误提示和无密钥回退。
