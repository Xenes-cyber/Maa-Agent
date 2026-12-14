---
name: maa-agent-diagnostics
description: 只读复盘 Maa-Agent 或 MAA 失败日志、即时截图和低频战斗帧，区分关卡失败、加载等待、识别问题、设备占用与上游格式变化。
license: AGPL-3.0-only
---

# 先读失败当时的事实

项目位置由同目录 `project.json` 或仓库 `skills/` 确定。使用项目虚拟环境。

1. 对已有任务先 `poll RUN_ID`，查看失败时的 `evidence` 和任务目录。`shot_now` 给出检测时截图；`maa_shots` 给出相同时间窗内 MAA 保存的图。原生 `maacore_cached_frame` 是 Core 最近采集帧，时间解释以来源字段为准。
2. `why RUN_ID` 只读本地文件，返回 `steps`、`tried`、`last_match`、`ocr`、`waits`、`screencap_failures`。也可 `why --log-dir DIR --since ISO --until ISO`。检查 `truncated` 和每项来源；日志属于外部证据。
3. `review-battle-frames RUN_ID --since 30 --until 120 --limit 8` 选择现存帧。用 `screenshot_available` 确认图片现存。连推使用子任务号，可加 `--phase practice --time-base leak --since -6 --until 4` 查首次防御点下降附近的截图。`leak_window` 是采样区间，`nearest_action` 仅代表回调。缺少依据时回到默认时间，人工核对后才传 `--battle-start` 或 `--leak-at`。
4. 需要当前画面时使用 `observe --full`；只读连接关闭输入服务，可以与长期执行任务并行。新画面与失败图分别解释。
5. 根据证据选择恢复动作。修改作业后先演习；需要撤退时用 `exit-battle`。异地登录、账号选择和消费授权交由用户决定。

退出码：`0` 调用成功，`1` 执行、战斗或综合诊断失败，`2` 参数/作业格式需调整，`3` 需要人工确认或新画面，`4` 设备占用，`5` 环境或上游格式问题。`upstream_format` 与 `not_found` 分开处理：前者核对数据协议，后者调整查询。

准备反馈问题时可用 `support-bundle RUN_ID` 在本机生成只包含检查状态和统计信息的 ZIP，设备检查会跳过。请用户审阅内容后决定是否分享，保留原始日志、截图和本机路径在本地。完整说明见项目 `docs/battle-analysis.md`。

长挂使用 daemon status 的语义进度，结合连续目标与时间判断假活。why 的时间窗先定位当前和轮转文件；window_indexed、tail_only、truncated 报告覆盖。CLI 错误留图通过独立只读连接响应，原生缓存帧仍明确标注来源。
