# Windows 兼容性与画面排查

先看设备能否连接，再看画面能否识别。`setup --detect` 找到候选地址后，仍要核实具体实例与账号。只有明确授权后才能执行会翻页、消耗资源或开战的命令。

## 模拟器和区服

| 组合 | 已验证的范围 | 使用前核对 |
| --- | --- | --- |
| Windows + MuMu 12 + 国服 | 项目历史有实机记录。本次变更只用离线样例回归 | 用 `setup --detect` 确认实例的 ADB 和地址，多开时明确选择 |
| Windows + 雷电 9 | 离线样例验证目录、ADB 和实例配置探测 | 确认 ADB 已启用，实际端口与输出一致。未验证截图和输入 |
| Windows + BlueStacks | 离线样例验证 HD-Adb 与实例端口线索 | 核实实例名和当前端口。未验证截图和输入 |
| B 服及其他客户端 | `setup --client-type` 接受 `Official`、`Bilibili`、`YoStarEN`、`YoStarJP`、`YoStarKR`、`txwy` | 能写入区服参数不代表当地语言的文字识别与导航已验证 |

## 连接正常，画面不对

1. 运行 `maa-agent doctor`。`resolution` 读取 Android 的 `wm size`，优先使用 Override。系统可能报告旋转前的自然尺寸。MuMu 的 720×1280 和 1280×720 均通过比例预检。`aspect_16_9` 表示长短边比例，`landscape_16_9` 保留报告方向。比例不匹配或尺寸未知时给出警告。
2. 获得查看屏幕的许可后，运行 `maa-agent doctor --observe`。它使用只读连接，可能在本机保存截图。取得有效的 1280×720 归一化截图后，`resolution.detail.source` 为 `capture`，原始尺寸保留在 `detail.reported`。比例不符时先切到横屏 16∶9，再检查实际宽高。
3. 查看 `checks` 里名称为 `capture_quality` 的项。正常画面只采一帧。若所有通道的最大值不超过 8，约 0.4 秒后重新观察。读 `detail.peak_values` 和 `detail.frames` 可区分加载过渡和持续近黑。

| 结果 | 如何处理 |
| --- | --- |
| `passed` | 画面有可见内容。还要核对 `observation.detail.state`，`unknown` 时不要盲点 |
| `warning` | 第二帧已恢复。确认画面稳定再继续 |
| `failed` | 两帧都近黑。先恢复最小化的窗口，检查模拟器是否正常渲染，离开过场后重试。持续失败时导出脱敏诊断摘要 |
| 缺少 `capture_quality` | 先看配置、ADB、资源和 `observation` 的报错。可能尚未成功取帧 |

高 DPI、窗口缩放、最小化和不同渲染模式均未做本轮实机验证。工具判断的是实际采集的画面，不能单凭近黑帧断定原因。不要将 Windows 桌面坐标直接用于游戏画面。

## 运行库检查

| 运行库 | 固定基线 | 本轮单独验证过的稳定版 | 无设备检查能证明什么 |
| --- | --- | --- | --- |
| [MaaFramework](https://pypi.org/project/maafw/) | 5.14.3 | 6.0.0 | 合成帧、模板、战斗界面样例和近黑画面判断 |
| [MaaCore](https://github.com/MaaAssistantArknights/MaaAssistantArknights/releases) | 6.23.3 | 6.23.5 | DLL 与资源可加载，代表性任务参数可提交给解析器 |
| [maa-cli](https://github.com/MaaAssistantArknights/maa-cli/releases) | 0.7.8 | 0.7.9 | 版本、资源发现和任务文件离线解析 |

界园月度小队的旧版翻页区域已按[上游修复 #19567](https://github.com/MaaAssistantArknights/MaaAssistantArknights/pull/19567)兼容。核验过的 6.23.5 资源自带修复，使用原生参数。只有奖励任务与 6.23.3 已知定义相同时，才为本次运行加载局部覆盖。

这些检查不连接游戏，不证明实机识别率、触控位置或关卡胜率。常规 CI 使用固定版本。维护者可在 GitHub Actions 的 [Upstream compatibility](../.github/workflows/upstream.yml) 中选择 **Run workflow**，按当时的稳定版单独复查。工作流只在临时环境安装依赖，不会更新项目版本或用户环境。

相关说明包括[安装与连接](configuration.md)、[维护者离线验证](architecture.md#在-windows-上离线验证)和[诊断摘要](battle-analysis.md#导出可分享的诊断摘要)。
