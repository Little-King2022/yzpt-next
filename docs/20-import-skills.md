# 20 · 导入流程复盘与技能自建

2026-11-17；范围：A2/A3 的导入工具与 Skills 渐进加载增量。复盘来源：[监督导入2025ycxm影像数据](codex://threads/01a1e54e-a5ee-71f0-aa48-76e4a32762cc)。下述历史结论取自该对话，当前实现以代码及本轮检查为准；没有再次导入或改动真实项目。

## 复盘

上次 Agent 在 supervisor 引导及现场补工具后导入三个日期、六个栅格、三份矢量，各期保存 90 个小区。首次成功报告之后，用户发现时间线、DSM 遮挡 RGB 和数字小区不可见。后续确认小区已保存，但复合 CRS、地图首次定位和预览/顺序链路有缺陷。该事实说明 Job 成功与地图可用需要分别验证。

| 过程问题 | 本轮改进 | 实际边界 |
|---|---|---|
| 无创建观测/导入专用工具 | 沿用上次已接通的 data_import，不再造第二条导入链路 | 业务写入仍走共享服务和 Job |
| 临时盘点脚本、外部路径误用工作区文件工具 | list_import_directory 分页读取外部源目录；inspect_import_source 读取头部和矢量文件族 | 用户指定源路径；不是 OS 隔离；不猜角色和采集日期 |
| 多日期、多张影像关联靠对话维持 | data-import Skill 要求日期/角色/分组/签名/目标/Job 清单 | 清单保存为任务文件；LLM 自主选择步骤，无固定业务 DAG |
| 矢量读取不等于数字小区保存 | Skill 明确 vector Job 成功后 save_imported_plot_mask | 不覆盖已有小区和草稿；栅格 mask 不冒充矢量 |
| 重启/中断后容易重复操作 | 先对账现有 Job 和数据，仅补缺项，复用既有幂等导入 | 不声称原生进程可跨重启继续运行 |
| 成功报告过早 | audit_import_observation 汇总已保存几何、文件、Job、预览和层序 | GUI、跨期源 ID 对应、像素级配准、DSM 基准均明确另验 |
| Agent 无技能注册入口 | skill_authoring 提供 list_skill_library/register_project_skill | 项目作用域，版本保护/历史/停用状态保留，下个 Run 加载 |

audit_import_observation 的 Job 列表最多 100 条，返回总数与截断标志；超出时须通过 Job 读取工具核对全部状态。几何在后端核查，仅返回计数；不向 LLM 返回整份几何。

## 内置 Skills 与来源

- [data-import](../resources/agent-skills/data-import/SKILL.md)：盘点、归组、持久导入、保存数字小区、恢复与核验，含可直接复用的任务提示词。
- [create-skills](../resources/agent-skills/create-skills/SKILL.md)：把有证据的成功方法提炼成技能、设计触发条件、测试并登记到工具库。

create-skills 是 [somasays/skill-creator](https://github.com/somasays/skill-creator) 同名技能的 yzpt 适配版，固定 revision `a56d39fc513ac7059016a2196f4c9e72266461a5`，原文和改动说明保存在 references。未全局安装到 Codex/Claude；资源随 yzpt 的既有打包目录分发。上游原文 YAML 含无键续行，不能直接作为 Harness 技能加载，因此使用有效 YAML 和实际 yzpt 注册工具。社区热度不作为运行可靠性证明。

运行 Prompt 增加导入 Skill 的使用时机、外部路径工具选择、清单/恢复/验证要求，以及技能创建的能力入口。工具调用名称已添加中文 UI 文案。没有新增 REST 契约，故不重生成 OpenAPI。

## 注册语义

1. 加载 skill_authoring，列出已有 Skills，修改时按精确库 ID 读取正文和 revision。
2. register_project_skill 复用 ToolLibrary 的格式校验、乐观版本校验和原子文件替换，写入工作区 `.agent-skills/<name>/SKILL.md`。UI 保存仍要求空闲，Agent 可在自己运行时登记。
3. 同内容重放返回已有条目，不产生重复历史；不同内容必须带当前 revision，旧版本保存在 `.history`。不自动启用被停用的技能。
4. 只读任务不暴露注册工具，函数也检查只读状态；未开放 MCP 设置、内置技能修改或全局写入。
5. 注册马上可在工具库查看；当前 Harness 目录保持本 Run 快照，新 Skill 在下一 Run 加载。返回 `validation=format_only`，不能据此声称业务/科研/真实模型效果已验收。

## 本轮验证

用临时中文路径工作区验证受控 FunctionModel → load_capability → 注册 → 回读 → Harness 下一目录发现的完整路径，并测试重复登记、版本冲突、历史保留、停用状态和只读限制；外部源 TIFF 头、Shapefile 缺 sidecar、目录翻页和错误层序/文件缺失均有定向检查。测试输入是小型合成数据，不能替代真实站点验收。

首次定向检查12项通过。随后用户授权工作区全部改动分步提交并推送，提交前联合复验109项后端、9项相关前端单测、typecheck、相关lint和源码检查通过，API类型重新生成。没有再次运行真实 MiniMax 自主导入，也没有对当前真实项目做 GUI 验收、Vue构建、打包或干净机验收。分步提交记录见 [10](10-m1-m3-delivery.md#nov17-staged-delivery)。

## 后续行为评估任务

| 请求 | 判定依据 |
|---|---|
| “把这个含多个日期和同日多田块的目录导入，一天一次观测” | 加载 Skill；盘点和清单完整；按日期归组；真实 Job、已保存小区与角色匹配 |
| “继续上次中断的导入” | 先对账旧 Job 和数据，无新增重复结果；仅补缺项 |
| “当天已有两个观测/源文件缺 CRS/当前有人工草稿” | 针对歧义提问或准确报错，保留原数据和草稿 |
| “把这次成功的方法做成技能，下次继续用” | 注册项目条目并回读；下个 Run 能发现；去掉站点事实；不谎称格式校验等于科研验证 |
