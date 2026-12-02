# macOS 部署（Apple Silicon + MuMu）

使用原生 ARM64 Python 3.11+（推荐 3.12）、maa-cli 0.7.5、MaaFramework 5.14.3，以及 MuMu 中的安卓明日方舟。
系统自带 Python 版本较早时，选择现有的兼容解释器。当前观察器通过 ADB 连接 MuMu。

原项目验证环境为 macOS 26.6 / arm64、Python 3.12.14、maa-cli 0.7.5、MAA Core 6.21.1、MaaFramework 5.14.3。
已验证 ADB、1280×720 截图、中文 OCR、首页识别、原生 MAA 干员与仓库扫描、基建、公招、商店、领奖和芯片代理。
Copilot 自动配队与完整战斗流程的 macOS 实机验证仍待开展；本分支新增工作流目前以离线检查为依据。

## 复用现有工具

先检查现有 `maa`、`adb`、Python 和可选 `uv`。需要补充工具时，按官方 [CLI 安装说明](https://docs.maa.plus/zh-cn/manual/cli/install.html) 选择安装方案：

```bash
brew install MaaAssistantArknights/tap/maa-cli uv
brew install --cask android-platform-tools
```

在 MuMu 中启用 ADB 并启动安卓实例，在源码根目录运行：

```bash
bash scripts/setup_macos.sh
```

脚本创建项目虚拟环境、安装项目依赖，按需安装稳定版 MAA Core 及资源，读取正在运行实例的真实 ADB 端口并创建配置。
已有同名配置保留原样；多实例时明确选择目标地址：

```bash
/Applications/MuMuPlayer.app/Contents/MacOS/mumutool info all
bash scripts/setup_macos.sh 127.0.0.1:PORT
```

`PORT` 使用实例返回的 `adb_port`。已有配置需要换地址时，编辑 `$(maa dir config)/profiles/default.json`。
显式指定地址且同名配置已存在时，命令会提示你选择新 profile 或编辑原配置。
可用 `MAA_AGENT_PROFILE` 指定独立 profile，使用 `MAA_AGENT_CLI` 指定现有 CLI。

## 项目配置与诊断

```bash
.venv/bin/python -m maa_agent doctor
.venv/bin/python -m maa_agent observe --full
```

登录目标账号并停在游戏首页后观察，正常首页返回 `state: home`；登录页可能返回 `unknown`，请结合截图理解状态。
也可运行 `.venv/bin/maa-agent doctor`，或激活环境后省略虚拟环境路径。

配置通过 `maa dir config` 与 `maa dir data` 自动发现，macOS 通常位于 `~/Library/Application Support/com.loong.maa/`。
可用本地 `config/agent.toml` 或 `.env` 固定路径，覆盖关系见 [配置说明](configuration.md)。
连接示例为 [profile.macos.json](../examples/profile.macos.json)，触控模式采用 MaaTouch。

已有 Python 环境也可单独配置连接：

```bash
.venv/bin/python -m maa_agent setup-macos
.venv/bin/python -m maa_agent setup-macos --address 127.0.0.1:PORT
```

MuMu 位于其他目录时传 `--mumutool PATH`。配置命令仅负责连接配置与设备状态读取，游戏登录由你完成。

## 账号同步与工作流

```bash
.venv/bin/python -m maa_agent sync-account --account current
.venv/bin/python -m maa_agent advance-stage 17-3 data/copilots/17-3-adapted.json
```

账号初始化见 [说明](onboarding.md)，作业选择、修改与演习流程见 [工作流](workflows.md)，养成入口见 [计划协议](training.md)。
原有单独扫描与导入入口继续保留：

```bash
mkdir -p debug
maa run "$PWD/tasks/scan-operators.json" --batch -vv --log-file=./debug/operators-new.log
.venv/bin/python scripts/operator_roster.py refresh-catalog
.venv/bin/python scripts/operator_roster.py import-scan debug/operators-new.log
```

任务文件使用绝对路径。直接调用 `maa` 时以 `MAA_CONFIG_DIR` / `MAA_DATA_DIR` 选择目录，Agent 环境覆盖由项目转换为这些原生变量。
切换游戏账号后选择对应账号数据目录；技能、专精和模组保留人工或明确任务结果确认的事实。

## 常见情况

- ADB 离线：核对当前实例端口并授权，再执行 `adb connect 127.0.0.1:PORT` 与 `adb -s 127.0.0.1:PORT get-state`。
- 多条地址指向同一模拟器时，使用 MuMu 实例报告的目标端口。
- Core 或 OCR 模型缺失：修复现有官方 MAA 资源，再核对数据目录；下载和安装按你的环境管理约定执行。
- 截图使用 16:9 横屏并归一化为 1280×720，屏幕坐标以该图像为准。
- 原生库加载失败：核对 `uname -m` 与 Python 架构，保持 ARM64 工具一致。
- CLI 提示 `unknown variant OperProgress`：该提示来自前端任务类型范围；使用本分支的 `raise-operator` Core 后端，实际任务能力由已安装 Core 决定。
- 缓存管理使用 `gc`，关键任务结果保存于 `data/runs/`。旧部署的业务脚本与运行记录在过渡期间继续保留。

## 开发检查

```bash
.venv/bin/python -m unittest discover -s tests -v
```

CI 沿用 macOS 与 Windows 的现有单元检查。模拟器、真实账号和游戏结果在对应设备上另行核对。