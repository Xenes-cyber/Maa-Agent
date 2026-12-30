---
name: maa-agent-account
description: 使用 Maa-Agent 同步明日方舟干员与仓库、代理刷材料、执行明确养成计划，并按实机证据补录技能专精模组和核对货币。
license: AGPL-3.0-only
---

# 按账号核对、算料和执行

用同目录 `project.json` 的 `project_root` 和 `python_executable` 定位环境。下文 `maa-agent` 可换成该解释器加 `-m maa_agent`。把 `current` 换成已核对的本地账号名。账号名不能证明当前登录身份。

## 先选操作

| 目标 | 命令 | 如何判断 |
| --- | --- | --- |
| 核对账号 | `verify-uid --account current` | 首页只读核验，只报告脱敏 UID。仅 `matched` 且 `can_write=true` 通过。退出码 `3` 时先核对首页和绑定，`unbound` 需人工核对，勿自动绑定或切号 |
| 同步账号 | `sync-account --account current` | 会翻动设备页面，确认用户要扫描。保留技能、专精和模组的未知值 |
| 补缺项 | `inspect-missing --plan plan.json --dry-run` | 先看 `pending` 和 `deferred`。确认账号和翻页许可后去掉 `--dry-run`，加 `--limit 5` 分批执行。用 `--resume RUN_ID` 继续 |
| 增量检查 | `inspect-missing --scope incremental --dry-run` | 检查新干员、未知项和过期记录。只看缺项用 `--scope all`。未看到的徽章和模组仍是未知 |
| 查练度 | `inspect-operator 巫恋 --account current --full` | 读 `confirmed_facts` 与 `conflicts`。已打开详情时可加 `--from-current`，冲突先人工看图 |
| 刷材料 | `fight PR-D-1 --times 4` | 看 `progress.completed_times`、`drops` 和 `goal_status`。次数或任一掉落目标达成即停，药与石均为零 |
| 已录代理的活动关 | `fight DS-8 --times 1 --from-current-stage` | 核实准备页关卡和代理状态，结算复核掉落归属 |
| 收日常 | `daily --skip-infrast --dry-run` | 先看实际启用的公招与采购。确认无需额外授权后移除 `--dry-run`。回首页失败先看 `completed_taskchains`，避免重复领取 |

终端有时间限制时用 `fight PR-D-1 --times 4 --background`，收到 `queued` 后记下 `run_id`，用 `poll RUN_ID --wait 30` 看进度，停止用 `cancel RUN_ID`。

## 先离线算，再按需执行

`plan.json` 可以是一个对象或数组。示例包含仅用于预算的模组目标。

```json
{"operator":"巫恋","level":60,"native":{"elite":2,"skill_level":7,"skill_mastery":[0,3,0]},"modules":{"HEX-X":3}}
```

```powershell
maa-agent plan-training plan.json --account current
```

看 `crafts`、`shortages`、`experience` 和 `lmd`。`unresolved` 表示仍缺证据，`precision_limited` 表示只能估算范围。缺公开游戏表先用 `intel sync`。先扣库存再拆配方，预算不更新档案。

执行前确认用户同意具体目标与消耗，删除顶层 `modules`。需要屏幕操作时，按当前画面编写 `steps`。以下仅示范结构，所有区域和操作点必须重新观测并替换，禁止直接运行。

```json
{
  "operator":"巫恋",
  "steps":[{
    "kind":"module","module":"HEX-X","target":2,
    "before":[{"text":"HEX-X","roi":[100,100,120,40]}],
    "action":{"type":"Click","rect":[300,200,40,40]},
    "selected":[{"text":"HEX-X","roi":[100,100,120,40]},{"text":"2","roi":[300,200,40,40]}],
    "confirm":{"type":"Click","rect":[800,600,100,50]},
    "after":[{"text":"2","roi":[300,200,40,40]}]
  }]
}
```

## 有消耗的操作先预览

只运行符合当前目标的一行。

```powershell
maa-agent raise-operator verified.json --account current --dry-run
maa-agent level-operator 巫恋 --to 60 --account current --dry-run
maa-agent daily --dry-run
```

1. 把本地账号、整批 `changes`、`estimate` 中的预计消耗和未知项、`risks` 中的公招风险告诉用户。当前等级或库存未知时不能报成零消耗。`daily` 预览能看配置规则，无法预测现场词条。
2. `confirmation_required=true` 时停下等用户对本次清单明确答复。不要展示令牌，也不要把之前的任务目标当作对这份预览的同意。收到同意后，保留原参数，把 `--dry-run` 换成 `--confirm TOKEN`，`TOKEN` 取本次 `confirmation_token`。严禁自动提交、通过原始点击绕过或在计划变化后沿用旧授权。
3. 令牌有效期五分钟，仅一次。过期、计划或账号变化、执行失败后需要重试时，先看现场和现有结果，再重新预览并询问。`confirmation_required=false` 的普通日常按用户已授权的范围执行。

逐人检查 `training_status`、`verified` 和 `pending`。`waiting_for_training` 表示刚开始训练，不能把目标写成已完成。补录使用 `record-operator 巫恋 --facts facts.json --evidence shot.png`，UTF-8 文件可避免 PowerShell 管道乱码。仅记录截图能证明的事实。

## 货币异常就停

未指定 UID 区域时，工具会根据首页 ID 标签判断是否读取博士名下方。配置的区域优先。遇到 `occluded` 先核对遮挡和区域，禁止降低置信度或跳过双帧核验。顶栏合成玉读数冲突时查看 `excluded_readings`，不得把未知值当作零。 自动定位支持分框 ID。两帧或同步前后的区域冲突均会阻止写入。核对取整库存时，只有同一区间内的旧首页读数可用来补充精度。

新鲜且完整的库存扫描后，首次用 `guard record --account current` 建基线。后续完整同步会复核。`guard status` 报 `stopped` 时，核对顶栏精确数字与库存取整差异，报告证据。只有用户确认原因后才可 `guard acknowledge --reason "已确认原因"`，禁止自行增加额度或解除熔断。

已配置 `control_scope = "verified"` 时，从首页开始，把 `current` 换成绑定的账号名。隔离熔断只接受原绑定和显式 `--account`，身份不清先停下。
