# 从找作业到验证通关

让 Agent 阅读 `AGENTS.md`，说明目标关卡、资源预算和练度，然后由它找作业、修改战术并验证结果。正式命令负责执行控制，战术选择仍交给 Agent。

## 找到作业，保留自主调整能力

```powershell
python -m maa_agent copilot search 17-3
python -m maa_agent copilot fetch 91713 --output data/copilots/17-3-original.json
python -m maa_agent copilot lint data/copilots/17-3-original.json
```

搜索先从已安装 MAA 地图资料解析内部关卡 ID，再核对 PRTS 返回的 `stage_name`。
`fetch` 取得完整动作，输出路径已存在时请另选文件名，保留你已有的调整。
作业 ID 只是语法示例；实际选择还需结合作者说明、难度和账号练度。

Agent 可以直接编辑本地 JSON，也可以使用适配命令：

```powershell
python -m maa_agent copilot adapt data/copilots/17-3-original.json --output data/copilots/17-3-adapted.json --replace "克洛丝=能天使" --note "结合技能与射程调整，并以演习验证"
```

`--actions FILE` 用新动作数组调整部署、时序和技能。`--difficulty N` 显式调整作业难度字段。
作者要求默认保留；Agent 已评估替换与练度差异时，可使用 `--relax-requirements`。
适配结果记录改动及原要求，方便下一次分析失败原因。上述干员替换仅展示命令语法，具体战术由当前作业决定。

## 演习三星后再实战

在目标章节地图或关卡准备页运行：

```powershell
python -m maa_agent advance-stage 17-3 data/copilots/17-3-adapted.json
```

流程会核对地图内部 ID、完整关卡编号、可识别的难度、当前理智与消耗；进入演习、核验结算三星，再重新检查关卡与理智并进入实战。
执行参数固定关闭理智药。剧情确认结合明确弹窗与官方勾选图标模板识别；战中 LOG 对话页按已识别的剧情控件或正文推进。
未知状态、执行失败或演习结果待确认时，流程停止并返回具体证据路径。

- 默认逐关判断：消耗为 0 且当前页缺少演习按钮时直接执行；普通关继续演习。
- `--zero-ap`：显式要求零耗关；画面识别出的消耗还须为 0。
- `--no-practice-first`：本次授权包含直接实战、且已有适用演习结果时使用。
- `--difficulty adverse`：明确选择险地；作业难度字段由 Agent 另行核对和调整。
- `--no-formation`：沿用当前编队；默认自动编队使用第 4 编队。
- `--no-skip-story`：由你处理剧情。

关卡导航限当前章节。返回 `game_result: full_clear` 表示结算证据确认通关；执行器结束和战斗通关分别报告。

## 连续推进，复用识别实例

在本地创建关卡清单，例如 `data/plans/main.json`：

```json
[
  {"stage": "17-13", "file": "../copilots/17-13-adapted.json", "zero_ap": false},
  {"stage": "17-14", "file": "../copilots/17-14-adapted.json", "zero_ap": true},
  {"stage": "17-15", "file": "../copilots/17-15-adapted.json", "zero_ap": false}
]
```

```powershell
python -m maa_agent advance-chain data/plans/main.json
```

文件路径相对于清单目录解析。整条链复用同一识别实例与设备锁；某关结果待确认时停在该关，Agent 可修改对应作业，再从剩余清单继续。
每项可独立设置 `zero_ap`、`practice_first`、`difficulty`、`formation`、`skip_story` 和 `timeout`，覆盖整条链的默认值。

## Windows 短生命周期终端

已有入口继续支持后台 `run_id`。宿主会在命令结束时回收进程的环境，请使用同步模式：

```powershell
python -m maa_agent run-copilot data/copilots/17-3-adapted.json --expected-stage 17-3 --sync
```

`advance-stage`、`advance-chain`、`sync-account` 和 `raise-operator` 本身采用同步执行。运行期间保持终端存活。
其他控制器应先结束其当前任务，再由同一套 ADB 接管。设备占用提示会列出命中的 MAA/maa-cli 进程名与 PID。

## 观察与缓存

```powershell
python -m maa_agent observe --full
python -m maa_agent observe --no-save --full
python -m maa_agent gc
python -m maa_agent gc --apply --screenshot-mb 1024 --log-mb 256
```

截图默认独立额度为 1024 MiB（1 GiB），按时间从旧到新清理。临时观察和对应识别 JSON、调试截图、`data/runs/` 中的历史任务图片参与该额度。
任务请求、结果、养成清单、账号数据、作业和模型模板保留原样；历史图片清理后，查询结果的 `screenshot_available` 显示当前可用性。
日志采用独立 256 MiB 额度，覆盖 `.runtime/`、`data/runs/`、项目 `debug/`、账号扫描日志和已配置 MAA 数据目录的 `debug/`。
CLI、worker、Core 输出和回调日志采用最多 8 MiB 分段，任务运行期间每两秒检查总额度，结束后再整理。
正在使用的文件受保护；外部原生当前日志继续采用其自身轮转，历史分段参与总额度。`gc` 报告保留文件及额度剩余情况。
原生 `completion_events` 保存于任务结果中；`events` 表示当前保留的诊断回调，历史日志裁剪时会返回 `events_truncated:true`。
`gc` 默认预览，显式 `--apply` 执行。`--keep N` 可额外手动限制截图数量；默认自动策略以容量为准。

## 旧部署更新

从你的仓库拉取改进分支后，原有根目录启动器、机器配置、账号数据和 `.runtime/tools/` 继续保留。
新入口位于 `scripts/maa-agent.cmd`，已有启动器也可继续调用相同 Python 模块。
新任务写入 `data/runs/`；旧 `.runtime/runs/` 仍支持 `poll`、`cancel` 和 `resume`。
旧 `.runtime/` 中仍含业务脚本和作业时，清理请使用 `gc` 的明确范围。
将正在使用的旧脚本逐项替换为正式命令后，临时缓存才适合在任务全部停止后整体重建。

部署更新采用 GitHub 分支拉取，具体分支以交付链接为准。主分支合并后可继续沿用常规 `git pull`。
