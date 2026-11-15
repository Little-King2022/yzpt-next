# AGENTS.md — yzpt-next

本目录是"育种表型信息筛选平台"的重构工程（Electron + Vue 3 + TS + Python FastAPI）。开发前先读 `README.md` 与 `docs/`。
本文件是给所有协作者与 AI 代理的**权威约定**；`CLAUDE.md` 只是对它的引用。

## UI Copywriting Guidelines

Follow a concise, professional, product-oriented UI writing style. The interface should communicate through visual hierarchy, component structure, icons, labels, and data rather than explanatory paragraphs.

Do not explain the interface to the user. Build an interface that speaks for itself.

Treat UI as a product, not a tutorial. Don't explain what the user can already understand from the interface.

### 在本项目中的落地（由上述准则推导，决策 D-22）

开发前端页面时**默认不添加解释性文本**。具体做法：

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
3. 决策以 `docs/00-decisions.md` 为准；与文档冲突的做法先问用户，不要自行偏离。功能范围与优先级以 `docs/01-scope.md` 为准。
4. 业务依据顺序：V2.0 设计稿（`..\DOC\参考资料\250218-...pdf`）> 旧代码实际行为 > 旧 README。发现不一致时记入 `docs/00-decisions.md` 的待定项，不要悄悄选一个。
5. **不写假数据、不做演示性固定结果**。未实现的功能通过命令 `flag` 处理（见 `docs/03-ui-ribbon.md` §3）：`wip` = 保留入口、不执行；`stub` = 打开完整交互界面但执行动作禁用（辐射校正、几何校正、空间配准，见 D-21）。
6. 未经用户同意不执行 `svn` / `git` 的提交与推送；不把 `node_modules`、`.venv`、`dist`、`*.tif` 等纳入版本控制。
7. **个人私有、非商业项目（D-33）**：不开源，**不考虑开源许可证与合规**——不加 SPDX 文件头、不做依赖许可证准入或扫描、不维护第三方声明。也**不做授权/注册码/机器指纹/试用限制**；不要把旧 `Registion/LL.Register` 的逻辑搬进来。
8. **仓库卫生**：不提交密钥/令牌、旧 venv、旧闭源 DLL（新架构不需要）、GB 级影像。
9. **模型**：自有模型随软件与仓库提供，放 `resources/models/<id>/`（ONNX + `model.json`），`.onnx` 用 **Git LFS** 存储（D-32/D-33）；不要把大文件以普通 Git 对象提交。
10. **版本控制**：私有 GitHub 仓库（Git + LFS），`main` 为主干，不导入旧 SVN 历史；提交前确认无密钥。
11. **小区编码用短码（D-20）**：`{区划码6位}{实验编码}{田块号}{小区序号}`，如 `320682RGT01F01P001`；不含日期、观测号、校验码，也不反向解析（见 `docs/06-data-model.md` §4.1）。

## 约定

- 代码标识符、注释用英文；**界面文案用中文**，集中放 i18n 资源（`zh-CN`），不要散落在组件里；文案遵循上面的 UI Copywriting Guidelines。
- 前端：TypeScript `strict`；Vue 3 `<script setup>`；状态用 Pinia；后端 API 类型由 OpenAPI **生成**，不手写。
- 后端：Python 3.11 x64；类型标注；Pydantic v2；`ruff` + `pytest`；用户可见错误用中文"人话"，技术细节写日志。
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

## 常用命令

```powershell
uv sync --directory backend --frozen
git lfs pull
pnpm install --frozen-lockfile
node apps/desktop/node_modules/electron/install.js
pnpm dev
pnpm typecheck
pnpm test
pnpm backend:test
pnpm test:e2e
pnpm lint
pnpm api:generate
```

不要运行构建命令来检查 Vue 代码。`test:e2e` 在 Vite 开发模式运行渲染进程，只转换 Electron 脚本。打包属于 M7，尚未配置安装器。
