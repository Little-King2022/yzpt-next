# CV 模型工坊

本页描述 CV Model Ops Agent 和「模型工坊」的契约，依据是决策 D-50 与 D-70–D-78。**当前状态：P1 数据源、P2 YOLO 和 SegFormer 训练闭环、项目内语义覆盖度、P3 标注流程、P4 DINOv3 线性头和适用性检查已接入。** 验证边界见[待办与验收](backlog.md)。

模型工坊要解决的问题：模型库里没有合适的视觉模型时，由 Agent 把已有表型数据或外部数据集放到基础视觉模型上训练，得到一个可复用、可追溯、可监测的模型。

## 能力链

| 环节 | 产出（工坊实体） | 要点 |
|---|---|---|
| HF 检索 | 候选清单 | 先查本地模型库，再查 Hugging Face 模型和数据集；只返回有界摘要：任务、库、license 字段、是否 gated、参数量、base_model |
| 适用性检查 | `cv_applicability` | 在探针集上比较库内模型与任务候选，计算 DINOv3 域距离。结论为直接使用、微调、新训练或需要标注。无标签时提供分布统计与样例 |
| 标注需求 | `annotation_spec` | 类别定义、样例、目标数量、几何类型、切片尺寸和 GSD；按分组键轮取带随机种子的待标图像，采样接口可接入 P4 的 DINOv3 多样性采样 |
| 模型适配 | 训练配方 | 类别映射、输入尺寸与切片方式、多光谱转 3 通道的策略；根据显存选择家族和规模 |
| 标注检查与微调 | `annotation_set` 新修订 | 检查越界、无效几何、重复、极小目标、类别冲突和空图；兼容候选存在时比较标注与预测；SAM 3 预标注、框转掩膜和人工复核 |
| 训练 | `cv_training_run`、`cv_candidate` | 支持取消、checkpoint 和续训，续训需保存 optimizer、scheduler、AMP、epoch 和 seed；只有权重不算可续训 |
| 独立验证 | `cv_evaluation` | 只有评估操作能读取测试集，并记录评估次数。报告分组指标和失败样例，做 ONNX 与 torch 对拍，并与当前默认模型对比 |
| 注册 | 用户模型库条目、`model_release` | 生成不可变版本 `<slug>-v<N>`，写入谱系和参考画像；设为默认要单独审批 |
| 漂移与更新 | `drift_report` | 计算嵌入 MMD、OOD 比例、置信度 PSI 和类别分布变化。主动采样后得到新快照，续训产出新候选，再在新旧两个测试集上评估 |

看板上的阶段只是实体状态的视图，不规定 Agent 的执行顺序（D-43/44）。

## 三类底座

| 家族 | 首期用途 | 训练 | 部署 |
|---|---|---|---|
| YOLO（Ultralytics YOLO26，兼容 YOLO11） | 检测、实例分割、分类、OBB、姿态的生产模型 | 全量微调；大图按 GSD 重叠切片 | 导出 ONNX，接入现有 onnxruntime 推理；需要同时支持 YOLO26 end-to-end 输出和 YOLO11 输出 |
| SAM 3 | 文本／示例提示预标注、框转掩膜、零样本基线、蒸馏教师 | 首期不微调 | 只在 cv-train 运行时中使用 |
| SegFormer（MiT-B0–B5，D-77） | 语义分割（逐像素类别，如穗、叶、病斑覆盖） | 全量微调：AdamW、warmup＋多项式衰减、交叉熵＋Dice，完整检查点可续训 | 导出返回输入尺寸 logits 的 ONNX，主程序用同一解码规则推理 |
| DINOv3（web 与 sat 两种预训练权重） | 线性分类头、线性语义分割头；采样、域距离和漂移所用的嵌入 | 冻结骨干，按快照及划分索引复用 CLS 与图块特征 | 骨干和头导出到同一 ONNX，在主程序解码 |

Hugging Face 上的 SAM 3 和 DINOv3 仓库设有访问授权，模型文件可使用公开的 ModelScope 镜像。DINOv3 经工坊下载服务取得文件，服务返回 `hub_gated` 时，作业显示未授权。第二期处理 SAM 3 微调、时序跟踪和 DINOv3 骨干微调。

## 工作区与 Agent

- **模型工坊工作区**：位于 `<YZPT_CONFIG>/modelops`，schema 和迁移与项目相同，自带 Jobs，写法参照 `agent/home.py`。API 通过请求头 `X-Agent-Scope: modelops` 路由到这里。project、home、modelops 三个作用域的事件、Run 和 Job 互相隔离；GPU 槽和 CPU 槽在进程级共享。
- **CV Agent**：独立的 Runtime 配置，有专属指令和 `cv-model-ops` Skill，CV 工具集常驻。每个 Run 绑定一个建模任务 `cv_task`，并在指令中注入该任务的当前状态摘要。独立评估可以委派给只读子 Agent。
- **主 Agent**：通过延迟加载的桥接工具查询模型库和任务状态、在当前项目上试用已注册模型（不改变默认值），或创建建模任务移交给 CV Agent。它不在主对话里执行标注、训练、评估和注册：对已有任务的这类请求，读取任务状态后给出任务链接，让用户在模型工坊继续；这不是能力缺口，不读取应用源码或发起后端修复。训练候选以「任务名 · 配方 轮数」命名。漂移检查在 P5 接入。
- **审批点**：安装运行时、下载 gated 或大体积模型、设为默认、永久删除（D-67）。
- **MCP**：暴露任务创建、数据集导入、快照、划分、训练、独立评估、注册、模型版本删除（`confirm=true`）和只读查询；运行时安装与默认模型切换仍保留应用内审批（D-46/48）。

## 数据与快照

- **本地标注**：预检和导入支持 YOLO、COCO、成对 `images/masks`、类别目录、Pascal VOC 矩形、LabelMe 矩形和多边形、CVAT for images 矩形和多边形，以及 Label Studio JSON 中的矩形、多边形、RGBA 画刷 RLE 和单选分类。标注引用的图像必须位于授权目录。二值掩膜可转为检测框或实例多边形。语义任务保存逐像素类别 PNG（0 为背景），COCO 多边形和早期快照按多边形栅格化。分页样本预览与训练使用同一图像 blob 和标注修订。
- **项目影像**：通过 SQLite 只读事务获取观测、RGB 栅格和已保存小区。小区裁剪沿栅格轴读取包络窗口，可设置米制缓冲与目标 GSD，按小区、田块或航次划分。正射切片沿整幅影像的像素网格生成，也可只保留与小区相交的切片。同一正射影像的切片默认同组。清单保存项目路径与 ID、观测、栅格 ID 及 SHA-256、小区修订和内容哈希、像素窗口、坐标系及网格。分类标签取指定的小区属性。已发布的表型穗数检测及兼容模型检测结果可作为 `model/unreviewed` 导入，绑定原始栅格哈希和检测文件哈希。
- **Hugging Face 数据集**：在用户选择的 revision 读取卡片和特征，固定提交 SHA，通过 Hub 服务校验卡片与分片的 Git/LFS 哈希。支持该提交中的内嵌图像 Parquet，分类使用 `image + label`，检测使用 COCO xywh `objects`，分割使用 `image + mask` 单通道类别索引图（0 为背景，前景按任务类别顺序编号）。Parquet 由已锁定的 cv-train 环境解码，网络请求与 D-73 凭据留在 Hub 服务。多配置可指定配置名，样本上限按卡片划分顺序读取。卡片及分片来源和哈希进入清单。
- **授权、预检与门禁**：用户可在 CV Agent 输入中粘贴绝对目录，或在工坊选择数据源，场景内授予 `source-read`。本地预检识别格式、配对、原始划分与分组；项目和 Hub 分别检查所选观测和数据集模式。项目无标签样本可以登记为待标注图像，它们不进入快照。检测／分割快照必须含有效标注，外部检测／分割数据集导入仍有同样门禁。
- **冻结**：导入时图像按内容寻址复制到工坊的 `blobs/sha256/`，并记录来源路径与哈希；快照绑定指定的标注修订，默认取已选快照版本或当前修订。训练导出目录对 blob 使用只读硬链接，源数据后续改动与已冻结快照隔离（D-38）。
- **内部格式**：类 COCO manifest。每张图记录 sha256、宽高和分组键（来源、田块、航次、物理小区、日期、生育期、GSD）；标注类型包括 bbox、polygon、RLE、point 和 class。训练时导出为 YOLO、COCO 或图像文件夹格式。
- **标签**：检查、SAM 3 和人工保存都产生带父版本与 SHA-256 的不可变修订。每个对象记录 `source`（human／sam3／model／import）与 `review`（unreviewed／accepted／corrected／rejected／flagged）。在保存标注需求后，可显式导入待标注图像。快照排除拒绝的对象，要求先处置待审核对象和无效几何。待标注图像只有在有有效标签或明确确认为负样本时才进入训练快照。
- **SAM 3**：概念分割使用各类别的英文主提示与备选名词短语。符合格式的英文描述可补全主提示，中文名称用于类别显示。各短语分别推理，重叠提案优先保留高分结果。分数与掩膜阈值可分别设置，框精修支持同图提示。每个提案带分数与冻结掩膜，初始为待审核。模型来源和提交按 D-78 固定，下载和 CUDA 使用经应用审批。Job 在独立运行时按图／切片使用 FP16。实例分割的 YOLO 导出使用多边形轮廓，语义分割快照保留像素标签。
- **候选分歧**：检查按类别和重叠比匹配标注与候选预测，记录疑似漏检和误检，跳过已锁定的测试图像。这些记录进入审核队列。独立指标由评估 Job 产生。
- **划分**：按田块、航次或物理小区分组；同一源图的切片不能跨集合。测试集在建立 SplitManifest 时锁定。

## 训练运行时

- **安装**：cv-train 是独立运行时，依赖由 `resources/runtimes/cv-train` 中的 uv 锁定，按需安装到 `%LOCALAPPDATA%/YZPT/runtime/cv-train`；Mask2Former 同时需要 SciPy。主环境不引入 torch，图像时序统计使用锁定的 matplotlib、Pingouin 和统计依赖，不变更 GDAL、ONNX Runtime 或 CUDA。
- **执行**：Job kind 为 `cv`，涉及 torch 的操作由它以普通子进程运行 cv-train 解释器（`-I -X utf8`：隔离模式会忽略 `PYTHONUTF8`，所以 UTF-8 由命令行指定），因此可以使用 DataLoader 多进程。进程树、环境变量白名单和取消文件都复用原生 executor 的机制。runner 在 stdout 输出 ASCII 转义的 JSONL 消息（progress／metric／checkpoint／result／error），中文路径不受控制台代码页影响，指标写入 `metrics.jsonl`。
- **取消与耗时**：CV Job 给运行时保留回收子进程的时间。Windows 核对 Job Object 中的活跃进程，SAM 3 取消时保留原修订。SAM 3 的逐图耗时覆盖推理和掩膜写入，模型下载与加载计入作业总耗时。
- **凭据**：HF Token 按 D-51 存放，只在下载服务中注入，不进入脚本环境、上下文或工作区。端点可以配置为镜像。
- **模型下载来源**（D-78）：在模型来源设置中选择 Hugging Face、ModelScope 或自动。自动优先 Hugging Face，遇到访问受限、网络失败或服务端故障时，尝试 ModelScope 上的同一仓库。显式版本在切换来源时原样保留，各站的提交号可能不同。Hugging Face 继续提供检索和模型卡。
- **固定版本与缓存**：ModelScope 先将分支或标签解析为仓库提交，再用该提交列出并下载文件。校验 API 提供的 SHA-256 后登记实际来源、提交和摘要。相同来源、仓库和提交的文件共用一个目录，调用方可传回已下载文件的 `source` 与 `revision` 来固定配套文件。中断的文件保留为 `.part`，再次请求时通过 HTTP Range 续传。

## 模型库

`model.json` 新增可选字段 `family`、`runtime`、`status`、`lineage`、`evaluation`、`applicability`、`reference_profile`，并增加通用任务，如 `object_detection`、`instance_segmentation`、`image_classification`、`semantic_segmentation`、`oriented_detection`、`keypoint_detection`、`feature_extraction`。现有 manifest 不改动也必须继续有效。随包模型仍然只读。表型计算、自动标注和旧模型入口都可以按 `model_id` 试用兼容的模型；历史 Job 固定使用当时模型的 SHA（D-32、D-50）。

模型基础名称保留 `yolo-v8` 这类架构版本，库再分配发布后缀，例如 `rice-yolo-v8-v1`。目前保留 YOLO、ResNet 和 SAM 家族的 `-v<N>` 架构版本。

用户模型版本可在工坊模型库、项目自动标注对话框、CV Agent（`delete_cv_model`，需审批）和 MCP（`confirm=true`）删除，四者共用 `cv/service.py` 的 `delete_model`：随包模型只读（403）；仍是某默认位置的模型拒绝删除（409，界面禁用并显示所在位置）；权重缺失的版本仍可删除。删除会解除候选的注册关联，并在原任务中记录 `model_release`（`remove`）。

模型库文件和默认值不在工坊数据库中。注册、安装、删除和切换默认时，`library_changed` 在工坊事件日志写入 `domain.changed`（`kind: model_library`）；工坊记录的增删改本身也写入 `domain.changed`。工坊视图先读 `GET /api/v1/cv/events/cursor`，再加载状态，然后从该游标订阅 `/api/v1/cv/events`，不重放历史日志；变更合并后刷新任务、详情、Jobs、模型库与示例。事件流满批时不等待，直接追平。

## 项目内语义覆盖度

- 在工坊注册通过独立评估和 ONNX 对拍的 SegFormer。填写模型基础名称，模型库自动分配版本号。已知模型输入尺寸下的固定训练 GSD 时可填写 `training_gsd_cm`。留空时从冻结快照的训练子集推导，按模型输入尺寸换算后，各图像及轴向分辨率须在 1% 内一致。已有模型的 `applicability.gsd_cm` 上下限相等时可作为固定值使用。其余未记录固定训练 GSD 的模型使用影像原分辨率，运行面板和结果标记「训练 GSD 未记录」。
- 在项目 Agent 加载 `cv_model_ops_bridge`，用 `list_cv_models(task="semantic_segmentation")` 查找注册模型，再用 `try_cv_model` 指定 `algorithm="semantic_coverage"`、模型、观测和 RGB 影像。在 Classic 进入「表型分析 → 模型解析 → 语义覆盖度」。两种入口均可计算所有已保存小区、指定小区或整幅影像，按需登记类别栅格。工坊的 `task:semantic_segmentation` 默认位置遵循 D-50 审批，试用模型只作用于当前 Job。
- Job 以窗口读取 RGB，按固定训练 GSD 双线性重采样，使用模型输入尺寸切片并在重叠区线性加权融合 logits。地理坐标系以影像中心估计 GSD。分类使用同一语义解码规则，返回源像元格网时采用最近邻。覆盖度以小区内有效已分类像元为分母，背景也有覆盖度。米制投影下，各前景类别另登记一个 m² 面积表型，面积按源仿射行列式和分类像元数计算。
- 类别 GeoTIFF 保留源影像的 CRS、仿射和尺寸，像元值为 0 背景、1 起按模型类别顺序编号、255 为 NoData。小区范围以保存的多边形为准。作业成果包含测量记录、JSON 和 CSV，记录模型编号、版本、ONNX SHA-256、影像记录与哈希、小区修订和实际采样参数。Classic 地图按 GeoTIFF 色表显示前景，背景默认透明，可在图例中切换，NoData 保持透明。

## DINOv3 特征、训练与适用性

- **底座**：`facebook/dinov3-{vits16,vitb16,vitl16}-pretrain-lvd1689m` 和 `facebook/dinov3-vitl16-pretrain-sat493m`。权重的实际下载来源与固定 revision 一并用于模型配置和预处理配置，记录三个文件的摘要。适用性界面优先校验同一 revision 的三个缓存文件，缺少可用文件时才确认下载。预处理记录方形输入尺寸（默认 224，须为 16 的倍数）、插值、RGB 缩放和底座的均值／标准差。
- **特征**：`POST /api/v1/cv/features` 与 `extract_cv_features` 按选定划分处理 train／val。Job 将快照／划分哈希与图像 ID → 缓存键映射写入 `features/snapshots/<snapshot_id>/<job_id>.json`。缓存键包含底座仓库、固定 revision、权重 SHA-256、图像 SHA-256 和版本化预处理（含尺寸）。相同输入跨快照复用。分类和探针读取 CLS。语义头读取剔除 CLS 与 register tokens 后的 16×16 像素图块嵌入。
- **嵌入接口（P3／P5）**：在持有 cv Job 槽的后端 worker 调用 `cv.embeddings.embed_items(root, images, spec, directory, device=..., patches=False, progress=..., cancel=...)`。图像记录含 `id`、`sha256`、`blob`，其中 blob 是工坊内不可变相对路径。返回已固定的底座信息、按图像 ID 索引的条目和命中计数。`cls_matrix([entries[id] for id in ids])` 以指定顺序返回 L2 归一化数组，调用方负责冻结来源、评估隔离和保留相同的 `FeatureSpec`。向 renderer 和 Agent 传递摘要、预览与引用。
- **头训练**：`TrainingRequest.family=dinov3`。分类头在 CLS 上做线性分类。语义头逐图块做线性分类并双线性上采样 logits，训练使用冻结的像素标签。语义交叉熵按训练集像素频数的倒数平方根加权，权重比上限为 8。AdamW 和余弦衰减在缓存上运行，验证选取 Top-1 或 mIoU 最佳轮次。续训使用原快照和划分，保存当前／最佳头、优化器、调度器、轮次、种子和 RNG 状态，AMP 固定关闭。独立评估沿用锁定测试集与注册门禁。分类对拍报告 Top-1、Top-5、逐图类别一致率和最大 logit 差。语义报告 mIoU、前景指标、覆盖度误差和应用像素一致率。注册 manifest 记录 `family: dinov3` 与解码契约。
- **探针来源**：`POST /api/v1/cv/applicability` 与 `check_cv_applicability` 接受数据集、快照或获授权的目录。目录可指定现有导入器支持的标注格式。按内容哈希去重并排除锁定测试图像。数据集的域距离从全部图像取样，评分只使用有标签且独立于模型训练和验证子集的图像，两项分别受每模型 `max_images` 限制。取样优先使用对所有有可追溯训练划分的模型都独立的图像。`labelled_images` 统计各模型评分选择中的去重图像。报告还列出共同独立图像数、每个模型的可用独立图像数与实际评分样本数，并保留输入摘要、最多六张缩略样例和参考来源。模型库与任务中的候选 ONNX 共用比较入口。只有 Hub 记录的候选显示缺少可执行产物。缺少谱系时，外部目录或快照仍可提供实测指标，但无法核验独立性与域距离。
- **域距离**：以同一底座的归一化 CLS 向量比较探针与模型训练子集，最多各抽取 256 张。`centroid_cosine_distance` 为 1 减去两组质心的余弦相似度，范围为 0–2。MMD² 使用 RBF 核的有偏估计，带宽方差取训练参考两两平方距离的中位数。等量抽样每侧上限 64 张，以 128 次训练参考内部的互斥分组为参照，MMD² 超过参照 95 分位时标记偏移。至少需要 8 张训练参考和 4 张探针才计算偏移。独立图像不足以计算距离时，可补入达到计算下限所需的重合图像，单独记录为 `distance_overlap_images`。参照分位用于筛查域变化，适用性结论同时要求独立标签证据。
- **适用性结论**：图像分类取 Top-1，语义分割取 mIoU，检测取 mAP50，实例分割取掩膜 mAP50。默认目标分数 0.8、最少独立标注 20 张，均可调整。覆盖任务类别且达到目标、未检测到偏移的模型可建议直接使用。达到半数目标的比较模型可作为微调候选；低分或缺少可比较模型时建议新训练。标注数量或类别证据不足时提示需要标注。SAM 3 后续可作为独立的探针评分实现。

## 界面

- **Agentic**：左侧栏的「模型工坊」入口切换中间区视图，与工具库互斥。进入后左侧顶层提供全局「模型库」入口，其下显示建模任务（带业务阶段徽标）及对应 CV 会话。页面中间由 CV Agent 对话主导，对话回合内联展示关联训练与独立评估作业的实时进度、验证指标与曲线、测试集评估摘要及预测叠加预览，可按三态切换（双栏协作／全宽工作区／仅对话）展开结构化工作区；工作区采用单轨 5 步工作流页签（概览含检索与适用性、数据含一键冻结划分向导、标注、训练含按任务类型显示的 DINOv3 特征、验证与注册，尾部附「监测 · 开发中」占位），训练指标以多图网格同时展示。主对话里用 OpenUI 卡片 `ModelOpsTask`、`ModelCandidate`、`DriftSummary` 等展示进度，并可跳转到工坊。
- **Classic**：Ribbon 新增「模型」组，打开 `modelops` 文档。这里复用同一组视图，不含 CV 对话栏；表型面板中的模型选择器会显示注册模型的版本、指标和适用范围。
- **标注审核编辑器**：右侧工作区和 Classic 共用 OpenLayers 画布，显示冻结原图生成的有限尺寸预览，使用原图像素坐标。支持矩形框、多边形、类别调色板、接受／拒绝／修正、队列定位、快捷键和修订选择。无类别数据集从标注需求取得类别并写入首次标注修订。已有类别沿用修订中的顺序。绘制和顶点编辑受图像边界约束，无效草稿会在画布和保存按钮旁标出。

界面文案遵循 D-22 和 [AGENTS.md](../AGENTS.md)，交互约定见[界面与交互](interface.md)。

## 实现状态

普通植株照片的「图像研究」入口独立于训练任务：Classic 与 Agentic 共用研究记录、Mask2Former
本地检查点推理、重复测量统计、成果预览与流程复现。它不要求地理项目或训练标签，也不自动注册生产模型。
科学口径见[表型工作流的图像时序研究](phenotyping.md#普通图像时序研究)。CV Agent 通过
`image-series-phenotyping` Skill 使用共享服务；小穗可直接委派，不必创建空的训练任务。
研究成果以带真实预览的对话卡片和双模式结果浏览器交付，交互契约见[界面与交互](interface.md#精确导航)。

单期叶片图像使用 `cv/leaf_study.py`：CSV 保留人工测量列，Leaf-only SAM 在锁定的 cv-train
运行时执行，保存原图像素面积、并集／异或对照、掩膜和 QC。研究脚本通过
`run_image_research_script` 与 Classic 的分析脚本入口共用 CPU Job；受管主解释器接收已登记
CSV 的副本和输出目录，保存源码、输入哈希、执行日志及结构化统计表。它不预置特定统计方法，
不改变生产模型默认值，科学结果由实际脚本输出。详见 `leaf-area-correlation` Skill 与
[单期图像关联研究](phenotyping.md#单期图像关联研究)。

| 能力 | 状态 | 代码 |
|---|---|---|
| 工坊工作区、`modelops` 作用域、共享 GPU/CPU 槽、独立事件流 | 已实现 | `backend/app/cv/workspace.py`、`agent/home.py`、`jobs.py`、`cv_api.py` |
| CV Agent 配置、就绪度／阻塞项推导、主动续推、子 Agent 只读工具、主 Agent 试用／移交 | 已实现 | `capabilities/cv_model_ops.py`、`cv/views.py`、`agent/runtime.py`、`resources/agent-skills/cv-model-ops/` |
| Job 完成后自动继续、模型请求重试状态 | 已实现 | [Agent 运行时](agent-runtime.md) |
| 普通图像研究：Leaf-only SAM、原图／掩膜并排预览、原生研究脚本、统计表与拟合图 | 已实现；Agentic 与 Classic 共享研究及 Job | `cv/leaf_study.py`、`cv/leaf_study_runner.py`、`capabilities/image_study.py`、`modelops/views/ImageStudiesView.vue` |
| 导入后代表性样本概览 | 已实现 | `read_cv_dataset_overview` 按来源划分和分组交错选样，最多 12 张，返回标注计数与预览入口。分页工具用于定点复核 |
| cv-train 运行时安装、`cv` Job、runner JSONL 协议、取消 | 已实现 | `cv/runtime.py`、`cv/runner.py`、`cv/jobs.py`、`resources/runtimes/cv-train/` |
| 本地标注预检和导入、空标注门禁、快照、分组划分、YOLO 导出 | 已实现 | `cv/dataset.py`、`cv/local_annotations.py`、`cv/service.py` |
| SegFormer 语义分割训练、续训、独立评估（mIoU、前景 IoU／Dice、覆盖度误差、分组与失败样例）、ONNX 与应用解码逐像素对拍、注册 | 已实现 | `cv/runner.py`、`cv/jobs.py`、`cv/dataset.py`、`legacy_models/inference.py` |
| HF 模型／数据集检索、模型卡、HF／ModelScope 固定版本模型下载、来源与凭据设置 | 已实现 | `cv/hub.py`、`cv/modelscope.py`、`modelops/dialogs/HubSettingsDialog.vue` |
| YOLO26 训练、续训、独立评估、ONNX 与应用解码对拍、注册、默认模型切换与历史 | 已实现 | `cv/jobs.py`、`model_library.py`、`legacy_models/inference.py` |
| Agentic 模型工坊任务总览、HF 检索／候选、数据／训练／评估／模型信息、CV Agent 对话栏、Classic 文档与 OpenUI 任务／候选卡片 | 已实现 | `apps/desktop/src/modelops/` |
| MCP 读写工具（任务、导入、样本概览、快照、划分、特征、适用性、训练、评估、注册） | 已实现 | `agent/mcp.py` |
| 注册模型在项目内试用、穗数检测、自动标注和语义覆盖度的模型选择／默认模型接入 | 已实现 | `capabilities/cv_model_ops.py`、`services/phenotyping.py`、`legacy_models/semantic.py`、`api.py` |
| 项目小区裁剪／正射切片、固定 revision 的 HF Parquet 导入 | 已实现 | `cv/project_source.py`、`cv/hub_dataset.py`、`cv/hub.py` |
| 标注需求、分组采样、SAM 3 预标注与框转掩膜、标注检查及候选分歧、审核修订与快照选择（P3） | 已实现。真实 GWHD 已验证预标注、框精修及审核快照训练。另一批 20 张水稻 UAV 切片用纯英文 `rice panicle` 和 `panicle`、分数阈值 0.3 和掩膜阈值 0.5 探索，生成 366 个提案，逐图平均掩膜 IoU 0.530。已验证 CUDA 推理途中取消会回收进程树，且同一请求可重跑 | `cv/annotations.py`、`cv/annotation_jobs.py`、`cv/sam3_runner.py`、`modelops/annotations/` |
| DINOv3 特征缓存、线性头、独立评估、ONNX 注册与适用性检查（P4） | 已实现 | `cv/embeddings.py`、`cv/dinov3_heads.py`、`cv/dinov3_runner.py`、`cv/applicability.py`、`modelops/views/` |
| 漂移监测（P5） | 未实现 | — |

## 内置示例

示例由 `resources/examples/modelops/<id>/example.json` 描述（任务、数据集、划分和可选的训练／评估结果），通用代码按清单安装，代码中不写具体示例。首次打开模型工坊时，未安装过的示例以一个 `install_example` Job 写入为普通建模任务；用户可以像其他任务一样删除，删除后不会自动恢复，可在任务列表用「添加示例」重新加入。示例图像、ONNX 与权重用 Git LFS 存储，并随安装包复制。
