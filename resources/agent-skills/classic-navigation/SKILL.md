---
name: classic-navigation
description: 当用户要求多个 Classic 页面入口、列举可打开页面后生成按钮，或页面 UI 生成失败需要恢复时使用。用类型化导航工具生成可点击入口，避免手写 OpenUI 程序、重复渲染和界面探针。
---

# Classic 页面入口

单个已知目标直接调用 `show_classic_page`，不必为了一个按钮加载技能。多个目标使用一次 `show_classic_pages`，服务端负责组件、项目归属与引用校验。

## 页面与目标

| page | 页面 | 最小目标 |
|---|---|---|
| overview | 实验概览 | experiment_id |
| map | 观测地图 | observation_id 或 dataset_id |
| attributes | 数字小区属性 | observation_id |
| table | 导入表格 | 表格 dataset_id |
| tasks | 作业 | 无 |
| catalog | 数据目录 | 无 |
| phenotyping | 表型工作台 | 可指定实验/观测 |

使用每次请求的新鲜绑定、明确引用或领域读取返回的真实 ID。绑定已给出完整实验和观测时直接使用，不扫描源目录、数据库、源码或执行日志。影像不是表格数据，数字小区属性页也不需要先查找表格数据集。

只问“能打开哪些页面”时直接列举七类页面及必要目标，不提前生成按钮，也不逐个读取全部观测来检查表格。用户随后要求生成按钮时再执行。需要具体目标或表格是否存在时，用 `list_classic_pages(include_targets=true)` 一次读取实验、日期和表格目标；有 next_offset 再翻页，不用 read_observation 循环盘点影像。查询表格入口不能变成影像/小区/科研验证任务。

## 调用

- 全部可用入口：直接 `show_classic_pages()`；按页面类型选择用 `show_classic_pages(pages=["overview","map","attributes","tasks","catalog","table","phenotyping"])`。服务端读取真实目标，避免模型抄写数十个长 ID；没有数据的页面以 unavailable_pages 返回。可加 experiment_id 限定实验。超过 64 个入口时缩小范围。
- 单个入口：`show_classic_page(page="overview", experiment_id="<实际ID>", label="查看试验")`。
- 多个入口：`show_classic_pages(links=[{"page":"overview","experiment_id":"<实际ID>","label":"查看试验"},{"page":"map","observation_id":"<实际ID>","label":"查看观测"},{"page":"tasks","label":"作业"}])`。links 是 JSON 数组，不用 `{"item":...}` 包裹。标签简短，不附操作教程。
- 承接“把刚才列出的页面做成按钮”时保持上一轮已说明的范围。多个实验或日期都用明确标签，不擅自挑选第一条作为当前目标。缺少确实必需的数据时只说明缺失的入口。
- 批量失败返回 `invalid_index`（从 0 开始）；只修正该条的对象关系或 ID，整批失败不会发布一部分按钮。再次调用会替换当前 Run 的同一导航菜单，不叠加副本。
- 返回 `status=rendered` 和 `rendered` 非空表示按钮已经发布，简短收尾即可。用户点击才跳转；不要声称已经替用户切换页面。

## 恢复

导航不要同时调用 `render_ui`。它用于真实任务需要的表单、结果图表等自定义界面；普通 Button 的点击会作为 Agent 后续输入发送，不能冒充本地 Classic 跳转。

若自定义 OpenUI 程序失败，按工具 `recovery.issues` 修复所列语句；每行一个 `name = Component(...)`，位置参数按签名顺序，所有引用都要定义。不反复提交相同参数、不创建“测试/探针”界面、不删除从未成功创建的 surface。不为解决 UI 格式问题重复导入、修改业务数据或执行脚本。
