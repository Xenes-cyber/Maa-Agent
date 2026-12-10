---
name: maa-agent-roguelike
description: 通过 Maa-Agent 托管明日方舟原生通关向肉鸽，跨 Agent 会话查询和停止，保留现有对局并在本局结算后结束。适用于界园、黑流长挂与会话交接。
license: AGPL-3.0-only
---

# 托管当前探索

项目位置由同目录 `project.json` 或仓库 `skills/` 确定。先用 `daemon list --active` 找到已有任务号，再用 `daemon status RUN_ID` 确认当前控制器归属。

- 跨会话使用 `daemon start FILE --resume`。原终端结束后，Windows Task Scheduler 继续托管项目工作进程；用户保持 Windows 登录。
- 已有直接启动的 MAA 进程先由原会话收尾，随后切入新托管入口。设备锁继续保护当前控制器。
- `daemon status RUN_ID` 核对 PID、创建时间、任务和执行结果，避免仅凭 PID 归属操作。
- `daemon list` 查看近期托管记录；`--active` 按落盘执行状态筛选，结合独立的 `process_alive` 判断进程。任务结束后保留结果，工作进程自动注销自己的计划任务。
- 用户要求本局结束即停时，使用 `daemon stop RUN_ID --after-current`；前台任务使用 `roguelike --run-id RUN_ID --stop-after-current`。
- 立即停止控制器使用 `daemon stop RUN_ID`，游戏对局继续保留；撤退和放弃由用户明确决定。

包装面向原生 `mode: 0`。恢复已有探索时使用 `--resume`，省略启动游戏步骤，并由覆盖层拦住放弃路径。原生结算回调决定停机边界；查看 `game_pass` 判断通关结果，执行器结束表示托管任务已结束。

`mode` 是原生任务模式；游戏 `difficulty` 按用户配置保留。放弃节点沿用原生识别条件，识别到对应控件后才进入停止路径。跨日恢复也处理已确认的“今日配给”弹窗。续局保留主题原生顺序，黑流先识别楼层再寻路；黑流探索笔记弹窗在原生控制器退出后确认关闭。

既有任务参数、账号数据和养成计划保留本地。当前模型负责目标、异常与交接，长挂控制由托管进程承担。只有异常证据要求恢复时，才安排进一步游戏输入。

完整命令与条件见项目 `docs/field-workflows.md`。

## 按真实推进处理异常

`daemon status` 的 `progress` 与 `process_alive` 分开解读。同目标反复命中且缺少推进时，看门狗停止原生输入并保留探索。黑流 NextLevel 同楼层循环也采用现有看门狗预算，正常领取或换层重建区间。原生 exec_times 跨节点累加，判断连续区间而非全局数值。跨日已识别弹窗可在原生退出后恢复，未知页面先看证据。

Boss 覆盖是默认关闭的单局候选。输入当前探索的精英和所选技能，使用 `boss-override prepare`；明确的单次试验才提供 `--experimental-boss --resume --times 1`。常规守护继续使用官方资源。详见 `docs/long-run-and-ui.md`。

特殊玩法先核对委托所需技能、编队实际技能与希望费用，再交给原生执行器。单局完整五层示例使用 `--timeout 3000`，长挂沿用既有时长配置。实践者资源收益与常规行动分开核对，详细开局和知识树操作见 `docs/long-run-and-ui.md`。
