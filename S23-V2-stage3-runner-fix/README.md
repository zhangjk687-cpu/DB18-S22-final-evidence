# 正式入口

唯一正式入口为 `S23-V2-stage3-runner-fix/run_all.py`。使用完整仓库工作树，运行器从同级 `S23-V2-phase3` 定位七个实验脚本。

正式入口逐字节同步自已验证的 followup 版本。入口 SHA-256：92FF37B051575A7E394CF6EFE17B52EE5EA9DCCEB47142CF88E089CB096299A8。

本次回归 13/13 通过，套件退出码 0。见 sync-stdout.log、sync-stderr.log、sync-exit-code.txt。followup 目录保留为独立验证证据。OS 权限级保护仍为 DEFER，第四阶段继续冻结。
