# UID 仅保存哈希与脱敏展示，全链路不落盘明文

账号档案、CLI 输出、任务日志和诊断摘要经常被复制进对话或工单，直接保存或回显完整游戏 UID 容易造成账号标识泄露。只读 UID 核验与本地账号绑定统一采用 `uid_sha256`（SHA-256 十六进制摘要）进行精确比对，面向人眼与接口展示统一使用固定格式的 `uid_masked`（保留前 2 位与后 2 位，中间固定 `****`），严禁在 `roster.json`、CLI 返回值、错误信息、任务 `result.json` 及 `support-bundle` 中落盘或输出明文完整 UID。

## Considered Options

- 在 `roster.json` 与 CLI 返回中直接保存明文 UID：排查冲突更直观，但日志、JSON 输出和报错文本一旦被 AI 助手或工单引用就会暴露完整 UID。
- 仅保存 `uid_sha256`、不提供脱敏展示：隐私最强，但多账号冲突时用户无法直观辨认屏幕与档案分别对应哪个账号。

## Consequences

- 保留显式并行隔离模式（`engine/execution/isolation.py`）对本地 `config/agent.toml` 中既有 `verified_uid` 配置项的读取兼容，但不向任何输出或报错回显该明文值。
- 后续扩展绑定与多账号切换功能时，也必须继续沿用摘要比对与脱敏展示边界。
