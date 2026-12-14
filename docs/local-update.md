# 更新本地源码和回退代码

先结束当前执行器，再更新正在使用的目录。已有账号、机器配置、虚拟环境、作业和清单继续沿用。

## 从主分支继续开发

日常开发从更新后的 `main` 新建分支。在仓库根目录先用 `git status --short` 核对本地修改，保存好尚未提交的工作。当前分支为 `main` 且工作区干净时，可用 `git pull --ff-only origin main` 更新。若已出现分叉，先对照本地提交，避免覆盖独立改动。

更新包含目录调整时，按 [README](../README.md) 在原虚拟环境重新执行可编辑安装，再运行[离线验证](architecture.md#在-windows-上离线验证)。使用源码包更新时也应检查外部脚本的导入路径。

## 核对旧版临时修改

若本地还保留结算过渡、剧情入口或 MoveCamera 白名单的临时修复，用 `git diff HEAD` 核对修改。旧版的 `maa_agent/workflow.py`、`maa_agent/vision.py`、`maa_agent/copilot.py` 已分别迁入 `maa_agent/battle/workflow.py`、`maa_agent/device/vision.py`、`maa_agent/battle/copilot.py`。正式版本已包含上述修复，其他独立修改请逐项核对后再迁移。

## 使用源码包更新

沿用当前源码包同步方式，更新源码、说明和通用模板，保留 `.venv/`、本地 `config/`、`data/` 与运行目录中的用户内容。
先备份本地源码修改，再完整替换源码包 `maa_agent/`，包含全部子目录，避免只覆盖同名文件而留下已删除的模块。自行编写的 Python 脚本若直接引用旧模块，请按[导入迁移表](architecture.md#python-导入迁移)更新。
本次活动的 `data/copilots/act56side/` 和 `data/plans/act56side-*.json` 继续保留原文件。

## 更新后先检查路径与资源

```powershell
python -m maa_agent doctor --activity act56side
python -m maa_agent observe --full
```

核对实际执行目录、有效资源路径、活动地图与当前画面，再继续活动清单。
仓库回归测试覆盖控制流程和已报告的页面文字样例；真实画面中的模板、放大 OCR 和编队识别以当前设备观察为准。

## 回退代码

本次重构前的基准提交是 `9056839`。若合并后需要撤回整次重构，先停止控制器，从最新 `main` 创建修复分支，核对 PR 的合并提交及第一父提交，再用 `git revert -m 1 <合并提交>` 生成反向提交。离线测试通过后，提交 PR 合回主分支。账号数据、历史任务和机器配置保留在原位置。
