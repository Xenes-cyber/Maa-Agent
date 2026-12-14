---
name: maa-agent-battle
description: 为明日方舟选择和自主修改 PRTS 作业，结合账号、地图射程及演习证据完成单关与连推。用于换干员、调整部署位或技能时序、复盘后重试。
license: AGPL-3.0-only
---

# 用演习验证战术

项目位置由同目录 `project.json` 或仓库 `skills/` 所在位置确定。使用项目虚拟环境和 JSON CLI；通用约定见 `maa-agent/SKILL.md`。

1. 观察页面、核对账号；读取账号 roster/depot，保留待核对的练度项。
2. 用 `copilot search "干员或模组关键词 4-3" --account current` 联合检索。重名活动使用 `--activity` 或 `--stage-id`。用 `copilot lint FILE --account KEY` 核对本地作业。查看 `band`、`differences`、`inspection_needed`，未知字段按账号技能补读。
3. `copilot fetch ID` 获得完整动作。按用户目标用 `copilot adapt` 换人、改动作或难度。`--replace '甲=乙:2'` 指定乙的二技能并清理甲的旧要求。只在明确沿用旧设置时加 `--keep-operator-settings`。`--patch-action '2.pre_delay=250'` 改第二步的前置延迟。序号从 1 开始，`lint` 的索引加 1 后再用。需要放宽练度时，`copilot strip FILE --output NEW_FILE` 生成独立副本，再安排演习。
4. 改站位前按需 `intel sync`、`intel stage CODE --stage-id ID`，随后 `copilot lint FILE --intel INTEL_FILE`。确定的地块错误先修正；射程提示结合技能、天赋、敌方路径与演习画面判断。
5. `advance-stage CODE FILE --record-frames 5` 默认先演习三星，再核对理智和关卡进入实战。连推先用 `advance-chain FILE --check-only` 离线核对所有待执行项，遇到 `blocked` 先修正，`needs_confirmation` 需区分同名关卡。旧活动先用 `navigate` 或提供 `--navigation ROUTE`，执行器停止后由导航接手。
6. 演习失败时读取 `why RUN_ID` 与 `review-battle-frames RUN_ID`。先整理画面、动作和时间事实，再选择换人、改部署或调轴。每轮修改都通过演习验证，保持用户已定目标。

用 `runs --kind advance-chain --active` 找到总任务号，再用 `poll RUN_ID` 看 `progress.current` 和 `progress.stages`。复盘使用具体关卡的子任务号。`cancel` 总任务只停止自动操作，接手前确认执行器已停止。

改好作业后，用 `advance-chain FILE --from CODE` 从清单中的唯一目标关开始执行后缀。结果的 `skipped_stages` 标明跳过项，`completed` 表示该后缀完成。纯剧情关默认限时 120 秒，可在对应清单项的 `timeout` 明确调整；战斗入口继续使用原有超时参数。

只有明确授权借用时，给 Copilot 入口加 `--borrow-missing`，复用原生仅缺一名的自动助战。记录代理与信赖刷本选自有干员方案；借用许可和 `--save-auto-deploy` 是分开的目标。保存弹窗默认暂停等待，用户同意覆盖后用 `save-auto-deploy` 处理现有页面；提前指定保存选项可处理本次流程中出现的确认。已有三星结算与待保存状态分别读取，后续步骤依据当前页面决定。

`stage CODE` 限于当前地图。切换活动普通图、EX 图或主线入口时，先观察并复用 `navigate --route` 的核验路线，再开关卡。

帧时间使用执行器墙钟，包含编队和剧情时段；以实际战斗开始证据对齐游戏轴。结算 `full_clear` 才作为三星依据。`poll` 查询返回成功表示查询完成，任务结果从 JSON 字段读取。

详细命令与导航格式见项目 `docs/battle-analysis.md`。

`copilot search` 和 `intel stage` 默认返回摘要。需要完整结果时读取 `file` 指向的本地 JSON 或加 `--full`。同名关卡用 `--activity` 或 `--stage-id` 选择，先用 `doctor --activity ID` 核对资源。更新本地资源可用 `sync-resources --from DIR`，先停止控制器。换人时记录原因和演习证据。

短命令宿主用 `run-copilot --sync`，等任务结束再退出。仅在已经确认关卡时用 `--from-formation`。复用编队时核对四号队伍的选中标签、人数和完整姓名，改名后也需要核实。用 `--skip-story` 处理剧情。纯剧情项设 `type: story`，明确的零理智直入教学关才可同时使用 `zero_ap: true` 和 `formation: false`。结算后等页面确认，再继续。视频资源提示与剧情跳过分开处理，默认暂缓下载，陌生弹窗先查看证据。
