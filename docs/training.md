# 养成目标交给 Agent，执行交给明确计划

晋升、技能升级和专精优先采用已安装 MaaCore 的 `OperProgress`，绕开 maa-cli 对任务类型的覆盖差异。
等级和模组使用当前画面生成的操作步骤，精确核对身份、选择值和执行结果。

## 晋升与技能

先根据库存和目标准备本地计划。例如希望芬达到精一、技能 7：

```json
{
  "operator": "芬",
  "native": {"elite": 1, "skill_level": 7}
}
```

保存为 `data/plans/fang.json`，然后运行：

```powershell
python -m maa_agent raise-operator data/plans/fang.json --account current
```

运行会消耗达成计划所需的游戏材料。执行前由 Agent 核对库存、前置等级及本次授权。
批量养成可将多个计划对象放入同一 JSON 数组，仍使用相同命令；执行持有同一设备锁，遇到具体失败时停在对应干员。
可用原生字段为 `elite`（1–2）、`skill_level`（2–7）、`skill_mastery`（三个 0–3 的专精目标）和可选 `role`。
具体支持情况由已安装 Core 的任务参数接口决定，拒绝参数时会提供本地事件路径，原有流程保持可用。
原生接口并未提供等级和模组字段，这两类操作使用下方步骤计划。

## 精确等级和模组

Agent 先用 `observe --full` 或 `ui shot` 查看当前干员详情和操作面板，再编写 `steps` 数组。
每个步骤包含：

- `kind`：`level`、`skill` 或 `module`。
- `target`：明确目标值，例如等级 60 或模组等级 3。
- `module`：模组步骤指定具体代号，例如 `X`、`Y` 或画面上的完整代码。
- `before`：操作前应出现的精确文字和区域。
- `action`：一次 `Click` 或 `Swipe`，坐标格式沿用 [作业动作协议](copilot-actions.md)。
- `selected`：确认消耗前应出现的文字和区域，必须含精确目标数值；模组步骤还须包含模组代号。
- `confirm`：页面核对通过后执行的确认动作。
- `after`：执行后的精确目标文字和区域。

每个文字条件格式为 `{"text": "60", "roi": [x, y, width, height]}`。区域和动作坐标由当前 1280×720 游戏截图确定。
顶层 `identity_roi` 可指定详情页干员名区域，默认 `[0, 380, 550, 300]`；每一步开始前都精确核对 `operator`。
全屏识别含 L2D 噪点时，会在该区域重新截图识别，并补充高对比识别；完整姓名始终作为身份依据。
列表选卡、进入详情、选择具体模组可由 Agent 先通过共享设备锁的 `ui clickword` / `ui click` / `ui swipe` 完成。

选择值超过目标时会停在确认之前。例如目标 60，画面选到 61，条件检查即报告差异，由 Agent 调整选择。
页面未知或出现意外跳转时，检查具体失败条件和截图，再更新步骤。
使用当前画面生成计划，代替跨账号、跨布局复用历史固定坐标。

## 结果与账号事实

用户维护的 `raising-plan.md` 及既有规划文件保持原内容。实际执行计划写入任务目录的 `plan.json`，账号目录仅更新 `last-training-plan.json`。
执行结果和关键完成回调保存在 `data/runs/`；图片与诊断日志分别按独立容量额度保留。
原生回调明确确认的值、步骤前后核对通过的值才更新账号档案。执行中途失败时，已确认部分与剩余目标分别保留。
专精回调为 `PrerequisiteTraining` 时表示训练已启动，返回 `pending` 与 `waiting_for_training`；训练结束后再核对目标，账号专精事实保持原有值。
`sync-account` 更新拥有、精英阶段、等级与库存，保留已有人工确认的技能、专精和模组字段。

本地 JSON 读取统一接受 UTF-8 BOM，写入统一使用纯 UTF-8。游戏执行终态先写入 `result.json`，账号刷新单独返回 `account_update`。
账号刷新失败时保留 `executor`、`verified`、`confirmed_facts` 与步骤证据；修复账号文件后按已确认事实补录，已完成的游戏操作继续视为完成。
`verified` 表示目标已满足；`AlreadySatisfied` 仅确认目标达标，原有精确练度继续保留。`Completed` 对应本次明确完成的值才进入 `confirmed_facts`。
原生专精计划中的 `0` 表示该技能维持现状；回写时保留该位置原有值。实际巡检确认专精为零时，可通过补录入口记录精确的零。

巡检补录使用 `record-operator NAME --facts FILE --evidence PATH --account current`。事实文件可含 `skill_level`、三项 `masteries` 和模组代号映射 `modules`；专精数组中的 `null` 保留对应旧值。
具体命令、批量截图和部分字段合并示例见 [刷材料与批量巡检](farming-and-inspection.md)。

接口依据：官方 [OperProgressTask](https://github.com/MaaAssistantArknights/MaaAssistantArknights/blob/dev-v2/src/MaaCore/Task/Interface/OperProgressTask.cpp) 和 [Python C API 绑定](https://github.com/MaaAssistantArknights/MaaAssistantArknights/blob/dev-v2/src/Python/asst/asst.py)。
本分支的离线检查覆盖参数与控制流程；真实游戏中的任务支持范围以所用 Core、资源和页面识别结果为准。
