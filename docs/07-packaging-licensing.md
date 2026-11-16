# 07 · 打包与发布

> 决策 D-33（取代 D-16 – D-18）：本项目是**个人私有、非商业**项目，**不开源、不考虑许可证合规**；同时**不做软件授权**（无注册码、机器指纹、试用限制）。旧版的 `LicenseValidator`、`授权工具.exe`、未激活即退出的逻辑一律不迁移。

> 2026-11-16 基线：main `09bac42c707678aaf098684191817abe95f1e581` 已有 Windows 安装器脚本；Agent 相关打包仍为开发要求。后续顺序按 [08 路线图](08-roadmap.md)，原生执行见 [13](13-agent-harness.md)。脚本存在、构建机可导入依赖、生成安装包和干净机器验收通过是不同状态，必须分别记录证据。

## 1. 目标产物

- **Windows x64 安装包**（NSIS，`electron-builder`），支持静默安装与卸载；默认**按用户安装**（免管理员），可选"所有用户"。
- 安装包包含独立 Python 运行环境；GPU 相关大依赖与模型的分发策略见 §3。“离线安装”不代表配置的云端 LLM 或远程 MCP 可以离线调用；未配置模型凭据时 Classic 仍须可用。
- 便携版（zip）用于测试与演示，属于后续产物，当前脚本仅生成 NSIS。
- **私有源码仓库**（GitHub，模型权重走 Git LFS）与私有发布页（安装包 + 校验和 + 更新日志）。

## 2. 当前流水线与后续打包要求

### 2.1 已有脚本

在 Windows x64 构建机执行 `pnpm package:win`（或 `npm run package:win`），入口为 `resources/tools/package_windows.mjs`。构建机需要 uv 管理的 Python 3.11、pnpm 依赖和已拉取的 Git LFS 模型。脚本当前执行：

1. 校验随附模型的 SHA-256，创建 `artifacts/package-win-*` 暂存目录。
2. 复制 uv 定位的独立 Python，排除原 `site-packages`；由 `uv export --frozen --no-dev --no-emit-project` 导出生产依赖，再安装进暂存解释器的 `Lib/site-packages`。
3. 用暂存解释器执行 FastAPI、rasterio、geopandas、ONNX Runtime 等导入自检，再构建 Electron / Vue。
4. 汇集 `backend/app`、`backend/algorithms`、`resources/seed`、`resources/models` 与独立 Python，通过 electron-builder 生成 NSIS。
5. 生成 `SHA256SUMS.txt`，输出安装包路径。

`pnpm build` 只生成 `apps/desktop/out/`，不生成安装包或可搬运 Python。上述导入自检不能代替安装、升级、退出回收、GPU 执行或干净机器验证；OpenAPI 漂移检查与 §7 验收也未由该脚本自动完成。首次打包可能下载依赖和打包工具，当前不承诺全程离线构建。

### 2.2 原生 Agent 的增量要求

- **解释器可搬运**：安装后通过明确的受管 Python 绝对路径启动后端和 Agent 脚本，不依赖作者 venv、用户 `PATH`、用户另装的 uv、Git 或开发用 Node。能力若确需外部命令，单独探测并报告缺失，不能默认开发工具存在。
- **资源完整**：按 A0 锁定的版本纳入 Pydantic AI / Harness 及实际使用的 provider extra；把随附 Skills 的 `SKILL.md`、引用资源、原生执行辅助脚本和已实现报告模板加入打包清单。当前脚本不会自动包含任意新增的 `resources/` 子目录；版本/hash 与运行记录必须可追溯。
- **原生执行**：验证 Windows PowerShell / 已检测的 PowerShell 7、中文与空格路径、UTF-8、stdout/stderr、取消和进程树回收。不把 Docker、WSL、云沙箱或虚拟化组件作为安装依赖；工作目录和子进程不是安全隔离。
- **环境与凭据**：模型凭据保存在应用级受保护存储，不打进安装包或测试日志；无 Key、模型服务不可达时 Classic 正常工作，Agent 显示真实配置/连接状态。运行中不静默替换 GDAL、ONNX Runtime、CUDA 组合。
- **离线构建准备**：需要离线打包时，预热实际依赖和构建工具缓存并实测；不把 `uv sync` 或已有 wheelhouse 当成验证通过。
- **VC++ 运行库**：检测和按需安装 VC++ 2015-2022 x64 运行库仍为待实现/验证事项，现有脚本没有对应安装逻辑。
- **代码签名**：当前配置 `signAndEditExecutable: false`；自用不强制签名，不能宣称已签名。出现 SmartScreen/杀毒兼容问题时再评估，不作为新增审批门。

## 3. 体积与 GPU 策略（O-06，按 A0 / A6 / A7 实测）

当前后端以 ONNX Runtime 推理为基础，CUDA 运行库沿用独立用户运行时目录的配置，未包含在现有安装脚本中；未配置时回退 CPU。下表是原规划的比较方案，不代表已发布三种安装包，也不要求为 Agent 接入先加入完整 PyTorch 训练环境。

旧环境参考：venv 约 1.1 GB，模型目录约 1.2 GB（含分片重复）。torch 的 CUDA 版本本身很大，且自带 CUDA/cuDNN 运行库。

| 方案 | 做法 | 优点 | 缺点 |
|---|---|---|---|
| A 一体包 | 安装包内含 CUDA 版 torch + onnxruntime-gpu + 全部模型 | 离线一次装好，体验最好 | 安装包可能达数 GB；GitHub Release 单文件有大小限制，需要分卷或换托管 |
| B 核心包 + GPU 运行时包 | 主包含 CPU 版依赖与 API；"GPU 加速包"按需安装（可离线下载） | 主包小；便于分发与镜像 | 实现与测试复杂度高；首次多一步 |
| C 以 ONNX 为主 | 把可导出的模型统一导出 ONNX，用 `onnxruntime-gpu`；仅个别算法保留 torch | 总体积最小 | 需为每个模型做导出与精度对拍 |

自有模型随软件提供（`resources/models`，D-32/D-33），用户也可在“自动标注 → 添加模型”装入符合当前任务契约的模型。A6 引入训练后再记录新增依赖、体积与安装方式；保留 CPU 回退及既有 ONNX 模型的可用性，以实际构建和干净机器结果选择方案。

分发时需检查：显卡驱动版本是否满足所选 CUDA 要求（不满足则明确提示并回退 CPU）；多显卡时的设备选择；显存不足的友好提示。

## 4. 更新（F-SYS-08，P2）

- `electron-updater`：更新源可用 GitHub Releases，国内可配镜像/通用（generic）源；**必须支持离线更新包**。
- 工作区 schema 迁移独立于应用更新（见 06 §6），升级前备份要在 A1 实现并验证，包含当前 `0001` 到新 head 的首次迁移和 WAL 中的数据。不得只复制正在使用的 `yzpt.db` 文件就宣称备份完整。
- 升级前显示变更日志；保留上一版安装包。应用回滚不等于数据库降级；schema、Harness 快照或 artifact 格式不兼容时保留原记录并明确恢复办法，不能用旧读取器强行打开新格式。

## 5. 仓库与模型（D-33）

- 私有 GitHub 仓库，`main` 为主干；不导入旧 SVN 历史。
- **不提交**：密钥/令牌、`node_modules`、`.venv`、安装包、GB 级影像、旧环境与旧闭源 DLL（新架构不需要）。
- **随附模型**：`resources/models/<id>/`（ONNX + `model.json`），`.onnx` 由 **Git LFS** 存储（克隆后执行 `git lfs pull`）；`model.json` 记录名称、结构、sha256、来源、输入尺寸、类别与默认阈值。
- 不做许可证扫描、SPDX 文件头、第三方声明或贡献者协议。

## 6. 安装目录与权限

- 程序目录只读；**所有可写数据放用户目录**：`%APPDATA%\YZPT`（设置、日志）、用户选择的工作区、`%LOCALAPPDATA%\YZPT\cache`。
- 默认工作区位置建议 `文档\YZPT Workspaces`；提醒避免放在 C 盘系统目录与受控目录。
- 模型库：随包的只读模型在安装目录；用户下载/导入的放 `%APPDATA%\YZPT\models`。
- 随包 Skills 只读；用户/项目 Skills、会话状态、原生命令脚本与日志按 06、13 的目录约定存放。`results/agent/<agent_run_id>/` 的运行依据不能随通用缓存清理删除。
- 当前 NSIS 配置 `deleteAppDataOnUninstall: false`，保留应用数据；工作区始终保留。用户数据清理若后续提供，须作为独立且对象明确的操作，不能声称已有卸载清理询问流程。

## 7. 发布检查清单

- [ ] 干净系统冒烟通过（Win10 22H2、Win11 各一台，含无 NVIDIA 驱动的机器验证回退）
- [ ] 安装/卸载/升级流程；中文路径与带空格路径安装
- [ ] 无 uv、Git、开发用 Node 的机器上，后端与 Agent 使用随包 Python；Skills、脚本、模板均可读取
- [ ] 无模型 Key 时 Classic 可用；配置模型后真实工具回合与 UI 流可用，不依赖 Sandbox
- [ ] 原生长任务、子 Agent Job、取消与整应用退出均有真实进程回收证据；重开不会重复提交副作用
- [ ] `0001` 工作区升级前备份、升级后数据可读；会话/快照格式兼容性与恢复路径有记录
- [ ] 仓库扫描：无密钥
- [ ] 随附模型已 `git lfs pull`，sha256 与 `model.json` 一致
- [ ] SHA-256 校验和与发布说明已生成
- [ ] 用户手册与快速上手文档随包/随仓库提供
- [ ] 版本号、构建号、构建时间、提交哈希写入"关于"

清单由实际发布验收填写，不因文档更新自动勾选。仅修改本文件时检查链接、状态和决策一致性，不运行打包或 GPU 测试；真正改变打包、运行时依赖或执行代码时，再按受影响能力运行必要验证并回写 10。

