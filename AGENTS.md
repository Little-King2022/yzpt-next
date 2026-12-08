# AGENTS.md — yzpt-next

本目录是“作物表型参数解析平台”（Electron + Vue 3 + TS + Python FastAPI），由 Pydantic AI Harness 驱动 Agentic 工作区，并保留 Classic 专业操作。开发先读 [README](README.md)、[现行决策](docs/decisions.md)和[待办与验收](docs/backlog.md)，再按改动领域阅读对应专题。已有能力见[产品与功能](docs/product.md)；不按历史阶段重复开发，不把代码存在当作完整验收通过。
本文件是给所有协作者与 AI 代理的**权威约定**；`CLAUDE.md` 只是对它的引用。

## 已确定的 Agent 方向

- 使用 **Pydantic AI Harness**；LLM 自主理解任务、选择工具、调整计划和按需委派子 Agent。不引入显式 LangGraph / 固定业务 DAG 约束任务推理，不重新做框架选型。
- **原生环境执行代码，不采用代码沙箱**。调用受管理的 Python 解释器和原生命令；不把 Docker、WSL、云沙箱作为前置条件。工作目录和子进程不是安全隔离；仍需任务记录、取消、错误反馈与成果登记。
- **Agentic / Classic 双模式共享同一项目、领域服务与 Job 系统**（原 Agent 模式已更名 Agentic，D-53）。Agentic 是三栏主工作区，不以右下角悬浮聊天框交付；Classic 保留现有 Ribbon、地图与检查器。
- Agentic 前端事件协议为 AG-UI 1.0，生成式界面为受信组件库的 OpenUI Lang（D-54/D-69，取代 D-55 的 A2UI；模型直连，不经 OpenUI Gateway）；AI SDK UI 流仅为兼容保留。保留 Vue。AI Elements / shadcn 官方组件的 React 实现不能直接当 Vue 包使用；选择兼容协议版本并实现 Vue 交互原语，详见[界面与交互](docs/interface.md)。前端不另建第二套 LLM 编排器。
- 领域能力、原生 executor、Skills、MCP、SubAgent 和 Job 的职责见[Agent 运行时](docs/agent-runtime.md)。多期解析、布局、Recipe、QC、实测配对、统计、鉴选和报告已有实现；领域规则见[表型工作流](docs/phenotyping.md)，剩余开发与验收只在[待办与验收](docs/backlog.md)维护。
- 这些已获用户确认的选择不重复请求许可。普通实现选择自主完成；新增产品范围、改变已定技术路线等实质决策再提出具体方案。本次文档任务的写入授权不等于以后自动获得提交/推送授权，第 6 条继续适用。

## UI Copywriting Guidelines

Follow a concise, professional, product-oriented UI writing style. The interface should communicate through visual hierarchy, component structure, icons, labels, and data rather than explanatory paragraphs.

Do not explain the interface to the user. Build an interface that speaks for itself.

Treat UI as a product, not a tutorial. Don't explain what the user can already understand from the interface.

### 在本项目中的落地（由上述准则推导，决策 D-22）

开发前端页面的**控件、导航、表单和空状态默认不添加解释性文本**。Agent 对用户任务的回答、可见计划摘要、科学解释、结果证据、必要提问与失败原因属于任务内容，可以用完整句子；不要求披露私有思维链，也不在界面固定堆放使用教程。具体做法：

- **只用标签，不写句子**：按钮、菜单、表头、字段名用简短名词或动宾短语，不加句末标点。
- **用结构表达**：分组、层级、图标、单位后缀、状态标签/徽标、数值与图表；不用段落去解释它们。
- **不写**：区块引言、字段下方的说明文字、"请点击……"式引导、功能介绍、对话框里的操作须知。
- **空状态**：图标 + 简短标题 + 主操作按钮；不写使用指引。
- **工具提示**：只给"只有图标"的控件，内容是名称与快捷键；不写功能描述（命令定义里因此没有 `desc`）。
- **占位符**：只放示例值、格式或单位（如 `0–100`、`mm`），不写"请输入……"。
- **反馈信息**（成功/失败/确认）：一句话说明发生了什么、涉及哪个对象；破坏性确认写出对象名；技术细节折叠。这是结果反馈，不是教程。
- **"开发中"**：用简短的状态标签表示，不配解释。
- **例外**：错误详情、"关于"页的版本信息、用户手册（在界面之外）。
- **自检**：删掉一段文字后界面仍然可以理解，就删掉它。

## 必须遵守

1. **不修改 `..\CODE\`（旧版 C# 代码）**。它只读参考；除非用户明确要求，不在其中改动、构建或提交。
2. 新代码只放在本目录（`apps/`、`packages/`、`backend/`、`resources/`）。
3. 决策以用户最新明确指令与 [现行决策](docs/decisions.md) 的现行决定为准；已有授权不重复询问。功能范围见[产品与功能](docs/product.md)，后续工作见[待办与验收](docs/backlog.md)。发现尚无决定的实质范围冲突时提出具体方案，不自行改产品方向。
4. 新 Agent 产品方向按 D-43–D-78 的现行决定；传统业务语义的依据顺序：V2.0 设计稿（`..\DOC\参考资料\250218-...pdf`）> 旧代码实际行为 > 旧 README。发现不一致时记入[待办与验收](docs/backlog.md)的待决定项，不要悄悄选一个。
5. **不写假数据、不做演示性固定结果**。未实现的功能通过命令 `flag` 处理（见[界面与交互](docs/interface.md)）：`wip` = 保留入口、不执行；`stub` = 打开完整交互界面但执行动作禁用。影像校正的执行口径见 D-21 和 [GIS 与算法](docs/gis-and-algorithms.md#影像校正)。
6. 未经用户同意不执行 `svn` / `git` 的提交与推送；不把 `node_modules`、`.venv`、`dist`、`*.tif` 等纳入版本控制。
7. **个人私有、非商业项目（D-33）**：不开源，**不考虑开源许可证与合规**——不加 SPDX 文件头、不做依赖许可证准入或扫描、不维护第三方声明。也**不做授权/注册码/机器指纹/试用限制**；不要把旧 `Registion/LL.Register` 的逻辑搬进来。
8. **仓库卫生**：不提交密钥/令牌、旧 venv、旧闭源 DLL（新架构不需要）、GB 级影像。
9. **模型**：自有模型随软件与仓库提供，放 `resources/models/<id>/`（ONNX + `model.json`），`.onnx` 用 **Git LFS** 存储（D-32/D-33）；不要把大文件以普通 Git 对象提交。
10. **版本控制**：私有 GitHub 仓库（Git + LFS），`main` 为主干，不导入旧 SVN 历史；提交前确认无密钥。
11. **小区编码用短码（D-20）**：`{区划码6位}{实验编码}{田块号}{小区序号}`，如 `320682RGT01F01P001`；不含日期、观测号、校验码，也不反向解析（见[数据模型](docs/data-model.md)）。

## 约定

- 代码标识符、注释用英文；**界面文案用中文**，集中放 i18n 资源（`zh-CN`），不要散落在组件里；文案遵循上面的 UI Copywriting Guidelines。
- 前端：TypeScript `strict`；Vue 3 `<script setup>`；状态用 Pinia；后端 API 类型由 OpenAPI **生成**，不手写。
- 后端：Python 3.11（Windows x64，macOS 原生架构）；类型标注；Pydantic v2；`ruff` + `pytest`；用户可见错误用中文"人话"，技术细节写日志。
- 大文件（GB 级影像）**不经渲染进程传输**，IPC/HTTP 只传路径与参数。
- Windows 路径含中文/空格是常态：所有子进程与 GDAL 调用都要测试中文路径；Python 进程设置 `PYTHONUTF8=1`。
- Electron 安全基线：`contextIsolation: true`、`nodeIntegration: false`，渲染进程只能通过 preload 暴露的白名单 API 访问系统能力。

## 旧代码速查（仅作理解业务用）

| 想了解 | 看哪里 |
|---|---|
| 菜单与功能真伪（真实/演示/半成品） | `..\CODE\YZPT\README.md` |
| 14 个红框算法的接入与脚本 | `..\CODE\YZPT\红框算法集成台账.md`、`MhGIS.MainSystem\wheat_traits\redbox\` |
| 参数解析入口 | `Mh.DataPreProcess\CommonTool\CSJX.cs`、`Forms\RedBox\RiceRedBoxAlgorithmCatalog.cs` |
| 表型筛选 | `YZPT.BXSX`、`Mh.DataPreProcess\Forms\FrmForecast / FrmRSquareLinear` |
| 数字小区 | `MhGIS.CommonTool\CommonTool\SZXQGL.cs`、`WinForms\FormNewRegion / FrmCopyRegion` |
| 实验 / 观测 | `Mh.DataManage\UI\ProjectlUI.cs / FrmAddProject / FrmObserve`、`Mh.DataAccess\ProjectManager.cs` |
| 旧库结构 | `MhGIS.MainSystem\bin\Debug\Data\AppData.db`（SQLite） |

## 开发与文档维护

环境、启动与检查命令统一见[开发指南](docs/development.md)。不要运行构建命令检查 Vue；E2E 使用 Vite 开发模式，只转换 Electron 脚本。仅修改文档时检查链接、决策一致性与状态，不运行无关构建或 GPU 测试。安装条件和未完成验收见[打包与发布](docs/release.md)，不能把脚本存在当成干净机器验收通过。

文档按主题维护：已完成任务从待办删除，持续有效的契约留在对应专题；历史过程查 Git，不再新增完成日志、迁移复盘或重复实施指南。修改／删除文档时同步所有入口与引用。运行时 `resources/agent-skills/`、资源与测试夹具说明按其实际职责保留。

测试范围（2026-11-16 用户更新）：不要求深色模式测试，也不要求窗口尺寸、分辨率矩阵或响应式断点验收。UI 自动化使用默认窗口与浅色模式，保留功能、交互、数据和错误恢复检查；不主动增加深色或多尺寸截图循环。现有主题与布局功能继续保留。
