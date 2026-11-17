---
name: create-skills
description: 当用户要求创建技能、把成功工作流沉淀为 Skill、改进已有 SKILL.md，或让 Agent 注册可复用流程到工具库时使用。指导从证据提取流程、设计触发条件、编写与验证，再通过 skill_authoring 注册项目技能。
---

# 创建并登记 yzpt Skills

本技能从 somasays/skill-creator 的 create-skills 创建流程导入并针对 yzpt Pydantic AI Harness 适配。上游是 Claude 技能，不能照搬其目录或工具命令。来源与原文见 `references/SOURCE.md`、`references/upstream.txt`；普通创建无需读取全文。

## 从任务证据提炼

- 提取用户目标、触发场景、真实输入、可用工具、成功路径、失败修正和验收依据。当前对话已足够时直接编写，不重复询问。
- 技能保存可复用的方法；业务事实每次重新查询。去掉站点绝对路径、日期、数量、对象 ID、密钥、原始私有影像和聊天全文。
- 区分 Skill（指导选择和核验）、脚本工具（可执行函数）、Recipe（可复现算法参数）和业务数据。技能文本不创建不存在的 tools，也不证明科学有效性。

## 编写

1. 加载 `skill_authoring`；调用 `list_skill_library` 检查已有名称和相关技能，有 `next_offset` 时翻页。修改已有项目技能时用精确 `skill:project:<name>` 读取正文与 revision。
2. 名称为 2–64 位小写字母、数字、连字符，以字母开头，使用业务语义。不要以 hash、UUID 或站点名命名，不无意遮盖内置/用户技能；优先改进已有项目技能。
3. 编写如下格式的 UTF-8 文本（YAML 中含冒号等特殊字符的 description 要加引号）：

```markdown
---
name: example-workflow
description: 当用户要求……且输入为……时使用；完成……并核验……
---

# 工作流名称

说明目标、需要重新绑定的输入、实际工具、关键校验、恢复策略、输出证据和限制。
```

4. description 写触发情境与输出；正文保持简短，按需展开。只使用已发现的真实工具和正式业务服务，不用直接写数据库的脚本。说明危险冲突、缺输入和失败后如何继续；不把 LLM 推理固化为业务 DAG。
5. 当前注册工具只保存 SKILL.md。不得引用没有安装的 scripts/references/assets；需要可执行代码时先通过项目脚本工具登记并实际验证，技能只引用实际工具名称。不要使用 Claude 的 `~/.claude/skills` 或 npx 全局安装目录替代 yzpt 工具库。

## 验证、登记与复用

- 至少准备正常请求、缺输入/冲突、重试/恢复三个用例及可核对结果。业务验证使用临时项目或现有授权范围，不能为测试而修改用户源数据。避免为了创建技能执行一次昂贵的全量导入。
- 用 `register_project_skill(name, content, expected_revision?)` 登记。新建不传 revision，更新传刚读取的 revision；冲突后重新读取并合并，不能省略 revision 强行覆盖。
- 工具检查格式和版本，保留历史、保留停用状态；不会执行脚本，也不会自动证明业务或科学正确。回读 `list_skill_library(identifier=返回ID)`，核对正文、revision、enabled。
- 注册后立刻出现在工具库，**下一个 Run** 才进入 Harness 技能发现；不要声称当前 Run 已热加载。当前任务可根据已写好的流程继续，不能伪造调用记录。
- 回复技能 ID、可用时机、实际验证范围和未验证事项。真实模型行为测试未做时明确说明，后续据真实失败继续修订。
