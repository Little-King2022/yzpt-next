# 17 · M5 / M6 表型测量与分析交付

日期：2026-11-17。对应现行路线图 A4 与 A5，不调整 Pydantic AI Harness、原生执行或双模式方向。M5/M6 主线已接通；本页明确已实现功能及旧阶段尚未迁移的算法，不把算法清单存在或受控测试通过当作全部科研验收。

本轮用户已明确确认：旧版 LAI、氮素、产量等未注明标定依据的经验公式先保留为待标定，使用已经实现的测量与分析主线；不把它们列为本轮待执行的默认经验估算。

## 1. 双模式工作流

Classic 的“表型分析”Ribbon 提供参数解析、测量结果与表型筛选。Agentic 侧栏打开同一份表型分析文档，切换模式保留表单、结果、当前观测与地图。结果可定位小区、按真实测量分级设色；品种分布按已保存属性分类，不改写小区属性或几何。计算完成刷新数据，不强制抢走用户正在查看的地图。

参数解析可选择多次观测的明确输入；每次观测提交独立、可取消、可对账的持久 Job。所有操作经过同一领域服务，REST、Agent 和 MCP 共享校验、版本、计算与事务发布。

## 2. M5 实现范围

| 功能 | 已实现口径 | 对应范围 |
|---|---|---|
| 覆盖度 | `100 × count(normalized ExG > threshold) / valid pixels`；阴影阈值可显式配置 | A4 / F-ANA-22 |
| ExG | `(2G-R-B)/(R+G+B)`，统计全部有效 RGB 像元 | A4 / F-ANA-22 |
| VARI / NDVI / GNDVI / NDRE | 验证实际波段角色；缺 NIR/红边拒绝；已知 RGB 角色不可通过映射伪装为 NIR | A5 |
| 分区统计 | 源波段应用 scale/offset，逐小区 mean/min/max/总体 std/count | F-ANA-16 |
| 穗数模型检测 | 自有 ONNX、640px 重叠窗口、letterbox、polygon 中心筛选、跨窗口 NMS；保留模型 SHA、阈值、分辨率和检测 GeoJSON | F-ANA-01 |
| 波段运算 | 有界 AST 白名单表达式，`b1` 等实际波段；公式、名称、单位与来源随结果保存，不执行 Python 表达式 | F-ANA-14 |
| 批量解析 | 观测与输入显式绑定、Job 进度/取消、JSON/CSV 与不可变测量版本 | F-ANA-15 |
| Recipe | 从成功且有有效数值的测量保存方法；同作业/名称幂等；重放重新检查影像、波段、小区与模型版本 | F-AGT-09 |

像元按中心落入小区，`all_touched=false`。nodata、NaN、公式零分母和全部无效结果保留缺失，不能转成 0；真实零植被/零检测保留 0。输出记录有效像元、植被像元、低像元数、无覆盖、部分影像覆盖及历史几何等 QC。部分影像覆盖只统计已观测像元，不将缺测区域视为非植被。

栅格窗口化读取；派生 COG 限于所选小区联合范围。测量固定源文件签名并计算 SHA-256，记录观测、小区 ID/短码、几何 revision/hash、参数、环境及 Job/algorithm_run。正式 JSON/CSV/COG/GeoJSON 经既有暂存发布事务登记 artifact；Recipe 不依赖可替换的 plot_crop 缓存。

模型 `panicle-yolo-detect-v1` 位于 `resources/models`，ONNX 由现有 Git LFS 规则管理。当前推理明确使用 CPU，未增加 torch、ultralytics 或旧 venv。数字小区分割模型目录默认只列 plot_segmentation，不能把穗数模型用于自动标注小区。穗数输出始终标注 `agricultural_accuracy_unverified`；非 uint8 的辐射拉伸另有 QC，不承诺农业精度或密度换算。

## 3. M6 实现范围

| 功能 | 实际行为 | 对应范围 |
|---|---|---|
| 相关性 | Pearson / Spearman、r/p/n、配对缺失处理、热图 | F-SEL-01 |
| 回归 | 小区指标表的线性/岭回归，系数、截距、R²、RMSE、残差和散点 | F-SEL-02 部分 |
| 地理探测器 | 分位数分层、因子与双因子交互 q、分层边界 | F-SEL-03 描述统计 |
| 生长趋势 | `(experiment_id, plot_code)` 对齐；日期/分组均值、总体标准差、样本数，缺失不插零 | F-SEL-04 |
| 品种/属性分布 | 已保存小区属性分组，数量/均值/范围、地图分类 | F-SEL-05 |
| 区间筛选 | 多指标区间取交集，包含边界；筛选表与小区定位 | M6 |
| 报告 | 选择实际已保存分析，持久报告 Job 生成 DOCX 与 evidence.json；统计和来源不由 LLM 编造 | F-SEL-08 |

默认按观测×指标选择最新完整测量 Job，不拼接旧批次的部分小区；可显式指定历史 Job。当前默认分析拒绝过期小区几何；显式历史查询保留历史警告。同观测/小区跨指标几何版本不一致时拒绝配对。低有效像元和高无效比例等质量不合格值按缺失排除，快照仍保留原数值和 QC。

同一指标使用不同算法版本、覆盖度阈值、阴影阈值、波段映射或源影像时给出可比性警告。相关 p 值为未做多重比较校正的探索性结果，重复物理小区不能当独立重复；R²/RMSE 是样本内拟合，不表示独立预测精度；q 不表示因果关系或置换检验显著性。分析保存测量快照、SHA、原记录 ID 和来源 Job；CSV/JSON、图表及报告引用同一结果。

## 4. Harness 与 API

新增按需能力 `phenotyping`、`phenotype_analysis`；工具库枚举真实工具，并支持原有启停策略。主 Agent 与按需子任务可加载科学能力；只读策略保留读工具，移除写/计算提交。

- 测量工具：`read_phenotype_algorithms`、`submit_phenotype_measurement`、`read_measurements`、`read_phenotype_recipes`、`save_phenotype_recipe`、`replay_phenotype_recipe`
- 分析工具：`submit_phenotype_analysis`、`read_phenotype_analysis`、`submit_phenotype_report`
- 新 Skills：`phenotype-measurement` 与 `phenotype-analysis`，包含分母、缺失、波段要求、尺度、QC、统计解释和复现原则
- `read_job` / `wait_for_job` / 新提交工具不会将内部 `_snapshot`、`_plots`、`_analyses` 大快照送入模型，返回参数摘要、状态和证据引用
- MCP 暴露类型化测量、读取、分析与报告适配；带 workspace binding / operation key，测量提交还要求输入 revision
- A2UI 的 analysis / measurement / report 链接可打开双模式共用结果文档

HTTP 为 `/phenotyping/algorithms`、`/phenotyping/measurements`、`/phenotyping/recipes`、`/phenotyping/recipes/{id}:run`、`/analysis`、`/reports`（均以 `/api/v1` 开头）。计算返回 Job；分析/报告列表与详情读取正式领域记录。OpenAPI 与 Vue DTO 从真实后端再生成，不手写平行接口类型。

新增后端依赖锁定为 scipy 1.17.1、python-docx 1.2.0 与 lxml 6.1.3；Windows 打包脚本补充 scipy/docx 导入检查，未构建安装包。

## 5. 定向验证与真实数据

本轮遵循用户要求，不运行完整前后端测试、不构建 Vue、不做深色/尺寸矩阵。测量定向 13 例、表达式 36 例、统计兼容性/报告 12 例、Harness 与现有模型库相关 9 例通过；前端命令/缺失设色 16 例、类型检查、改动文件 lint 和源码卫生检查通过。单窗口真实数据 E2E 1 例通过，另检查图表 PNG 文件头及实际图像。相关功能改动后的重跑不计为新增用例，不据此声称全量回归通过。

真实数据使用“2025盐城小麦实验”的隔离数据库副本，输入以同卷硬链接只读复用，新产物使用副本内新路径。源数据库 SHA-256 前后一致。两个观测各 6 个小区完成覆盖度/ExG/VARI，共 36 条测量；六类分析与报告 Job 均发布成功。

MiniMax-M3.1-Flash 自主加载科学能力与 Skill，对当前观测执行 Pearson 覆盖度/ExG 分析，读取实际结果后结束，存在归属于该 Run 的成功 analysis Job。受控 Harness 测试另完成测量→Recipe→筛选→报告，并检查来源和 artifact，不以受控响应冒充真实供应商证据。

真实穗数 CPU 小样为 2025-05-10 一个小区、376×491 窗口，109,044 有效像元，约 0.938s，实际输出 0 框；这只证明真实模型与数据链路可运行，不是无穗真值。模型原始输出形状 `[1,5,8400]`，不得按旧 85 维 YOLO 解释。

默认浅色单窗口 Electron 定向验收覆盖 Classic 三标签、真实测量表、相关/回归/趋势/筛选、小区定位与 Agentic 共享结果/地图分级。DOCX 经原生 Word 导出 PDF、PDFium 渲染逐页检查，修复标题横线、编码列宽和来源换行；开发机缺少 LibreOffice，未将其失败误称渲染通过。

本地产物（均被忽略，不提交）：`artifacts/phenotyping/20261117T030717-86e705/acceptance.json`、`artifacts/phenotyping/ui/`、`artifacts/m5m6/panicle-cpu-real-summary.json`。可用 `resources/tools/accept_phenotyping.py --workspace <真实工作区> --plots 6 --live-model` 重做小样；它创建独立临时工作区。

## 6. 未完成与解释边界

本节为首批交付时的边界；随后用户要求的旧学习模型、点云和栅格回归已在[第二批交付](18-m5-m6-migration.md)补齐，以下历史清单不再表示这些功能仍未实现。经验公式仍待标定，科学准确率与发布验收仍按证据分别记录。

本轮不将历史 M5/M6 全部条目标为完成：

- 茎蘖、病虫害、生育期与点云叶片算法尚未迁移。旧 disease/insect 包装器仅有框/数量，不能直接称病虫害等级；旧 leaf_age 实际是生育期分类。
- LAI、LNC、LNA、产量、品质和叶色的旧经验公式缺少标定来源、适用作物/生育期、单位与精度依据，不默认包装为已验证农学指标；可通过显式波段公式保留方法及未验证 QC。
- DSM/DTM 株高需要地面参考、配准、垂直基准和单位，当前不把 DSM 高程称株高。
- 样本点×因子栅格回归、栅格预测输出、独立模型评估、病虫害等级专用图和叶面卷曲专用算法仍未实现。
- 地理探测器尚无置换显著性或旧算法数值对拍；穗数模型尚无人工标注精度验收。
- A6 训练、A7 干净机安装与 A2.5 子 Agent 独立科研任务评估仍按原指南推进。

没有新增数据库物理迁移：测量、algorithm_run、Recipe、analysis 与 report 使用已有版本化 entity/Job/事件/事务契约。未经用户授权未提交或推送。
