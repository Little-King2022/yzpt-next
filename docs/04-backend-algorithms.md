# 04 · 后端与算法服务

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
| `settings` | `GET/PUT /settings`、`GET /about`（版本、依赖许可清单、模型清单） | 07 §5.5 |

约定：时间一律 UTC ISO-8601；ID 用 ULID 字符串；分页用 `limit/cursor`；错误一律 RFC 7807；所有写操作记审计日志。

## 2. 服务内部分层

```
api/(路由,仅做参数校验与序列化) → services/(业务编排) → db/(仓储) · gis/(空间) · jobs/(任务) · algorithms/(插件)
```

- 路由层不写业务；服务层可单测（不起 HTTP）。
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
- **调度**：CPU 池（默认 `min(4, cpu_count/2)`）；**GPU 槽默认 1**（避免多个深度学习任务争抢显存），GPU 任务排队；可在设置里调整。
- **批量复用进程**：同一批量作业里，同一算法的各小区子任务在**同一个 worker 进程内顺序执行**，模型只加载一次（`run` 之外提供可选的 `setup(ctx)`/`teardown()` 钩子）；子任务仍各自有状态，可单独重试，但取消单个子任务不应重启整个 worker。
- **进度协议**：算法通过 `ctx.progress(fraction, message)` 上报，经队列 → 主服务 → SSE；服务端做节流（≥100ms 或 ≥1% 才推送）。
- **取消**：先置取消标志（`ctx.cancelled()`），宽限期（默认 5 s）后强杀。
- **持久化**：Job 记录入库；应用重启时把 `running` 标为 `failed(interrupted)`，不自动续跑。
- **事件 SSE**：`job.created|updated|log|finished`，字段含 `job_id`；断线重连可补发最近 N 条。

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
└─ README.md           算法说明、来源、许可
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
license:                           # 开源发布后为必填，CI 校验（07 §5.4）
  code: AGPL-3.0-only              # 本算法代码的 SPDX 标识
  model: { source: "…", license: "…", sha256: "…" }   # 权重来源、许可、校验；无模型则省略
  deps_notes: "是否依赖 ultralytics 等 copyleft 库"
```

要点：
- `scope` 决定它出现在哪类作业里（整景 / 逐小区 / 点云 / 检测）。
- `inputs[].bands[].role` 让后端按**观测的传感器配置**自动选波段（旧版要用户每次手选，`红框台账` 里 LAI 需 2 波段、LNC 需 5 波段 RedEdge）。
- `outputs` 可带默认样式，运行完加入地图时自动套用。
- `zonal` 声明"产出栅格要不要自动做分区统计并入库"，直接把算法与"表型筛选"数据源连起来。

### 4.3 入口契约

```python
def run(ctx: RunContext, inputs: dict[str, Path], params: dict) -> dict[str, Path | float | str]:
    ctx.progress(0.05, "读取影像")
    ...
    if ctx.cancelled(): raise Cancelled()
    return {"lai": out_path}
```

`RunContext`：`progress()`、`log()`、`cancelled()`、`workdir`、`device`（`"cuda:0"|"cpu"`）、`model_path(name)`、`sensor`（传感器配置）、`user_error(msg)`（抛出带中文人话的 `UserError`，区别于内部错误）。

### 4.4 复用旧脚本的适配层（过渡）

旧红框脚本是命令行形态（`脚本 输入 输出`，统一 `run_cli()` 包装，失败只输出最后一句人话）。过渡策略：

1. **阶段 A（快）**：提供 `LegacyCliAdapter`，manifest 里写 `entry: legacy_cli` + 旧脚本路径，由适配器在子进程里调用，stdout 解析进度/错误。先让 14 个算法全部跑起来。
2. **阶段 B（正）**：逐个改写为 `run(ctx, inputs, params)`，去掉命令行包装、统一进度/取消、消除重复的模型加载。
3. 两阶段都必须通过同一份**黄金样例**测试。

## 5. GPU / CUDA

- 启动探测：`torch.cuda.is_available()`、设备名、显存、驱动版本、`nvidia-smi`（若可用）；结果出现在 `/health` 与状态栏。
- 设备选择：任务级 `device` 参数，默认 `cuda:0`，失败（驱动不符/显存不足）**自动降级 CPU 并在任务日志中记录**，UI 给出"已回退 CPU"提示。
- 显存管理：GPU 任务串行（槽=1）；任务结束子进程退出即释放；大图推理必须**分块**（tile size 可配，默认 1024/2048，参考设计稿"分块大小 2048"）+ `torch.inference_mode()` + 可选 FP16。
- 优先推理引擎：能导出 ONNX 的检测/分类模型，优先用 `onnxruntime`（CUDA EP）运行，减少对完整 torch 的依赖，利于缩包与规避训练框架许可问题（见 O-02、09）。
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

- **版本**：Python 3.11 x64；依赖由 `uv` 锁定（`uv.lock` 入库），区分 `core`（API/GIS）与 `ml`（torch/onnxruntime/open3d）两组 extra，便于缩包与 CPU 版构建。
- **轮子来源**：GDAL 走 `rasterio` 自带的二进制 wheel，**避免 Windows 上自编 GDAL**；torch 走官方 CUDA index；所有 wheel 缓存到内部 wheelhouse，保证**可离线构建**。
- **运行环境布局**（打包后）：`resources/backend/python/`（内嵌解释器 + site-packages）+ `resources/backend/app`。开发期用 `.venv`。
- **模型库**（已实现，D-32，`backend/app/model_library.py`）：安装目录 `resources/models`（只读，随包）+ 用户目录 `%APPDATA%\YZPT\models`（"添加模型"或 `resources/tools/install_model.py` 安装）+ `YZPT_MODELS`。每个模型一个文件夹（权重 + `model.json`）。API：`GET /models`、`POST /models:install`、`PATCH|DELETE /models/{id}`（仅用户模型）；自动标注按 `model_id` 调用。每个模型记录 `sha256`、来源、许可、适用算法版本；加载前校验。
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
