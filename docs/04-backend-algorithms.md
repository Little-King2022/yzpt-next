# 04 · 后端与算法服务

2026-11-17 增量：已新增 `phenotyping`、`analysis`、`report` 持久 Job、真实测量/Recipe及双模式入口。服务位于 `services/phenotyping.py`、`services/analysis.py`，REST 位于 `science_api.py`，Agent/MCP 复用同一边界。新增范围、数值口径、真实数据证据和未迁移算法以 [17](17-m5-m6-phenotyping.md) 为准；下述 2026-11-16 段落保留为历史。

2026-11-16：本文包含已落地基础和待开发的算法契约，不能把整张 API/作业表当成现有能力。当前真实 Job 类型是 `import`、`vector_import`、`vector_export`、`preprocess`、`auto_label`；通用算法注册、测量、报告、训练与 Agent 仍按 A0–A7 实现。现有路由以 `backend/app/api.py` 与生成的 OpenAPI 为准。Agent 专项契约见 [13-agent-harness.md](13-agent-harness.md)。

## 1. API 总览（REST，前缀 `/api/v1`）

| 资源 | 主要端点 | 说明 |
|---|---|---|
| `health` | `GET /health` | 版本、GPU/CUDA 信息、工作区状态；握手用 |
| `workspace` | `POST /workspace/open`、`POST /workspace/create`、`POST /workspace/close`、`GET /workspace` | 项目 = 工作区 |
| `projects / experiments / observations` | CRUD + `GET /experiments/{id}/observations` | 带属性继承解析：`GET .../effective-params` 返回合并后的有效参数 |
| `fields / plots` | CRUD、`POST /plots:batch`、`GET /plots?observation=…&bbox=…`（GeoJSON） | 几何以 GeoJSON 收发；批量保存走事务；编码由后端生成（06 §4） |
| `datasets` | `POST /datasets:import`（返回 job）、`GET /datasets`、`GET /datasets/{id}/info`、缩略图 | 导入=转 COG 的 Job；影像/点云/表格/矢量统一登记为 Dataset |
| `tiles` | `GET /tiles/{dataset}/{z}/{x}/{y}.png?bands=&rescale=&colormap=&expr=` | rio-tiler；支持波段组合、拉伸、色带、波段表达式 |
| `algorithms` | `GET /algorithms`、`GET /algorithms/{id}`（含 manifest/JSON Schema） | 算法库 |
| `jobs` | `POST /jobs`、`GET /jobs`、`GET /jobs/{id}`、`POST /jobs/{id}:cancel`、`GET /events`(SSE) | 统一任务 |
| `results` | `GET /plots/{id}/measurements`、`GET /measurements?observation=&params=` | 小区级表型指标（分区统计 / 逐小区算法结果） |
| `analysis` | `POST /analysis/correlation`、`/analysis/regression`、`/analysis/trend` | 同步小计算可直接返回；大计算走 job |
| `reports` | CRUD、`POST /reports/{id}:generate` | 报告生成也是 job |
| `export` | `POST /export/map`（接收前端合成的 PNG + 元信息，生成 PDF 等） | 05 §7 |
| `settings` | `GET/PUT /settings`、`GET /about`（版本）；`GET /models` 模型库 | §7 |

约定：时间一律 UTC ISO-8601；ID 用 ULID 字符串；分页用 `limit/cursor`；错误一律 RFC 7807；所有写操作记审计日志。

## 2. 服务内部分层

```
api/(路由,仅做参数校验与序列化) → services/(业务编排) → db/(仓储) · gis/(空间) · jobs/(任务) · algorithms/(插件)
```

- 这是逐步演进的分层目标；当前实际是 `api.py`、`core.py`、`db.py`、`jobs.py` 等模块。只抽取本次需要的业务服务，不把全库目录迁移设为接入 Agent 的前提。GUI/Agent/MCP 共用服务，UI command 保留在界面层。
- SQLite 开 WAL；写入由单一连接池串行化；长事务禁止在请求线程里做影像处理。
- 影像/点云等 IO 密集的逻辑**只出现在 `gis/` 与算法里**，不渗入路由。

## 3. 任务系统（Job）

### 3.1 状态机

```
queued ─▶ running ─▶ succeeded
   │         ├────▶ failed
   │         └────▶ cancelled
   └───────────────▶ cancelled
```

字段：`id, type, title, params(JSON), state, progress(0~1), message, started_at, finished_at, error_code, error_message(中文), error_detail(技术), result_refs(产出数据集/指标), owner_scope(观测/小区范围), device(cuda:0/cpu), log_path`。

### 3.2 执行模型

- **Job Runner 用独立 spawn 子进程**执行算法（不是线程）：崩溃隔离、显存随进程退出释放、取消=终止进程。
- **调度**：当前 CPU 槽 2、GPU 槽 1。Agent、子 Agent、MCP 和 Classic 提交的计算都进入同一资源仲裁；后续调整须有真实测量依据，不能因并行 Agent 数量增加而绕开 GPU 槽。
- **批量复用进程**：同一批量作业里，同一算法的各小区子任务在**同一个 worker 进程内顺序执行**，模型只加载一次（`run` 之外提供可选的 `setup(ctx)`/`teardown()` 钩子）；子任务仍各自有状态，可单独重试，但取消单个子任务不应重启整个 worker。
- **进度协议**：算法通过 `ctx.progress(fraction, message)` 上报，经队列 → 主服务 → SSE；服务端做节流（≥100ms 或 ≥1% 才推送）。
- **取消目标契约**：支持协作取消的执行器先收到取消标志，再在配置宽限期后终止进程树；不支持协作暂停/恢复的原生任务不能伪造该能力。当前独立计算进程的取消实现与未来训练 checkpoint 分别验收。
- **当前持久化**：Job 记录入库；工作区重开把未完成任务标为 `failed(interrupted)`，不自动续跑。A1/A2 增加请求去重、持久事件与副作用对账，继续 Run 可复用已有成功 Job；长任务的 checkpoint 恢复必须由该执行器真实实现。
- **当前事件 SSE**：内存保留最近 2,000 条，进程重启会丢失游标；A1/A2 增加持久业务事件和快照衔接，见 06 §7、13 §5。

### 3.3 作业类型

| 类型 | 输入 → 输出 | 典型 |
|---|---|---|
| `import` | 原始文件 → COG 数据集 | 影像导入 |
| `raster_algo` | 整景影像 → 输出栅格（+可选分区统计） | LAI、氮素、产量 |
| `plot_image_algo` | **逐小区影像** → 每小区标量/类别 | 穗数、茎蘖数、病害等级、叶龄、物候期 |
| `plot_cloud_algo` | **逐小区点云** → 每小区指标 | 叶长/叶宽/叶倾角 |
| `detect_algo` | 整景影像 → 矢量（小区多边形） | 自动标注 |
| `batch` | 对"观测内全部小区 × 选定算法集合"拆成子作业，汇总进度 | **批量解析（F-ANA-15）** |
| `zonal_stats` | 栅格 × 小区多边形 → 指标入库 | 分区统计（F-ANA-16） |
| `report` | 观测/分析结果 → docx/PDF | 分析报告 |
| `preprocess` | 栅格 → 栅格 | 拼接、裁剪、投影、重采样、合成 |

**批量作业**是父子结构：父作业显示总体进度，子作业可单独查看/重试/取消；任务中心用树表展示。

## 4. 算法插件规范

目的：**新增算法 = 新增一个目录 + 一份 manifest + 一个 Python 入口**，不改 UI 与调度代码；界面表单由 manifest 自动生成。

### 4.1 目录

```
backend/algorithms/<algorithm_id>/
├─ algorithm.yaml      manifest（必需）
├─ main.py             入口：def run(ctx, inputs, params) -> dict
├─ models/             权重（或指向全局模型库，见 §7）
├─ samples/            黄金样例：输入 + 期望输出 + 容差（测试用）
└─ README.md           算法说明、来源
```

### 4.2 manifest 示例（LAI）

```yaml
id: lai_raster
version: 1.0.0
name: 叶面积指数 (LAI)
category: physiological            # morphological | physiological | detection | utility
feature_id: F-ANA-08               # 对应 01-scope 的功能 ID，便于追溯
runtime: { device: [cuda, cpu], needs_gpu: false }   # 本算法不需要 GPU
scope: raster                      # raster | plot_image | plot_cloud | detect
inputs:
  - id: image
    type: raster
    bands:                         # 波段语义，供自动映射传感器配置
      - { role: red,  required: true }
      - { role: nir,  required: true }
params:                            # JSON Schema 子集 + x-ui 提示
  type: object
  properties:
    nodata: { type: number, default: -9999, title: 无效值 }
    smooth: { type: boolean, default: false, title: 平滑 }
outputs:
  - { id: lai, type: raster, title: LAI, default_style: { colormap: viridis, rescale: [0, 8] } }
zonal: { enabled: true, param_code: LAI, unit: "m2/m2", stats: [mean, min, max, std] }
model: { id: "…", sha256: "…" }    # 模型库中的模型（D-32）；无模型则省略
environment: { profile: core }     # 实际锁定的原生依赖环境，不是代码沙箱
```

要点：
- `scope` 决定它出现在哪类作业里（整景 / 逐小区 / 点云 / 检测）。
- `inputs[].bands[].role` 让后端按**观测的传感器配置**自动选波段（旧版要用户每次手选，`红框台账` 里 LAI 需 2 波段、LNC 需 5 波段 RedEdge）。
- `outputs` 可带默认样式，运行完加入地图时自动套用。
- `zonal` 声明"产出栅格要不要自动做分区统计并入库"，直接把算法与"表型筛选"数据源连起来。

### 4.3 入口契约

```python
def run(ctx: AlgorithmContext, inputs: dict[str, Path], params: dict) -> dict[str, Path | float | str]:
    ctx.progress(0.05, "读取影像")
    ...
    if ctx.cancelled(): raise Cancelled()
    return {"lai": out_path}
```

`AlgorithmContext` 是领域算法执行上下文，与 Pydantic AI 的 `RunContext` 不是同一类型。其职责为：`progress()`、`log()`、`cancelled()`、`workdir`、`device`（`"cuda:0"|"cpu"`）、`model_path(name)`、`sensor`（传感器配置）、`user_error(msg)`（抛出带中文人话的 `UserError`，区别于内部错误）。

### 4.4 复用旧脚本的适配层（过渡）

旧红框脚本是命令行形态（`脚本 输入 输出`，统一 `run_cli()` 包装，失败只输出最后一句人话）。过渡策略：

1. **按需求适配**：A4 先交付真实覆盖度/ExG 闭环；A5 再按数据可用性和科学有效性选择旧算法。确需 CLI 过渡时提供 `LegacyCliAdapter`，由受管原生子进程运行，解析 stdout 与退出码；不要求先迁完 14 个算法。
2. **统一契约**：已选算法逐个改写为 `run(ctx, inputs, params)`，去掉命令行包装、统一进度/取消、消除重复的模型加载。
3. CLI 与原生入口使用相同的真实黄金样例与容差；旧版输出只是对拍依据，经验公式的传感器、单位、波段顺序与适用作物仍须核实。

## 5. GPU / CUDA

- 启动探测：`torch.cuda.is_available()`、设备名、显存、驱动版本、`nvidia-smi`（若可用）；结果出现在 `/health` 与状态栏。
- 设备选择：任务级 `device` 参数，默认 `cuda:0`，失败（驱动不符/显存不足）**自动降级 CPU 并在任务日志中记录**，UI 给出"已回退 CPU"提示。
- 显存管理：GPU 任务串行（槽=1）；任务结束子进程退出即释放；大图推理必须**分块**（tile size 可配，默认 1024/2048，参考设计稿"分块大小 2048"）+ `torch.inference_mode()` + 可选 FP16。
- 优先推理引擎：能导出 ONNX 的检测/分类模型，优先用 `onnxruntime`（CUDA EP）运行，减少推理发行包对完整 torch 的依赖；训练在 A6 使用有记录的原生训练环境。D-33 下不引入许可审查门槛。
- 驱动要求：以所选 torch/CUDA 版本官方要求为准；安装器检测并给出明确提示，而不是运行时崩溃。

## 6. 旧按钮 → 算法 ID 映射

| 旧入口 | 算法 ID | 旧脚本（`wheat_traits\redbox\scripts\`） | 输入类型 | 作业类型 |
|---|---|---|---|---|
| 穗数识别 | `panicle_count` | `panicle_count.py` + `suishu_new\YOLOV5S.onnx`（**ultralytics**） | 单图像 | `plot_image_algo` |
| 茎蘖数识别 | `tiller_count` | `tiller_count.py` + `suken\fennie.pt`（**ultralytics**） | 单图像 | `plot_image_algo` |
| 病害等级 | `disease_level` | `disease_level.py` + `suken\binghai.pt`（**ultralytics**） | 单图像 | `plot_image_algo` |
| 虫害等级 | `insect_level` | `insect_level.py` + `suken\haichong.pt`（**ultralytics**） | 单图像 | `plot_image_algo` |
| 倒伏 | `lodging` | `lodging.py`（numpy + rasterio + scipy，无模型） | RGB TIFF | `raster_algo` |
| 叶龄 | `leaf_age` | `leaf_age.py` + `suken\pheno.pth`（**torch/torchvision**，自定义 `PhenoModel`） | 单图像 | `plot_image_algo` |
| 叶色 | `leaf_color` | `leaf_color.py`（numpy + rasterio） | 2 波段 TIFF | `raster_algo` |
| 生育期 | `phenology_stage` | `phenology_stage.py` + `dabao2\cls3-best.pt`（**ultralytics**） | 单图像 | `plot_image_algo` |
| LAI | `lai_raster` | `lai_raster.py` | 2 波段 TIFF | `raster_algo` |
| 氮素营养 | `lnc_raster` | `lnc_raster.py` | 5 波段 RedEdge | `raster_algo` |
| 氮累积量 | `lna_raster` | `lna_raster.py` | 2 波段 TIFF | `raster_algo` |
| 产量 | `yield_raster` | `yield_raster.py` | 2 波段 TIFF | `raster_algo` |
| 籽粒品质 | `gpc_raster` | `gpc_raster.py` | 2 波段 TIFF | `raster_algo` |
| 叶长/叶宽/叶倾角 | `leaf_length_width_angle` | `leaf_length_width_angle.py` + `pointcloud_leaf\` | 点云 TXT（≥3 列 XYZ） | `plot_cloud_algo` |
| 自动标注（数字小区） | `plot_auto_label` | `plot_auto_label_shp.py` + `plot_auto_segment_core.py` + `jinchuanjing_plot\yolo11-seg_v1.onnx`/`config.yaml`（自写 `YOLOSeg` + **onnxruntime，当前只配了 `CPUExecutionProvider`**） | GeoTIFF → shp | `detect_algo` |
| 波段运算（可拓展参数） | `band_math` | 新写（numpy 表达式，替换闭源 `DVC_BandMath`） | 多波段栅格 | `raster_algo` |

> 单图像类算法（穗数/茎蘖/病虫害…）在新版里**优先以"小区裁剪图"为输入**，由小区分割（F-PRE-04）产生，这样结果能直接对应到小区、写入指标表；也保留"对单张图像直接运行"的入口。
> 未在表中的 `wheat_traits` 卫星/小麦脚本不迁移（见 01 §4）。

**对旧脚本的实测事实**（脚本头部 import 核对，迁移时据此决策）：

| 事实 | 影响 |
|---|---|
| 真正用到深度学习的只有 7 个：5 个导入 `ultralytics`（穗数/茎蘖/病害/虫害/生育期）、`leaf_age` 用 torch、自动标注用 onnxruntime | **GPU 只对这 7 个有意义**；其余 8 个公式型（LAI/LNA/LNC/产量/品质/叶色/倒伏 + 点云）是 numpy/rasterio/open3d，CPU 即可，`needs_gpu: false` |
| 自动标注的 ONNX 会话写死 `providers=['CPUExecutionProvider']` | 迁移时改为优先 `CUDAExecutionProvider`、失败回退 CPU，是现成的提速点 |
| `leaf_age.py` 已有 `torch.cuda.is_available()` 判断 | 其余 ultralytics 脚本需统一显式传 `device` |
| `model_path()` 以相对路径拼接 `models\<子目录>\<文件>`，**模型整件与 `.partNNN` 分片并存**（`models` 共约 1.2 GB，其中分片约 557 MB 为重复存放） | 新模型库每个模型只存一份（带 sha256）；分片机制不再需要 |
| 各脚本每次运行都重新加载模型 | 批量作业里应**一次加载、循环推理**（子作业共享进程），显著缩短逐小区批量时间 |

## 7. Python 环境与模型

- **当前依赖**：Python 3.11 x64，`uv.lock` 入库；`pyproject.toml` 当前是一组生产依赖及 dev dependency group，没有 `core/ml` extras。训练依赖分组属于 A6 的后续实现，不为接入 Harness 提前安装完整训练栈。
- **原生二进制**：现有 rasterio 等使用 Windows wheel；新增训练环境按实际训练器配置。当前打包可能下载依赖和工具，尚无已验证的完整离线 wheelhouse；需要离线构建时缓存并验证具体锁定版本，不能直接承诺离线成功。
- **当前打包布局**：Electron `process.resourcesPath` 下的 `python/` 是独立解释器与 site-packages，`backend/app`、`backend/algorithms` 是后端代码，`resources/seed`、`resources/models` 是随附资产；以实际 `package_windows.mjs` 为准。开发期使用 `backend/.venv`。
- **模型库**（已实现，D-32，`backend/app/model_library.py`）：安装目录 `resources/models`（只读，随包）+ 用户目录 `%APPDATA%\YZPT\models`（"添加模型"或 `resources/tools/install_model.py` 安装）+ `YZPT_MODELS`。每个模型一个文件夹（权重 + `model.json`）。API：`GET /models`、`POST /models:install`、`PATCH|DELETE /models/{id}`（仅用户模型）；自动标注按 `model_id` 调用。当前 manifest 只支持 `plot_segmentation`，并验证 3 通道 NCHW 与 YOLO 分割形状；记录哈希、来源和适用模型版本，加载前校验。A6 候选模型不得绕过这些校验或直接冒充任意任务类型。
- **不要再依赖旧 venv**：旧 venv 里的 `activate.bat` 写死了 `E:\MINHOO_CODE\...`、`pyvenv.cfg` 指向作者本机 Python，不可搬运。

## 8. 分区统计（主线关键环节）

输入：输出栅格（或任意数据集）+ 观测内的小区多边形。输出：`plot_measurement(plot_id, observation_id, param_code, mean, min, max, std, count, algorithm_run_id)`。

- 实现：按小区 bbox 做 rasterio **窗口读取**再掩膜统计，避免全图载入；GB 级影像、数百小区的耗时在 Spike 中实测，不达标再换 `exactextract`。
- 处理 nodata、部分覆盖（可选面积加权）、坐标系不一致（自动把多边形重投影到栅格 CRS）。
- 这是"表型筛选"（相关性/回归/趋势图）与"批量解析"的**共同数据来源**，旧库 `data_zonaldata` 设计过但从未形成流程。

## 9. 表型筛选分析的后端实现

| 功能 | 实现 |
|---|---|
| 相关性分析 | pandas `corr`（Pearson/Spearman 可选）→ 矩阵 + p 值 + 样本数 |
| 回归分析 | sklearn / statsmodels：线性/岭/随机森林等，输出系数、R²、RMSE、残差；可保存模型并对因子栅格预测出图（对应旧 `GeoForecast.Batch`） |
| 地理探测器（P1） | 自实现因子探测/交互探测，参考旧 `GeoDetectorLibrary`（约 4.2 千行 C#）的计算口径，并用旧结果做对拍 |
| 生长趋势 | 同一小区/品种跨观测的时间序列聚合（mean±std） |
| 品种/病虫害分布图 | 后端只提供"小区 + 属性"的 GeoJSON/分级建议，**渲染在前端**（OpenLayers 分类样式） |

## 10. 测试要求（后端）

- 每个算法：`samples/` 里至少 1 个黄金样例（真实小图 + 期望值 + 容差）与 **1 个中文路径用例**；`pytest -m golden` 一键回归。
- Job Runner：取消、崩溃、超时、进度节流、并发（GPU 槽）单测。
- API：契约测试（OpenAPI 快照对比，破坏性变更需显式确认）。
- 旧结果对拍：同一批输入，新旧输出的差异报告（旧版只做过脚本级验证，需要先固化"基线"）。

## 11. 面向 Agent 的共享能力与原生执行

A1 从已有预处理接口提取一个真实能力作为起点。每项能力提供稳定 ID/版本、Pydantic 输入输出、所需数据类型/波段/CRS、可用性与执行性质；查询返回有界摘要，计算返回稳定 `job_id` 和产物引用。注册表只发布已实现能力，不能把上文未来端点、`wip` 或 `stub` 挂成可执行工具。

写入与提交入口携带 `operation_key`、`workspace_id`、输入 revision、调用来源和关联 Run。服务完成原有校验后执行，重复同一请求返回同一效果/Job；用户主动重算需要新意图 ID。`operation_key` 不能仅取“参数哈希”，否则正常重复实验会被错误去重。无冲突、属于任务授权的操作直接执行，不为 Agent 再建一套逐步审批服务。

Job 新增能力采用增量设计：持久请求/副作用索引、事件、Run 归属、资源类别、执行期限或受控持续运行策略、产物发布状态。文件先写暂存目录，验证后发布，再幂等登记；数据库事务不能自动回滚已写出的文件，重启须按产物清单与完成标记对账。

原生短命令用于读取元信息、验证公式和小范围试算；GIS 批处理、长脚本与训练直接进入 Job。默认受管 Python，PowerShell 明确版本和编码；不假定安装机有 `uv`、Git、开发 Node 或外部终端会话。代码、环境摘要、退出码、日志与输出都与 Run/Job 关联，不能由前端执行。

A6 训练先选一个已有标注和可用训练器的实际任务。现有 `multiprocessing.Process(..., daemon=True)` 计算进程不能直接承载需要派生 DataLoader worker 的训练器；实现专用受管非 daemon 原生进程/进程树，或明确用 `num_workers=0` 作为首个可验收基线，并记录限制。数据快照、分组划分、checkpoint、独立评估、候选登记、ONNX 导出与默认模型选择分开记录，不把“训练进程退出 0”视为模型有效。

