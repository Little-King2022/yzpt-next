# 参与开发

个人私有项目（D-33）。开发先读 [AGENTS.md](AGENTS.md)、[README](README.md)，再按以下顺序读取现行指导：[00 决策](docs/00-decisions.md) → [01 范围](docs/01-scope.md) → [08 路线图](docs/08-roadmap.md) → [13 Harness](docs/13-agent-harness.md) → [14 工作台](docs/14-agent-workbench.md) → [15 执行指南](docs/15-agent-implementation-guide.md)。02、04、06 为架构/算法/数据依据；10–12 保留历史交付与 Classic/M4 规格，不覆盖新的 A 路线图。

当前代码为 M1–M4 与已有 Windows 打包基础，Agent 新能力仍待实现。开发从 A0 的实际版本、原生 Windows 和 Vue 流协议兼容性开始，随后按 A1–A7 小批推进；A2/A3 同批交付真实 Agent/Classic 闭环。Pydantic AI Harness、LLM 自主规划和原生代码执行已确定，不重复选框架、不加 Sandbox 前置条件、不先迁完全部旧算法或重写全部 API。

克隆后执行 `git lfs pull` 取得随附模型，开发依赖与启动命令按 README。验证与修改范围对应：仅修改文档时检查链接、决策优先级、现状/规划区分和验收描述，不运行无关构建、算法或 GPU 测试。实现变更运行受影响的 `pnpm typecheck`、`pnpm test`、`pnpm backend:test`、`pnpm lint` 等检查；接口变更通过 `pnpm api:generate` 更新类型，不手写生成文件。

涉及桌面交互、原生执行和恢复的变更，运行必要的 `pnpm test:e2e` 与真实 Windows 场景；Vue 使用开发服务器，不通过构建应用检查代码。涉及安装与依赖时按 07 验证随包环境，脚本存在不代表干净机器通过。领域能力验证真实数值与产物，Agent 验证实际工具/Job/事件，不能只凭流畅回答判成功。测试夹具与真实科研样例分开记录，CPU/GPU 一致性不等于对人工真值的精度验证；未运行的检查和缺少的真值如实说明。

每批实现更新 01/08 的状态与 10 的实际验证记录；新增实质决策写入 00。常规已授权实现与工具调用无需逐步审批，破坏性修改沿用业务确认；提交和推送仍须符合 AGENTS 的授权规则。

禁止提交密钥、旧环境、GB 级影像及含秘密的日志；模型权重放 `resources/models/<id>/` 并经 Git LFS 存储。合成测试数据在临时目录生成，真实私有样例存被忽略的验收目录，不加入产品假数据。分享诊断内容前去除凭据，并按需要脱敏路径、坐标和品种信息。不增加许可证扫描、SPDX 或公开贡献流程。

可用 `git config core.hooksPath resources/tools` 启用预提交检查。

