# 变更记录

## 主分支 · 尚未发布

本轮从 [`v0.1.0-alpha.1`](https://github.com/Xenes-cyber/Maa-Agent/tree/v0.1.0-alpha.1) 继续开发。保留原目录和已有本地档案，前台与后台的默认选择保持不变。

### 本次更新

- **需要迁移**。养成、单独升级和高风险自定义公招先 [`--dry-run` 预览](./cli-contract.md#消耗预览与旧脚本迁移)，用户同意后用五分钟内有效的单次令牌提交。普通日常继续使用原命令。已安装的 Skill 请加 `--update` 刷新。
- [只读 MCP](./agent-integration.md#只看关心的区域) 支持裁剪、等比缩小和相同图片去重。`doctor --observe` 会复查近黑画面。详见[兼容性矩阵](./compatibility.md)。
- CI 扩展 Pyright 到全部游戏与执行模块。常规检查保留固定版本，维护者可手动检查上游稳定版。新增[贡献指南](../.github/CONTRIBUTING.md)和[安全说明](../.github/SECURITY.md)。

### 初次使用与更新

- [安装与重配](./configuration.md#first-run)支持校验官方 maa-cli 0.7.8 压缩包、选择全部已有区服、备份并修改本地配置。新增雷电和蓝叠路径及端口线索，均仅由离线样例验证。`doctor` 提前提示横屏比例问题。
- Wheel 随附五份 Skill 和任务模板。用 [`install-skills`](./agent-integration.md) 安装或更新，定位文件记录实际解释器。
- `intel sync` 和干员目录下载支持 gzip、临时失败重试和可选 HTTPS 镜像。表文件按来源和摘要验证缓存，`intel sync --resume` 可重用完整表。

### 长任务与接入

- [后台任务](./workflows.md#短命令终端中的长任务)支持 `fight`、`farm`、`advance-stage`、`advance-chain`。`poll` 和 `daemon status` 支持 `--wait`。
- [只读 MCP](./agent-integration.md#可选的只读-mcp) 可选安装。新增 [`schema`](./cli-contract.md#机器可读契约) 和协议检查。
- 更新审批模板时重新导出并审阅。`cancel`、`daemon stop` 和本地 `support-bundle` 进入允许列表，启动刷本、翻动设备和写入货币基线需要确认。内部进程不再出现在模板里。

### 保护与可靠性

- 修复 Windows 首字节加锁顺序。默认全局互斥，可显式配置[设备与账号双重核验](./configuration.md#verified-parallel-control)。身份不明、未知外部控制器或全局熔断继续阻止输入。
- 业务错误携带明确类别，兼容旧记录。文件名和 OCR 文本不再因包含错误关键词而改变退出码。
- [执行后端评估](./architecture.md#执行后端迁移评估)列出仍依赖 maa-cli 的工作流。暂未迁移执行器，未进行实机操作或录制。

## 首个版本锚点

`v0.1.0-alpha.1` 对应 [`1de286c`](https://github.com/Xenes-cyber/Maa-Agent/commit/1de286c145a97e0ffa8d310c66faf1ce1f908182)。需要和首轮试用环境对齐时使用该标签。更新前先看[数据保留与回退](./local-update.md#回退代码)。
