# 参与开发

采用 AGPL-3.0-only。提交前阅读 `AGENTS.md` 与 `docs/`。

运行 `pnpm typecheck`、`pnpm test`、`pnpm backend:test`、`pnpm lint`。
桌面回归运行 `pnpm test:e2e`；Vue 使用开发服务器，不通过构建应用检查代码。

新增依赖须先核验许可证，再更新锁文件与第三方清单。禁止提交真实坐标、影像、模型、密钥、闭源 DLL、旧环境。测试数据在测试临时目录生成。

Git 初始化与远程仓库由项目负责人决定。初始化后可用 `git config core.hooksPath resources/tools` 启用预提交检查。首次接受外部贡献前必须先解决 O-14（DCO/CLA），本文不替代该决策。
