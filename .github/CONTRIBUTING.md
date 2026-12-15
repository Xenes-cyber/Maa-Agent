# 参与 Maa-Agent 开发

从最新 `main` 建分支，一次 PR 解决一个明确问题。先读 [AGENTS.md](../AGENTS.md) 和[架构说明](../docs/architecture.md)，保留现有目录。命令参数放在 `app`，游戏规则放在 `game`，设备、执行和证据处理放在 `engine`。

## 先在离线环境复现

推荐 Windows x64 和 Python 3.13。下面的命令从仓库根目录执行。安装依赖需要联网，随后可用合成画面与本地样例验证。

```powershell
py -3.13 -m venv .venv
$python = ".venv\Scripts\python.exe"
& $python -m pip install -e ".[mcp]" ruff==0.17.6 pyright==1.1.414 jsonschema==4.26.0
& $python -m unittest discover -s tests -v
& $python -m ruff check .
& $python scripts/check_types.py
& $python scripts/check_sdk.py
& $python -m scripts.check_protocols
```

- 新行为先补一个会失败的用例。测试从真实命令、JSON 输出或设备适配层观察行为，使用临时目录和合成输入。禁止在测试中控制真实模拟器、登录账号或注册真实计划任务。
- 修改 CLI 时核对退出码、`executor` 和游戏结果，确保失败任务仍能成功查询。同步更新[契约](../docs/cli-contract.md)、示例和相应 Skill。
- 涉及打包时，在源码之外验证普通安装与可编辑安装。修改运行库接口时，可运行 `python scripts/check_releases.py`。该命令下载官方 Windows 压缩包，校验 SHA-256 后在临时目录检查，不连接设备。加 `--latest` 可单独试验新版。

## 补充识别规则或模板

1. 说明页面、期望结果和容易混淆的反例。先检查[模板映射](../engine/device/templates.py)和[资源检查](../engine/operations/resources.py)能否复用现有资源。
2. 用归一化 1280×720 的局部区域标出目标。分别验证命中、相似页面、缺字和过渡帧。用合成像素、匿名文字框或有权分发的最小样本，避免提交原始截图和游戏资源包。
3. 在 [tests/device](../tests/device/) 补回归测试。依赖真实图像库的验证放进 [SDK 检查](../scripts/check_sdk.py)。记录仍待实机核对的部分，禁止用单张截图证明整个流程安全。

## 提交问题与 PR

能用任务号复现时，先在本机运行 `maa-agent support-bundle RUN_ID`。解压查看 `doctor.json` 和 `why.json`，确认不含个人信息后自行选择是否附上。提交前检查暂存区，排除账号档案、审批令牌、截图、个人配置、日志和本机路径。

用 [Issue 模板](ISSUE_TEMPLATE.md) 描述普通故障，涉及账号或执行权限的问题请看[安全说明](SECURITY.md)。PR 请按[模板](pull_request_template.md)写明验证范围、行为变化和回退方法。
