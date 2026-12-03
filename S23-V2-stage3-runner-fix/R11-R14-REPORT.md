# R11–R14 正式入口交付证据

- R11 PASS：正式入口 SHA-256 为 92FF37B051575A7E394CF6EFE17B52EE5EA9DCCEB47142CF88E089CB096299A8。正式清单逐项核验，旧版 10 项脚本及历史日志条目全部保留。
- R12 PASS：13 项套件以新文件 test_run_all_13.py 逐字节同步自 followup。
- R13 PASS：从 S23-V2-stage3-runner-fix 目录执行，13/13，退出 0。冻结提交中的 7 个路径与正式运行器声明对应；回归使用相同相邻目录布局中的虚构脚本。stderr 中缺失脚本报错是预期拒绝证据。
- R14：交付正式清单、测试、stdout、stderr、退出码、报告。SHA256SUMS 同时列出目录交付文件清单，清单自身除外。

OS 权限级保护 DEFER。原 P1～P7 和 W1～W7 未执行。
