---
name: maa-agent-account
description: 使用 Maa-Agent 同步明日方舟干员与仓库、代理刷材料、执行明确养成计划，并按实机证据补录技能专精模组和核对货币。
license: AGPL-3.0-only
---

# 让账号事实跟上实机

先通过同目录 `project.json` 定位项目，或从仓库 `skills/` 定位根目录。使用项目虚拟环境；通用执行约定见 `maa-agent/SKILL.md`。

- `sync-account --account KEY` 同步干员和仓库。完整扫描按已有干员 ID 核对覆盖，保留既有已确认技能、专精和模组；已拥有而练度待核对的条目继续计为持有。
- `copilot lint FILE --account KEY` 只读本地档案。按 `account.inspection_needed` 选择要补查的干员，核对游戏账号后用 `inspect-operator NAME --account KEY`。已在详情页可加 `--from-current`，只在需要查看其他可见模组卡片时加 `--full`。检查 `confirmed_facts` 和 `conflicts`，再重新核对作业。详情检查不包含养成或切换装备。
- 日常收菜用 `daily [FILE]`：公招、基建、信用商店和奖励共用一个设备锁，保存首页前后摘要。默认优先读取 `config/tasks/daily-no-fight.json`，也可传入具体原生任务配置；信用作战与训练室由其他入口管理。首页归位失败时先看 `completed_taskchains` 与 `native_result_file`，再选择后续步骤。
- 代理刷本使用 `fight STAGE --times N`。读取 `progress.completed_times` 与 `goal_status`；多掉落目标按原生 Core 任一目标达成即停。药物与源石参数均为零。
- 活动关先打开已录代理的目标准备页，再用 `fight CODE --from-current-stage`；保留显示代号与掉落归属核对，连战交给原生处理。
- 先用 `plan-training PLAN --account KEY` 离线抵扣成品和材料，核对 `shortages`、`experience`、`lmd` 和 `crafts`。有 `unresolved` 时只按已知部分解释，`precision_limited` 提醒补查当前经验或货币。补充数据用 `intel sync` 或从指定目录导入，详见 `docs/training.md`。
- 离线算模组可用顶层 `"modules": {"UMD-X": 3}`，按干员选用完整代号。未解锁时推算出的零级只供算料，不补写档案。执行计划删除该字段，按现场编写模组 `steps`。
- `raise-operator PLAN --account KEY` 执行明确目标。屏幕计划的目标数值与模组代号必须使用精确标签条件。原生 `Completed` 或 `PrerequisiteTraining` 可能表示专精训练刚开始；以详细回调和实际训练结束证据确认等级。批次中的每位结果分别保留。
- 精确升级使用 `level-operator NAME --to max|N`，或在养成计划顶层提供 `level`。原生晋升链自行完成当前阶段升满；特勤角色按 `special_training` 提醒核对专属页面。
- 批量巡检用 `ui batch --compact` 复用一次初始化。先核对干员列表排序、职业栏和浮层，再选择卡片。`record-operator` 仅回写当前截图确认的技能、专精和模组。
- 同页坐标组可显式选 `ui batch --fast-clicks`，提供组前断言和所需组后断言；跨页和弹窗选择使用逐步路径。补录可用 `--facts-json`，PowerShell 用 `--facts-json -` 接收标准输入。
- 模组等级与实际装备分别核对；解锁后按本次目标检查 `ORIG` 与目标模块的上场状态。
- 芯片需求按合成关系计算：四个双芯片需要八个对应芯片组及四个芯片助剂。库存与实机晋升条件共同决定材料计划。

## 启用货币对账

完成一次新鲜账号扫描后，`guard record --account KEY` 记录当前源石和合成玉。后续完整 `sync-account` 会自动核对；也可对更新后的 Depot 文件运行 `guard check`。

出现超出明确额度的减少时，后续设备输入停止。先核对实机顶栏和读数精度，再向用户呈现事实；取得认可后使用 `guard acknowledge --reason ...`。批准的花费可在手动 `guard check` 中提供一次性额度。货币缺项或观察时间相同会要求补充证据。

对账发生在完整库存观察边界。连续任务期间仍由原生零药零石参数约束消耗；需要逐段核对时，把账号扫描安排在段间。

主页精确货币与库存取整值分开保留。对账读取 `currency_observations`，精度较低的扫描报告 `precision_limited` 并保留此前精确记录；更晚的精确主页读数用于确认细微变化。

合成玉采用排除加号和日期的数字区域。历史对账记录若含旧误读，先核对新实机证据，按现有 `guard check` 与用户认可后的 `guard acknowledge` 流程处理。

动态清红点可用 `ui session` 复用同一连接，先按文字确定页面，再在页签/按钮 ROI 内识别颜色目标。像素请求省去 OCR，状态保持 unknown；涉及姓名、等级和消耗时采用完整文字证据。通过 JSONL 返回结果自行分支，结束时 close 或结束标准输入。

## 核对养成和日常任务

先抵扣成品库存，剩余需求再按配方逐级拆解，详见 `docs/lessons.md`。晋升后等级从 1 开始。专精 `AlreadySatisfied` 可以确认等级，刚进入训练的目标保留待确认。记录时保留证据路径和完整干员名，归档失败时用确认过的事实补录，避免重复执行养成。手写 `raising-plan.md` 与 `last-training-plan.json`、任务 `plan.json` 分开维护。

`daily --skip-infrast` 保留基建排班。自定义轮班用 `--infrast-file FILE --plan-index N`，序号从 0 开始，保留原文件和设施顺序。用 `runs --active` 找回同步和养成任务号，取消后确认原生任务退出。
