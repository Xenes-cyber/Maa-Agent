# 更新本地源码和回退代码

先结束当前执行器，再更新正在使用的目录。已有账号、机器配置、虚拟环境、作业和清单继续沿用。

## 从主分支继续开发

日常开发从更新后的 `main` 新建分支。在仓库根目录先用 `git status --short` 核对本地修改，保存好尚未提交的工作。当前分支为 `main` 且工作区干净时，可用 `git pull --ff-only origin main` 更新。若已出现分叉，先对照本地提交，避免覆盖独立改动。

更新包含目录调整时，按 [README](../README.md) 在原虚拟环境重新执行可编辑安装，再运行[离线验证](architecture.md#在-windows-上离线验证)。使用源码包更新时也应检查外部脚本的导入路径。

示例文件及[配置模板](./examples/agent.example.toml)已移入 [docs/examples/](./examples/)。本地脚本若直接引用旧示例路径，请更新文件参数。本机的 `config/agent.toml`、`config/profiles/` 和个人计划继续使用原路径。

## 刷新可编辑安装

在项目根目录打开 PowerShell。只更新代码且原环境已装齐运行依赖时，保留 pip 的默认构建隔离即可。pip 会在临时环境准备构建工具。首次安装或依赖发生变化时去掉 `--no-deps`，使用只读 MCP 时将 `.` 换成 `".[mcp]"`。

```powershell
$py = (Resolve-Path .\.venv\Scripts\python.exe).Path
& $py -m pip install -e . --no-deps
& $py -I -c "import maa_agent, importlib.metadata as m; print(maa_agent.__version__, m.version('maa-agent'), maa_agent.__file__)"
```

如果更新脚本使用 `--no-build-isolation`，当前虚拟环境需要自己提供 [构建工具](../pyproject.toml)。遇到 `setuptools.build_meta` 缺失时，改用上面的命令，或在该环境里依次运行以下命令。

```powershell
& $py -m pip install "setuptools>=77"
& $py -m pip install -e . --no-deps --no-build-isolation
```

版本检查使用 `-I` 排除当前目录的影响。更新到 v0.2.0 后，两个版本号都应为 `0.2.0`，路径应指向本次安装的源码。版本不同就先检查解释器和安装路径。

## 使用源码包更新

先备份本地源码修改，再将新版本解压到干净的项目目录。核对 [app/](../app/)、[game/](../game/)、[engine/](../engine/) 三个源码目录与 [pyproject.toml](../pyproject.toml) 同级。旧版的流程、识别和作业代码分别对应 [game/battle/workflow.py](../game/battle/workflow.py)、[engine/device/vision.py](../engine/device/vision.py) 和 [game/battle/copilot.py](../game/battle/copilot.py)。本地补丁按新路径核对后再迁移。

手动覆盖旧目录时，先把旧版单独放在根目录的业务包（如 `battle/`、`device/`）备份到项目外。如果还有旧 `maa_agent/` 目录，一并移出，避免 Python 优先加载旧包。完整更新源码、脚本和通用模板，保留本机的 `.venv/`、`config/`、`data/` 与运行记录。重新执行可编辑安装后，可用 `python -c "import maa_agent; print(maa_agent.__file__)"` 核对当前项目路径。使用旧导入的脚本请参照[导入迁移表](architecture.md#python-导入迁移)更新。

本次活动的 `data/copilots/act56side/` 和 `data/plans/act56side-*.json` 继续保留原文件。

## 更新调用脚本与技能

旧脚本中的 `raise-operator`、`level-operator` 和高风险公招现在需要[先预览消耗](cli-contract.md#消耗预览与旧脚本迁移)。用户批准后再提交一次令牌。把本机已安装的 Skill 同步到本版，例如 `maa-agent install-skills --client codex --update`。保留自己写的说明后再刷新。使用自选目录的客户端沿用 `--target DIR`。

## 更新后先检查路径与资源

只验证安装时，到版本检查和[离线测试](./architecture.md#在-windows-上离线验证)即可。下面的检查会连接设备并读取画面，请先取得授权，将活动代码替换为当前目标。

```powershell
python -m maa_agent doctor --activity act56side
python -m maa_agent observe --full
```

核对实际执行目录、有效资源路径、活动地图与当前画面，再继续活动清单。
仓库回归测试覆盖控制流程和已报告的页面文字样例；真实画面中的模板、放大 OCR 和编队识别以当前设备观察为准。

## 回退代码

用 `git rev-parse "v0.2.0^{commit}"` 核对本轮标签对应的提交。对照历史版本时，先确保本地已获取对应标签。

首个试用锚点是 `v0.1.0-alpha.1`（`1de286c`）。可用 `git rev-parse "v0.1.0-alpha.1^{}"` 核对提交。若要对照旧代码，先停止控制器，在单独目录检出该标签，隔离安装环境和运行数据。旧版本无法识别新的分账号熔断记录，切勿带着待核对的差额回退后继续操作。详细改动见[变更记录](./CHANGELOG.md)。

归并为三个源码目录之前的提交是 `809e590`。更早的两次变更分别以 `6733a3f`（移除旧包目录前）和 `9056839`（业务重构前）为基准。若需要撤回某次变更，先停止控制器，从最新 `main` 创建修复分支，核对 PR 的合并提交及第一父提交，再用 `git revert -m 1 <合并提交>` 生成反向提交。离线测试通过后，提交 PR 合回主分支。账号数据、历史任务和机器配置保留在原位置。
