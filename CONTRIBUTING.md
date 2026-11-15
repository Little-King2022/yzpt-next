# 参与开发

个人私有项目（D-33）。提交前阅读 `AGENTS.md` 与 `docs/`。

克隆后执行 `git lfs pull` 取得随附模型。运行 `pnpm typecheck`、`pnpm test`、`pnpm backend:test`、`pnpm lint`。
桌面回归运行 `pnpm test:e2e`；Vue 使用开发服务器，不通过构建应用检查代码。

禁止提交密钥、旧环境、GB 级影像；模型权重放 `resources/models/<id>/` 并经 Git LFS 存储。测试数据在测试临时目录生成。

可用 `git config core.hooksPath resources/tools` 启用预提交检查。
