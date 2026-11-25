# 界面与交互

Agentic 是三栏任务工作区；Classic 保留 Ribbon、资源管理器、地图／文档与检查器。两种模式复用 [stores](../apps/desktop/src/stores/) 和领域服务，不各建一份项目或成果。

## 模式与上下文

新用户默认进入 Agentic，既有布局升级保留 Classic，之后记忆最后模式。切换保留项目、观测、图层、选择、表单与草稿，不重置项目、不重提 Job，也不把普通模式切换变成保存确认。

Agentic 左侧组织导航和会话，中间承载用户目标、回答与活动，右侧承载成果、任务、地图和预览。用户消息右侧气泡，Agent 回答左侧无气泡；只显示公开计划与工具事实，技术日志折叠。后台完成刷新状态，不抢焦点、不强迫跳转或滚动。

无项目时使用主页运行时；打开项目后，全局会话与项目会话分组显示。全局会话请求用 `X-Agent-Scope: home`，不误带项目引用和观测绑定。项目打开事件在该次 Run 结束后执行；主页文件和历史会话仍保持原作用域。

## 精确导航

对象入口共用 [entity_navigation.py](../backend/app/services/entity_navigation.py)与 `GET /api/v1/navigation/{kind}/{identifier}`，前端通过 [classicNavigation.ts](../apps/desktop/src/app/classicNavigation.ts)等共享入口消费。

实体引用以稳定类型、ID 与作用域定位；后端解析所属试验／观测、目标文档、选中项和历史快照。旧 `{type,id}` 仍可解析，跨工作区不能靠当前选中项补错身份。

解析目标 → 离开保护 → 一次提交 UI 切换。失败、取消、目标不存在或迟到请求不能部分改变模式、上下文、选择和草稿。跨工作区走显式项目打开流程，不能隐式换库。

历史测量打开计算时的几何和证据；源被改或删除时仍可看冻结结果，并显示源可用性。无效成果 ID 不回退到另一条“最新结果”。导航只改 UI，不创建 Run/Job，不改变运行绑定；生成一个入口不等于用户已经打开它。

## 编辑与异步状态

- 表格文档固定数据集，标题、分页、排序和总数属于该目标；请求带工作区、目标与代次，丢弃迟到响应。
- 元数据草稿绑定对象和基线 revision；外部刷新不等于放弃编辑。冲突保留双方，保存使用版本校验，重开可恢复。
- 小区编辑保留撤销／重做和已保存边界的区别。Proposal 可用于差异与冲突处理，已授权且无冲突的普通修改无需额外审批；真实冲突不能被后台覆盖。
- 已提交结果标题与范围来自 request/snapshot，不能用当前地图选择冒充历史分析范围。
- 输入框的停止按钮调用 Run 取消；仅终止浏览器流不构成业务停止。暂停、取消 Job、关闭会话和退出应用的区别见 [Agent 运行时](agent-runtime.md)。

## AG-UI 与 OpenUI

AG-UI 1.0 是主事件协议，Vue 用 schema 校验与 reducer 展示；旧 AI SDK UI 流仅兼容旧客户端／历史。运行事实与原始事件由后端持久化，重连按游标重放。

OpenUI Lang 是当前唯一生成式界面格式，A2UI 仅在旧记录读取／重放时转换，不改写历史。维护入口：

| 文件 | 责任 |
|---|---|
| [openui/schema.ts](../apps/desktop/src/agentic/openui/schema.ts) | Zod 定义受信组件库的唯一来源 |
| [generate_openui.mjs](../resources/tools/generate_openui.mjs) | 从同一库生成提示词与 spec |
| [library.json](../resources/openui/library.json) | 入库的生成资源，后端只读 |
| [agent/openui.py](../backend/app/agent/openui.py)、[openui_lang.py](../backend/app/agent/openui_lang.py) | 程序与动作校验 |
| [agent/openui_legacy.py](../backend/app/agent/openui_legacy.py) | 旧界面转换 |

`render_ui` 接收程序和可选 `surface_id`，同 surface 整体替换。后端核对组件、位置参数类型、引用、根节点、动作与媒体地址；不启用 `Query`、`Mutation`、`$` 数据绑定，数据来自已执行工具。禁止任意 HTML、代码执行或未校验动作。

程序通过 AG-UI `ACTIVITY_SNAPSHOT` 的 `openui`／`openui-draft` 发送，部分参数可流式预览。`@ToAssistant` 与无动作按钮回传同会话新输入，服务端核对消息确由已渲染程序声明，并附表单值；`@OpenUrl` 只允许公开 http(s) 并经系统浏览器打开。实体／Classic 导航组件只做本地跳转，不触发新模型轮次。

当前桌面依赖使用 `vue-lang 0.4.2` 与 `lang-core 0.4.1`；生成器从桌面 schema 和依赖读取实际版本。升级时保持渲染、生成与后端解释器兼容，检查生成文件，不因根目录另有依赖就假定兼容。模型仍走现有 Harness 直连，不使用 OpenUI Gateway、Autofix 或 React AgentInterface。

## 附件、办公文件与语音

附件与 @ 引用先进入轻量上下文，服务端重新核对标签和对象；模型按需读取 PDF 页、表格、矢量属性或栅格预览。视觉输入由模型能力配置控制，不能把全部附件内容默认塞进 prompt。

办公成果卡片显示实际 DOCX／XLSX／PDF，支持预览、另存为、系统默认应用打开与文件管理器定位。renderer 只传 artifact ID、动作和 scope；主进程经认证 API 解析文件，再校验真实路径与后缀。当前预览上限 25 MB；大文件仍可另存或外部打开。

Word 默认正文／表格宋体、标题微软雅黑，西文正文 Times New Roman、标题 Arial；已有文件不自动重排。网页预览不等于 Word/WPS 分页，openpyxl 不计算公式，PDF 文本校验不替代逐页视觉检查。领域报告仍使用科学快照。

听写为本地 SenseVoice，麦克风采样率与权限按实际环境处理。缺模型时禁用并给出原因；安装方法见[开发指南](development.md)。自动注入音频验证不代替真实麦克风和中文输入法人工验收。

## 对话、推荐与归档

编辑提问／重新生成从该消息之前的上下文建立新运行，复用该消息的附件与绑定；旧运行和业务成果保留。继续生成与带预算的继续运行各自记录新 Run，不重写原执行事实。普通回答隐藏常见内部标识，需要时仍可查看精确引用。

首页和可见分支最新成功／失败后提供任务推荐，依据真实上下文、结果与错误生成并校验事实引用。推荐生成不写对话历史；直接点击以新轮次发送并保留未发草稿，铅笔把文本插入输入框。切上下文、数据变化或 Job 完成后刷新；模型不可用时局部重试，不用固定推荐伪装模型结果。实现见 [recommendations.py](../backend/app/agent/recommendations.py)。

联网可在设置关闭；网页引用在右栏展示来源。朗读使用已启用且有 Key 的 DeepSeek 语音服务，会发送所选回答正文，区别于完全本地听写。Mermaid 完成后渲染，保留可复制原文。

会话归档可导入／导出可见问答、分支标题、时间与附件名称，导入创建新会话；归档不是工作区备份，不包含原文件、凭据、工具调用或领域绑定。完整审计与成果仍在原工作区。

## 控件、样式与键盘

中文文案集中在 i18n 资源；完整文案规范只维护于 [AGENTS.md](../AGENTS.md)。空状态用图标、短标题和主操作；提示仅用于只有图标的控件，内容为名称／快捷键。

Reka UI 提供行为原语，Element Plus 保留部分输入／表单，视觉统一使用 `--yz-*` token。矿物浅色、墨绿侧栏、石墨光谱三种风格与浅深主题独立，字体和对话字体可选择；主题功能保留，不扩充自动化测试矩阵。

Ribbon 和菜单复用命令注册表，`when` 控制上下文，`wip` 不执行，`stub` 只打开禁用执行的完整界面。右键和“更多”共用菜单；列表 Enter 打开、F2 重命名、Delete 删除确认、Esc 取消、方向键移动、菜单键／Shift+F10 打开菜单。输入法组合和文本编辑不触发全局快捷键；macOS 按平台映射主修饰键并显示 `CMD`。

统一设置入口使用 Ctrl+,（macOS 对应 CMD）。开发者模式默认关闭，开启后提供运行日志和 DevTools；不是第二套业务入口。
