---
name: maa-agent-roguelike
description: 通过 Maa-Agent 托管明日方舟原生常规、月度小队和深入调查肉鸽，跨 Agent 会话查询和停止，保留现有对局并在本局结算后结束。适用于集成战略长挂、特殊玩法与会话交接。
license: AGPL-3.0-only
---

# 托管当前探索

项目位置由同目录 `project.json` 或仓库 `skills/` 确定。先用 `daemon list --active` 找到已有任务号，再用 `daemon status RUN_ID` 确认当前控制器归属。

- 跨会话使用 `daemon start FILE --resume`。原终端结束后，Windows Task Scheduler 继续托管项目工作进程；用户保持 Windows 登录。
- 已有直接启动的 MAA 进程先由原会话收尾，随后切入新托管入口。设备锁继续保护当前控制器。
- `daemon status RUN_ID` 核对 PID、创建时间、任务和执行结果，避免仅凭 PID 归属操作。
- `daemon list` 查看近期托管记录；`--active` 按落盘执行状态筛选，结合独立的 `process_alive` 判断进程。任务结束后保留结果，工作进程自动注销自己的计划任务。
- 用户要求本局结束即停时，使用 `daemon stop RUN_ID --after-current`；前台任务使用 `roguelike --run-id RUN_ID --stop-after-current`。
- 临时换班或切换任务时，使用 `daemon stop RUN_ID --after-battle`；等待控制器退出及 `battle_pause.verified:true` 后再接管。新登记的边界替换尚未触发的旧请求。
- 立即停止控制器使用 `daemon stop RUN_ID`，游戏对局继续保留；撤退和放弃由用户明确决定。
- 战后只读验图预算为 60 秒。`stopped_after_battle:true` 仅表示 Core 已在战后停止；若 `battle_pause.verified:false`，先查看失败原因和当前画面。
- 跨日回首页可用 `recover --goal home --timeout 90`，依次处理已识别的同步、今日配给、已签到月卡页和公告。三个恢复目标默认均为 40 秒。

模式 0/6/7 统一通过 `roguelike` / `daemon` 启动，复用启动检查与边界暂停。包装支持原生 `mode: 0 / 6 / 7`，沿用任务文件的模式、迭代条件和难度；`--mode` 可显式覆盖模式。恢复已有探索时使用 `--resume`，省略启动游戏步骤，并由覆盖层拦住放弃路径。模式 0 以原生结算回调为边界；模式 6/7 以原生终局页识别为探索边界，并单独保留全部条目完成回调。探索胜负、委托领奖与访谈收录分别核对。

`mode` 是原生任务模式；游戏 `difficulty` 按用户配置保留。放弃节点沿用原生识别条件，识别到对应控件后才进入停止路径。跨日恢复也处理已确认的“今日配给”弹窗。续局保留主题原生顺序，黑流先识别楼层再寻路；黑流探索笔记弹窗在原生控制器退出后确认关闭。

既有任务参数、账号数据和养成计划保留本地。当前模型负责目标、异常与交接，长挂控制由托管进程承担。只有异常证据要求恢复时，才安排进一步游戏输入。

完整命令与条件见项目 `docs/field-workflows.md`。

## 按真实推进处理异常

`daemon status` 的 `progress` 与 `process_alive` 分开解读。同目标反复命中且缺少推进时，看门狗停止原生输入并保留探索。黑流 NextLevel 同楼层循环也采用现有看门狗预算，正常领取或换层重建区间。原生 exec_times 跨节点累加，判断连续区间而非全局数值。跨日已识别弹窗可在原生退出后恢复，萨米/萨卡兹教学与访谈更新也使用已核对的关闭控件。已识别访谈子页可逐级返回；未知页面先看证据。

Boss 覆盖是默认关闭的单局候选。输入当前探索的精英和所选技能，使用 `boss-override prepare`；明确的单次试验才提供 `--experimental-boss --resume --times 1`。常规守护继续使用官方资源。详见 `docs/long-run-and-ui.md`。

特殊玩法先核对委托所需技能、编队实际技能与希望费用，再交给原生执行器。单局完整五层示例使用 `--timeout 3000`，长挂沿用既有时长配置。实践者资源收益与常规行动分开核对，详细开局和知识树操作见 `docs/long-run-and-ui.md`。

领奖目标优先将 `monthly_squad_check_comms` 设为 `false`；明确补访谈时再选择 `true`。续局保留当前游戏条目，原生开局优化在新局初始化；接管时先核对该条目的角色与技能。具体模式参数和结果字段见 `docs/long-run-and-ui.md`。

新开局先确认大厅，已有探索返回 `resume_required` 时沿用原模式加 `--resume`。战中接管先等待战后交接。已结束探索用 `recover --goal settlement` 完成最终收录对勾；跨日可用 `--from-run RUN_ID` 绑定已保存的终局上下文。`settlement_committed:true` 表示已回到新开局大厅或首页，收录数量以 `collection_observation` 为准。

新登录才用 `--startup`。可在配置写 `client_type = "Bilibili"`，或为本次启动传 `--client-type Bilibili`。已有探索用 `--resume`。跨会话用 `daemon list --active` 查任务，结算交接用 `daemon stop RUN_ID --after-current`，战后交接用 `--after-battle` 并核对 `battle_pause.verified`。接管前确认原生控制器已退出，`game_pass` 和控制器完成状态分别报告。
