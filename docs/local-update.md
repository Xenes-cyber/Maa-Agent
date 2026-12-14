# 将正式修复接入本地源码

先结束当前执行器，再更新正在使用的目录。已有账号、机器配置、虚拟环境、作业和清单继续沿用。

## 本地存在临时热修

实战临时热修涉及 `maa_agent/workflow.py`、`maa_agent/vision.py` 及 `maa_agent/copilot.py` 中的 MoveCamera 白名单。
正式版本已覆盖结算过渡、剧情入口和镜头移动兼容；更新前先对照这些文件，确认保留其他独立修改。

以上路径对应旧版源码。目录重构后，相关实现分别位于 `maa_agent/battle/workflow.py`、`maa_agent/device/vision.py` 和 `maa_agent/battle/copilot.py`。从新版继续更新时，请按[维护指南](architecture.md)核对实际修改的文件。

已有 Git 可用时，在实际源码目录查看修改：

```powershell
git diff -- maa_agent/workflow.py maa_agent/vision.py maa_agent/copilot.py
```

确认内容仅为上述临时修复后，可将对应文件交回当前已提交版本，再拉取正式修复：

```powershell
git restore --source=HEAD -- maa_agent/workflow.py maa_agent/vision.py maa_agent/copilot.py
git pull --ff-only
```

Git 远端需指向自己的 `Xenes-cyber/Maa-Agent` 仓库。其他本地源码修改先独立对照处理。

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
