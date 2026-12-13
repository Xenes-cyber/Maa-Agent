# 退出当前战斗

`cancel` 请求停止执行器，游戏对局可能继续。需要放弃当前对局并准备重开时使用：

```powershell
python -m maa_agent exit-battle --run-id RUN_ID --expected-stage H8-4
```

命令等待指定执行器停止，取得设备独占锁，逐屏识别退出菜单、放弃确认、失败提示和结算，再返回并核对指定关卡准备页。
退出后停留在核对完成的页面；下一场战斗由后续明确命令启动。放弃对局可能消耗正常理智，返还情况以游戏规则为准。

- 当前属于独立手动对局时可省略 `--run-id`；仍有执行器占用设备时先处理设备占用。
- 省略 `--expected-stage` 时停在已核对的战斗外页面。关卡导航限当前章节。
- 退出码 `0` 表示 `exit_verified:true`；指定关卡时还需 `stage.stage_verified:true`。`executor` 保留原任务的终态，例如主动停止后常见的 `cancelled`。
- 退出码 `3` 提示查看现场。`exit_not_verified` 表示仍需确认是否已退出；`exit_succeeded_but_stage_not_verified` 表示已退出，下一步只需核对目标关卡。
- 悖论模拟的 `paradox_ready` 页面也作为已退出页面识别。

执行器停止等待最多 30 秒，退出观察循环最多 90 秒，单次底层识别可能额外耗时。
放弃确认只点击一次；结算动画可能吞掉点击，重新观察后最多尝试三次，间隔至少三秒。
未知页面保留观察结果，返回 `exit_verified:false`。

观察截图位于 `.runtime/observations/`，退出步骤保存在 `data/runs/navigation/<id>/exit.json`。
当前覆盖国服普通战斗、暂停、放弃确认、失败提示与普通结算；已验证范围来自原项目 MuMu 调试。
代理解锁、保存阵容和特殊活动弹窗留待对应识别处理。新增悖论页识别已有离线检查，实机情况需结合当前页面核对。
