# 07 · 打包与发布

> 决策 D-33（取代 D-16 – D-18）：本项目是**个人私有、非商业**项目，**不开源、不考虑许可证合规**；同时**不做软件授权**（无注册码、机器指纹、试用限制）。旧版的 `LicenseValidator`、`授权工具.exe`、未激活即退出的逻辑一律不迁移。

## 1. 目标产物

- **Windows x64 安装包**（NSIS，`electron-builder`），支持静默安装与卸载；默认**按用户安装**（免管理员），可选"所有用户"。
- 完整离线包（含 Python 运行环境）；GPU 相关大依赖与模型的分发策略见 §3。
- 便携版（zip）用于测试与演示。
- **私有源码仓库**（GitHub，模型权重走 Git LFS）与私有发布页（安装包 + 校验和 + 更新日志）。

## 2. 构建流水线

```
1. 前端构建     pnpm build            → apps/desktop/out/{main,preload,renderer}
2. 后端环境     uv sync --frozen      → 生成可搬运的 Python 环境（内嵌解释器 + site-packages）
3. 生成 OpenAPI 与 TS 客户端（构建前校验无漂移）
4. 汇集资源     resources/（模板、种子数据、示例、models/ 随附模型）
5. 打包         electron-builder      → NSIS 安装包（extraResources 带上 backend 与 resources）
6. 校验和       生成 SHA-256 清单，随发布页提供
7. 冒烟测试     干净 Windows 10/11 虚拟机：装→启动→建项目→导入示例影像→跑 1 个 CPU 算法 + 1 个 GPU 算法→卸载
```

要点：
- **后端环境必须可搬运**：不用带绝对路径的 venv（旧 venv 的 `activate.bat`、`pyvenv.cfg` 写死作者路径）。使用内嵌的独立 Python（如 `python-build-standalone`，或 `uv` 管理的 relocatable 环境），启动时用显式解释器路径，不依赖 `PATH`，也不要像旧版那样把 `pythonHome` 指向作者机器（那会导致启动即退出）。
- **可离线构建**：构建机预热 wheelhouse（torch CUDA、rasterio、open3d 等）。
- 安装器**静默检测并安装 VC++ 2015-2022 x64 运行库**（torch/opencv 依赖）。
- **代码签名**：自用不强制；如出现 SmartScreen/杀毒误报再考虑。签名不是 P0。

## 3. 体积与 GPU 策略（O-06，Spike 实测后定）

旧环境参考：venv 约 1.1 GB，模型目录约 1.2 GB（含分片重复）。torch 的 CUDA 版本本身很大，且自带 CUDA/cuDNN 运行库。

| 方案 | 做法 | 优点 | 缺点 |
|---|---|---|---|
| A 一体包 | 安装包内含 CUDA 版 torch + onnxruntime-gpu + 全部模型 | 离线一次装好，体验最好 | 安装包可能达数 GB；GitHub Release 单文件有大小限制，需要分卷或换托管 |
| B 核心包 + GPU 运行时包 | 主包含 CPU 版依赖与 API；"GPU 加速包"按需安装（可离线下载） | 主包小；便于分发与镜像 | 实现与测试复杂度高；首次多一步 |
| C 以 ONNX 为主 | 把可导出的模型统一导出 ONNX，用 `onnxruntime-gpu`；仅个别算法保留 torch | 总体积最小 | 需为每个模型做导出与精度对拍 |

自用分发以离线完整包为主（方案 A 或 C）：自有模型随软件提供（`resources/models`，D-32/D-33），用户也可在"自动标注 → 添加模型"装入其他模型。最终以 Spike S5 的实测体积为准。

分发时需检查：显卡驱动版本是否满足所选 CUDA 要求（不满足则明确提示并回退 CPU）；多显卡时的设备选择；显存不足的友好提示。

## 4. 更新（F-SYS-08，P2）

- `electron-updater`：更新源可用 GitHub Releases，国内可配镜像/通用（generic）源；**必须支持离线更新包**。
- 工作区 schema 迁移独立于应用更新（见 06 §6），升级前自动备份。
- 升级前提示变更日志；保留上一版安装包以便回滚；数据库迁移不可逆时写入升级说明。

## 5. 仓库与模型（D-33）

- 私有 GitHub 仓库，`main` 为主干；不导入旧 SVN 历史。
- **不提交**：密钥/令牌、`node_modules`、`.venv`、安装包、GB 级影像、旧环境与旧闭源 DLL（新架构不需要）。
- **随附模型**：`resources/models/<id>/`（ONNX + `model.json`），`.onnx` 由 **Git LFS** 存储（克隆后执行 `git lfs pull`）；`model.json` 记录名称、结构、sha256、来源、输入尺寸、类别与默认阈值。
- 不做许可证扫描、SPDX 文件头、第三方声明或贡献者协议。

## 6. 安装目录与权限

- 程序目录只读；**所有可写数据放用户目录**：`%APPDATA%\YZPT`（设置、日志）、用户选择的工作区、`%LOCALAPPDATA%\YZPT\cache`。
- 默认工作区位置建议 `文档\YZPT Workspaces`；提醒避免放在 C 盘系统目录与受控目录。
- 模型库：随包的只读模型在安装目录；用户下载/导入的放 `%APPDATA%\YZPT\models`。
- 卸载时询问是否保留用户数据（设置/日志），**绝不删除工作区**。

## 7. 发布检查清单

- [ ] 干净系统冒烟通过（Win10 22H2、Win11 各一台，含无 NVIDIA 驱动的机器验证回退）
- [ ] 安装/卸载/升级流程；中文路径与带空格路径安装
- [ ] 仓库扫描：无密钥
- [ ] 随附模型已 `git lfs pull`，sha256 与 `model.json` 一致
- [ ] SHA-256 校验和与发布说明已生成
- [ ] 用户手册与快速上手文档随包/随仓库提供
- [ ] 版本号、构建号、构建时间、提交哈希写入"关于"
