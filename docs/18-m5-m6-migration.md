# 18 · 旧模型 点云与栅格回归迁移

日期：2026-11-17。承接 [17](17-m5-m6-phenotyping.md)，按用户本轮要求补齐剩余学习模型迁移、点云叶片计算和样本到栅格回归。旧版 LAI、氮素、产量、品质等经验公式继续保留为待标定，不加入默认算法结果。

## 1. 旧学习模型

| 原资产 | 正式算法 | 实际输出 |
|---|---|---|
| `suken/fennie.pt` | `tiller_count` | 单类 fennie 检测计数、框和置信度 |
| `suken/binghai.pt` | `disease_detection` | disease / normal 两类计数和框；总数包含正常类，不是病害发生数或等级 |
| `suken/haichong.pt` | `insect_detection` | 原模型 1–12 十二类计数和框；没有物种/等级映射时原样保留 |
| `dabao2/cls3-best.pt` | `phenology_stage` | 三类物候类别与完整概率 |
| `suken/pheno.pth` | `growth_stage` | 八类生育期类别与概率；不称数值叶龄 |
| 旧 `lodging.py` | `lodging` | 显式灰度阈值方法及亮区比例、掩膜；不是经过标注验证的倒伏模型 |

五个学习模型从旧目录只读复制到独立原生导出环境，转换为 `resources/models/<id>/model.onnx` 与 `model.json`。所有 ONNX 走现有 Git LFS 规则，不把 PT/PTH 或旧 venv/DLL 带入产品。产品推理继续使用 ONNX Runtime，不增加 torch/ultralytics 运行依赖。

导出环境锁定 CPU torch 2.7.1、torchvision 0.22.1、ultralytics 8.3.163、onnx 1.17.0。可复现源码为 `resources/tools/export_legacy_models.py` 和完整精确版本清单 `legacy-model-export-requirements.txt`；工具不自动安装依赖，第三方导入前隔离配置并检查版本。历史 freeze 为 `artifacts/m5m6/export-requirements.freeze.txt`，成功导出/对拍为 `artifacts/m5m6/model-export/export-summary.json`。manifest 保存源权重 SHA、模型版本、类别、预处理与导出来源。分类严格使用各模型真实 resize/中心裁剪/归一化和输出语义，不能用一套通用处理替代。检测为窗口化输入、class-aware NMS、多边形与有效像元中心过滤、跨窗口去重。

推理结果复用现有 TraitMeasurement、algorithm_run、Job 与事务发布。分类使用 `value_text` / `class_probabilities`，数值为缺失，前端不将类别 ID 混入连续回归；检测保留 `class_counts`，病虫害严重度保持缺失。结果表、CSV、分类/分级地图和证据入口共享于 Classic / Agentic。模型适用性未知时显示 QC，不承诺小麦农业准确率。

设备默认 `auto`，使用已有 CUDA 诊断和 GPU 作业槽；显式支持 CPU/CUDA，初始化或推理失败保留实际 provider、原因和 `cuda_fallback_cpu`。CUDA 路径保留 ORT 节点 profiling，不能只凭 provider 名称声称 GPU 实际执行。本轮默认 auto 真实小样因本机 CUDA 依赖未就绪而明确回退 CPU，成功发布；没有把它算作 CUDA 执行通过，也未改动系统 CUDA。

## 2. 点云叶片计算

支持已导入 TXT/XYZ/LAS/LAZ，提供有界头信息/文本采样检查、明确坐标单位和来源、ROI、候选上限及骨架参数。新增产品依赖锁定 laspy 2.7.0、lazrs 0.8.2；使用已有 numpy/scipy 的 cKDTree、稀疏图与最短路径实现旧方法族，无需搬入 open3d/sklearn/networkx 或旧 venv。

处理为有界均匀采样与体素化 → 近邻收缩 → 顶端聚类 → 有向生长加权最短路径 → 可识别公共茎段移除 → 弧长/弦长、局部横截面宽度与相对 Z 轴倾角。取消旧版固定三叶上限及吞异常成零，方法版本 `leaf-graph-2.0.0` 记录每项差异。输出内部局部米坐标曲线、源坐标 GeoJSON、CSV、JSON、来源 SHA、实际点数和 QC。

坐标单位必须明确；LAS quantization scale 不等于物理单位，水平 CRS 也不证明绝对高程基准。含 CRS 的 LAS 关联小区时实际投影与裁点，无交集拒绝；无 CRS 的本地植株点云须显式 `association_source=user_confirmed` 才能关联，并保留未核验标记。未关联点云登记独立成果，不伪造小区测量。与小区建立明确关联后可将四项真实候选统计入测量表，样本单位为骨架候选，不伪称有效像元。

这些方法提取的是结构候选，没有自动完成土壤/茎/叶语义分割。田间点云可以验证真实数据处理，但候选数量不能直接称生物学叶片总数，候选长度也不是经人工真值验证的农业精度。

## 3. 栅格回归

新增 `raster_regression` 持久 Job。响应可来自小区数值测量、真实矢量点、工作区表格或显式 CSV 坐标/响应字段。冻结响应、坐标、分组与来源文件版本和 SHA；支持尺度/偏移、跨 CRS 取样、重复/缺失排除、训练不足/常量/共线检查。

支持线性/岭回归，按物理小区、空间块或明确来源分组独立留出，禁止同组或重复位置跨训练/验证。明确给出两套 n/R²/RMSE/MAE/bias，样本少或无变化时保留限制，不把拟合指标改称预测精度。小区多因子均值在同一网格及所有因子掩膜交集上计算，预测亦使用同一对齐方式。

输出选定参考网格的完整逐窗预测 COG、单位、有效与外推像元计数、模型 JSON、完整输入快照、残差点 GeoJSON/CSV。可复用模型，检查因子顺序、名字、单位、真实语义、方法与来源，不允许通过改名把不同公式的派生栅格冒充同一特征。空间分组参考和外部验证的训练位置/组记录随模型保留。

## 4. 双模式与 Harness

Classic 的表型分析文档增加模型解析、点云叶片、栅格回归；Agentic 打开同一组件和正式结果。分类文本、概率、按类计数及缺失值区分显示，分类使用类别地图；数值筛选只列数值指标。点云面板提供实际输入检查、单位/范围、取消、候选曲线与 CSV；回归面板展示训练/验证、外推警告、验证散点和预测地图。

新增按需 `science_extensions` capability，主 Agent、子任务、工具库和只读策略共享；同服务亦经本机 MCP 暴露。新增工具为 `read_legacy_model_algorithms`、`submit_legacy_model_analysis`、`read_pointcloud_input`、`submit_pointcloud_traits`、`submit_raster_regression`、`read_scientific_results`。新 Skills 为 `migrated-models`、`pointcloud-leaf`、`raster-regression`；项目 prompt 补充单位、分辨率、类别/等级区别、分组验证、域外预测和实证检查。

工具返回有界结果与证据引用，不向模型传递完整点云、样本快照或数万训练位置。A2UI 可链接 pointcloud_result / raster_regression 文档。REST 位于 `science_api.py`，OpenAPI / Vue DTO 由真实服务生成。

## 5. 真实数据与定向验证

五个学习权重均在同一真实盐城小麦 RGB 输入上完成原 PyTorch 与 ONNX 数值对拍。最大绝对差为茎蘖 0.000183、病害 0.001770、虫害 0.002075（检测坐标像素），三分类 1.86e-8、八分类 logits 1.91e-6；逐元素容差判定通过。真实小区检测为 0 框时保留合法零，同一图像三分类为灌浆、八分类为出苗，分歧保留，不能称农业分类正确。

真实 API → 原生 Job → 事务发布联合验收覆盖六类旧操作；幂等复发同一 Job，分类 GET 可读、概率和为一、JSON/CSV/PNG/检测/掩膜产物实际存在。MiniMax 自主加载新技能/工具并创建新的三分类 Job，随后读取真实回归验证结果，Run completed 且存在成功归属 Job。

田间点云采用用户指定范围内的现有盐城 LAS 原生 ROI：33,643 点，约 0.8×0.8m，近邻中位约 2.449mm。处理 4,876 点得到 94 个结构候选，平均弧长 38.0867mm、弦长 31.4875mm、横截面宽 19.3515mm、与 Z 轴夹角 78.0113°；原生计算约 3.72s，联合导入/检查/Job/发布成功。未伪造小区关联：现有 RGB/DSM 来源只保留复制件和日期，不能确认与原 Pix4D LAS 为同一重建；原先无点交集失败证据保留。

另从[官方 Pheno4D](https://www.ipb.uni-bonn.de/data/pheno4d/)以范围请求只取一份真实带标签玉米文件，预分割单叶仅作附加几何/尺度一致性测试。原始 ASCII 单位缺少明确来源，mm 为验证假设，不作为农业长度真值，也不替代用户田间点云验收。

真实栅格回归使用实际 RGB/DSM 窗口派生网格及来源小区覆盖度，另以真实小区中心派生点表验证点采样入口。保留原源 SHA、窗口、CRS、像元与派生来源。两项原生发布 Job 各输出 1,625,981 有效预测像元，训练4、验证2；验证 R² 分别 -32.622 与 -1729.278，RMSE 3.487/7.741，表明该小样本方案泛化很差，不能作为有效农学预测模型。没有把负 R² 截为零或用训练指标替换。

本地证据：`artifacts/science-extensions/20261117T035633-99d003/acceptance.json`、`artifacts/m5m6/legacy-models-real-summary.json`、`artifacts/m5m6/legacy-models-api-summary.json`、`artifacts/raster-regression/real-acceptance/acceptance.json`、`artifacts/pointcloud/real-yancheng-native-roi/`。所有真实测试使用独立副本/派生产物，联合验收源数据库 SHA 前后一致。

本轮只运行新增模块、相关接口/工具、类型/lint及默认浅色单窗口定向检查，不运行完整测试、不构建 Vue、不做深色/尺寸矩阵，不提交或推送。旧模型 10 项、点云 8 项、回归 8 项与新科学工具/MCP 2 项定向通过；审阅后的空间参考、公式身份、掩膜交集和有界读取另按改动重验。默认浅色单窗口联合 E2E 1 项通过（33.7s），覆盖六模型卡、真实分类/概率/类别图例、94结构候选与质量警告、训练/验证表、真实预测 COG、Classic→Agentic 共享及旧专题图例清理。截图位于 `artifacts/science-extensions/ui/`；已实际查看新界面图像。负验证 R² 保留原值并用普通正文色显示。

## 6. 导出环境事件与仍需验证的内容

首次 Ultralytics 导出初始化时，配置目录设置晚于库导入，导致本机原有 `%APPDATA%/Ultralytics/settings.json` 和缓存被库重置/更新。没有原值备份，未伪造还原；后续导出已从进程开始指定独立 `YOLO_CONFIG_DIR` 并关闭自动安装。导出器一度尝试向系统 Python 3.12 安装不匹配 ONNX，已在完成安装前中止，并精确移走本次新建部分目录；原有 numpy/protobuf 未修改。无配置值/凭据进入仓库，names-only 事实审计在 `artifacts/model-export/environment-side-effects.json`。此事件已向用户明确披露。

仍不承诺：模型跨作物/视角的农业准确率、点云语义叶片真值/绝对高程基准、跨地块泛化、经验公式标定、A6训练及 A7干净机器安装。算法真实执行和数值对拍不等于这些科学/发布条件已通过。
