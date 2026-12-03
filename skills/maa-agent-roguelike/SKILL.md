---
name: maa-agent-roguelike
description: 通过 Maa-Agent 托管明日方舟原生通关向肉鸽，跨 Agent 会话查询和停止，保留现有对局并在本局结算后结束。适用于界园长挂与会话交接。
license: AGPL-3.0-only
---

# 托管当前探索

项目位置由同目录 `project.json` 或仓库 `skills/` 确定。先查看现有 `daemon status` 或用户提供的任务号，确认当前控制器归属。

- 跨会话使用 `daemon start FILE --resume`。原终端结束后，Windows Task Scheduler 继续托管项目工作进程；用户保持 Windows 登录。
- 已有直接启动的 MAA 进程先由原会话收尾，随后切入新托管入口。设备锁继续保护当前控制器。
- `daemon status RUN_ID` 核对 PID、创建时间、任务和执行结果，避免仅凭 PID 归属操作。
- 用户要求本局结束即停时，使用 `daemon stop RUN_ID --after-current`；前台任务使用 `roguelike --run-id RUN_ID --stop-after-current`。
- 立即停止控制器使用 `daemon stop RUN_ID`，游戏对局继续保留；撤退和放弃由用户明确决定。

包装面向原生 `mode: 0`。恢复已有探索时使用 `--resume`，省略启动游戏步骤，并由覆盖层拦住放弃路径。原生结算回调决定停机边界；查看 `game_pass` 判断通关结果，执行器结束表示托管任务已结束。

既有任务参数、账号数据和养成计划保留本地。当前模型负责目标、异常与交接，长挂控制由托管进程承担。只有异常证据要求恢复时，才安排进一步游戏输入。

完整命令与条件见项目 `docs/field-workflows.md`。
