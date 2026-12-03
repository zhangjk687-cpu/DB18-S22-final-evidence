# S23-V2 第三阶段日志保护：正式运行入口

唯一正式入口为 [S23-V2-stage3-runner-fix-followup/run_all.py](../S23-V2-stage3-runner-fix-followup/run_all.py)。请使用完整仓库工作树，以便入口找到相邻的 `S23-V2-phase3` 原始实验脚本。

本目录的 `run_all.py` 为历史修复版本，仅供审计，已停止使用。

[GT 复核的固定提交](https://github.com/zhangjk687-cpu/DB18-S22-final-evidence/commit/271d745d05f403764f85f65fcb2e0ee70d0c7820)对应 13 项专项测试通过。OS 权限级保护仍为 DEFER。运行原有实验和第四阶段实机测试须遵守各自审批边界；本公告仅统一入口。
