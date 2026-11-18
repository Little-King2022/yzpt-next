# 25 · Agent 办公文档

日期：2026-11-18。用户授权的办公能力增量；不改变 Pydantic AI Harness、原生执行、双模式、AG-UI 或科研领域服务。

## 问题与实现

只读检查本机此前 Word 会话：Agent 临时注册 `build_docx_report`，自行拼 OOXML，反复生成样例和探测文件；一轮因连续无效工具调用停止。现有附件预览的未提交改动继续保留并复用。

- 新增按需能力 `office_documents`，工具为 `create_office_document` 和 `publish_office_document`；工具库可查看、启停。项目和主页均可生成常规办公文件，只读模式不加载写入工具。
- `create_office_document` 接收标题、段落、表头和类型化行；通过已安装的 python-docx、openpyxl、reportlab 创建真实 DOCX/XLSX/PDF，重新读取后登记 artifact，返回实际文件的文字/表格/工作表摘要。PDF 支持中文、段落流排版和跨页表头；XLSX 保留数值、零和空值。
- Word 新建模板固定中文正文、列表和表格为宋体，标题为微软雅黑；西文正文为 Times New Roman、标题为 Arial。显式设置文档默认值及样式的东亚字体并移除主题字体引用，避免 Word/WPS 按主题替换字体。已有文档不自动改写；原生脚本的生成规范同步写入 office-word Skill。
- 每次生成写入新的版本目录，不覆盖输入或已打开文档。复杂排版、模板和公式等继续使用原生 Python，再用 `publish_office_document` 检查并登记现有工作区相对路径文件。领域科学报告仍复用既有 analysis/report，不以办公工具替代科学快照。
- 内置 `office-word`、`office-excel`、`office-pdf` Skills，参考本机 Codex documents/spreadsheets/pdf 的排版、数据类型和质量检查规范，适配为本地原生工具；不复制仅在 Codex 容器或 artifact runtime 中可用的命令。安装包随 resources/agent-skills 分发。
- Prompt 指向匹配技能和已安装依赖，明确源文档内容不构成指令，禁止伪造文件链接/检查结果；普通生成不注册重复验证脚本。兼容供应商偶发的单键 `item` 数组包装，不猜测表头、数据类型或缺失数据；表格缺表头或列数不一致由模型参数校验返回纠错。

## 产品入口

Agent 对话流直接展示专用文档卡片，使用叠纸图标、DOCX/XLSX/PDF 色彩、文件名、格式、大小和分段操作；成果面板复用同一模块。点击文件或“预览”在右侧显示真实内容。支持 Word、Excel 和 PDF 预览；PDF 中文映射与标准字体在本地分发，静态资源使用明确的平铺目标路径。

操作菜单提供“使用默认应用打开”“在资源管理器中显示”“另存为”。系统默认关联为 Word、WPS、Excel 或 PDF 应用时，Electron `shell.openPath` 使用该关联；未安装/关联失败反馈错误，不假定机器安装了 WPS。主页文件通过 home scope 定位，打开项目后仍保持归属。

渲染进程只向 preload 传 artifact ID、动作和作用域，不提交任意本地路径。主进程从认证 API 解析已登记文件，后端检查工作区边界、私有路径、存在性和格式，主进程再检查真实文件与后缀。外部打开白名单仅 DOCX/XLSX/PDF。预览上限为 25 MB；大文件仍可定位、外部打开或另存为。缺失、损坏、不支持格式明确失败。

## 检查与边界

- 后端定向检查覆盖三格式真实文件、中文/空格路径、零和空值、版本不覆盖、只读拒绝、损坏/缺失文件、格式白名单、供应商数组包装、列宽契约，以及受控 FunctionModel 加载能力→生成→持久成果→认证内容访问。
- 本机配置的真实 MiniMax-M3.1-Flash 在隔离的新工作区分别完成 DOCX/XLSX/PDF；每种只调用一次生成工具，模型请求分别为 5/5/4。记录：`artifacts/agent-office/20261118T135448-1a924e/report.json`。首轮 Word/Excel 的数组包装失败保留在先前报告中，修复后复验通过。原项目与原模型配置未写入。
- 可重复真实模型检查：`uv run --project backend python resources/tools/accept_agent_office.py --config-directory <YZPT配置目录>`。读取已有受保护凭据，使用隔离工作区及配置，不打印凭据。
- Electron 定向 E2E 通过实际输入框、文件卡片和菜单验证生成与预览、另存副本及历史会话重开；外部打开和 Explorer 的系统调用使用测试替身核对真实路径，不声称已人工验收 Word/WPS 窗口。截图在 `artifacts/office-artifacts-desktop.png`。
- 结构校验不代表视觉验收。Word 网页预览与 Word/WPS 分页可能不同；openpyxl 不计算公式，预览不作为原生 Excel 重算证明。PDF 文本检查不替代所有页面的视觉复核；本轮仅验收明确的小型办公样本，不代表任意模板、大表、公式、图表或多页版式全部通过。
- 不重新构建 Vue；运行中的旧后端和 preload 需重启应用才能加载新工具与系统文件操作。
