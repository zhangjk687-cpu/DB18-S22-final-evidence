# S23-V2 第三阶段日志保护修复

基线：afe293e9ebfc7a022a8e35c3a8726539824ae1a1
原版 run_all.py SHA-256：5B0C43B1F24E62A76784A14CC6364FB973DC4F8CB39569A6DF1D7099FACEBB9D
修复版 run_all.py SHA-256：2D031ABD994DA12EB3C1037EF2880E6860E748F9326E1D00B1062552FA350239

| 要求 | 结果 | 专项证据 |
|---|---|---|
| R1 | PASS | 两次默认生成不同 ID，启动记录含 UTC 时间 |
| R2 | PASS | 三次虚构运行独立保存 |
| R3 | PASS | 目录已存在即拒绝，目录保持原样 |
| R4 | PASS | 首次虚构失败退出 7，后续运行后哈希不变 |
| R5 | PASS | 开始前 SHA-256 与已知值一致 |
| R6 | PASS | 新增、修改、删除分别命中 |
| R7 | PASS | 同一 ID 再次执行，证据哈希不变 |
| R8 | PASS | 排他打开拒绝覆盖，虚构历史目录哈希不变 |
| R9 | PASS | 注入日志打开失败，保留启动时间、已完成包、阶段及退出码 |
| R10 | PASS | 专项验证只访问 D 盘虚构夹具，子进程异常的 stdout/stderr 保留，拒绝工作区与证据目录重叠 |

首轮专项测试因 R1 测试 mock 间接调用自身退出 1，记录在 test-stdout.log / test-stderr.log；修正测试后全部 10 项通过，退出 0。完整复测输出在 verified-stdout.log / verified-stderr.log。unittest 用 ok / ERROR 标示各项结果，退出码文件记录整套退出码；虚构子进程的退出码由测试断言逐项验证。

可捕获异常会写 summary。强制终止或磁盘耗尽时，只能保留此前已落盘的记录，可能缺少最终退出码。保护由运行器的排他写入及路径隔离实现，未改变历史目录 ACL。原始 P1–P7 实验和第四阶段未运行。
