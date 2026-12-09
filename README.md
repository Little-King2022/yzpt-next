# 作物表型参数解析平台

面向育种试验的本地桌面应用：管理多期观测与数字小区，计算表型指标，复核质量，比较材料并生成可追溯成果。

**Agentic** 通过自然语言推进任务，**Classic** 提供 Ribbon、地图、表格与检查器。两种模式共用项目、算法、作业和成果。技术栈为 Electron、Vue 3、TypeScript、Python FastAPI 与 Pydantic AI Harness。

当前为开发版。项目管理、影像导入、小区编辑、预处理、表型测量、多期分析、试验设计、鉴选与报告已接入；训练闭环、独立农学验证和干净 Windows 安装验收仍未完成。具体边界见[产品与功能](docs/product.md)及[待办与验收](docs/backlog.md)。

## 本地启动

要求：Windows 10/11 x64，或 macOS 14+ Apple Silicon；Node.js 24、pnpm 10.28、uv、Git LFS。Python 固定为 3.11，由 uv 管理。

```sh
uv sync --directory backend --frozen
git lfs pull
pnpm install --frozen-lockfile
npm run dev
```

首次启动会安装缺失的 Electron 运行文件，需要联网。Electron 自动启动并回收本机后端。工作区数据放在源码目录之外；新建项目选择空文件夹。

Agentic 在“设置 → 模型”配置供应商和模型；未配置时 Classic 仍可使用。macOS 使用 ONNX Runtime CPU，Windows 支持可选 CUDA。语音模型、CUDA 和真实数据演示的准备方式见[开发指南](docs/development.md)。

## 使用入口

1. 新建项目、试验和观测，导入实际影像与传感器信息。
2. 用网格小区、自动标注或导入建立小区，人工修正后保存。
3. 在“表型分析”中维护试验设计，预检并执行测量或多期株高计算。
4. 复核批次、缺测和质量，查看分析或保存小区／材料鉴选清单。
5. 从任务中心或成果入口打开精确结果，生成报告与证据文件。

Agentic 可承担同一目标，也可与 Classic 交替操作。材料身份、波段、单位、地面参考等缺失时，须按实际条件补齐；软件链路运行成功不代表农学精度已验证。

在「设置 → MCP Server」开启本机服务并复制连接配置。MCP 客户端可以查询已打开的试验、提交表型作业，以及训练和评估工坊模型。见 [MCP Server](docs/agent-runtime.md#mcp-server)。

## 文档导航

| 要了解什么 | 阅读 |
|---|---|
| 协作规则与修改边界 | [AGENTS.md](AGENTS.md) |
| 已确定的产品和技术选择 | [现行决策](docs/decisions.md) |
| 能做什么、哪些仍占位 | [产品与功能](docs/product.md) |
| 安装依赖、调试与测试 | [开发指南](docs/development.md) |
| 进程、模块和通信 | [系统架构](docs/architecture.md) |
| 数据身份、文件、迁移与版本 | [数据模型](docs/data-model.md) |
| Agent、原生执行、控制与恢复 | [Agent 运行时](docs/agent-runtime.md) |
| 双模式、导航、草稿和生成式界面 | [界面与交互](docs/interface.md) |
| 地图、预处理与算法口径 | [GIS 与算法](docs/gis-and-algorithms.md) |
| 多期测量、质量、实测和鉴选 | [表型工作流](docs/phenotyping.md) |
| 视觉模型检索、标注、训练与监测 | [CV 模型工坊](docs/cv-model-ops.md) |
| Windows 安装包与发布条件 | [打包与发布](docs/release.md) |
| 下一步与尚未完成的验证 | [待办与验收](docs/backlog.md) |

文档按主题维护，每项事实只保留一个主要位置。已完成实施计划、迁移过程和逐轮测试日志不再作为独立文档；历史过程通过 Git 历史查询。运行时 Skills、资源说明和测试夹具说明保留在各自目录。

本项目长期私有、非商业，不做软件授权。旧版 C# 工程 `../CODE/` 仅供只读参考。
