# 将正式修复接入本地源码

先结束当前执行器，再更新正在使用的目录。已有账号、机器配置、虚拟环境、作业和清单继续沿用。

## 本地存在临时热修

实战临时热修涉及 `maa_agent/workflow.py`、`maa_agent/vision.py` 及 `maa_agent/copilot.py` 中的 MoveCamera 白名单。
正式版本已覆盖结算过渡、剧情入口和镜头移动兼容；更新前先对照这些文件，确认保留其他独立修改。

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
本次活动的 `data/copilots/act56side/` 和 `data/plans/act56side-*.json` 继续保留原文件。

## 更新后先检查路径与资源

```powershell
python -m maa_agent doctor --activity act56side
python -m maa_agent observe --full
```

核对实际执行目录、有效资源路径、活动地图与当前画面，再继续活动清单。
仓库回归测试覆盖控制流程和已报告的页面文字样例；真实画面中的模板、放大 OCR 和编队识别以当前设备观察为准。
