# S23 A6 → A7 修订 Diff（逐项改动对照）

修订依据：GT 第五轮 A6 独立审查（2026-12-01 23:55 到达，思考 3m 50s，A6 暂缓签署；六份交付物通过、86/86 接受、公钥信任根设计通过、撤销链及 run_id 模拟通过，但两项 P0 未通过，另有一项 P1；A7 交 GT 第六轮独立审查）。
对照方法：A6 六份交付物（`~/workspace/v1.3-phase2/S23-stageA6/`）与 A7 六份交付物（`~/workspace/v1.3-phase2/S23-stageA7/`）逐项对照；模拟代码 T01–T86 部分已用程序比对（difflib，见第二节）。

## 一、文件对照

| 文件 | A6（字节 / SHA-256） | A7（字节 / SHA-256） | 变化 |
|---|---|---|---|
| 技术调查报告-修订版.md | 40,635 / `06e24678f8cd34bcd93d8b9137b2032720e83daa6d81e59cacf2b193b0999e73` | 45,773 / `ab4006a106a76b6aeaa3066d45f42236f709506daa383e750c6a0aa0e2a1ebd7` | 重写为 A7 版（第一节改为 GT 第五轮三项主张逐项核实 + 附加发现 + T75 夹具说明；第三节改为三项修复落实 + 一致性核对表追加 10–14 项 + 102/102 证据边界；第六节风险加 11–13 项；第七节加 T87–T102 逐项表与首跑 92/102 说明；第八节加 3 行；附录更新） |
| s23_stageA_simulation.py | 213,479 / `1562d44fa5b07efb0583bcf7bdfa95795cd620088e881bdcdc7ed65dff1ded81`（4,165 行） | 286,610 / `60966eab6773c3d72d6492e003c91d38a470948e0a321d194145cac517af2c09`（5,610 行） | +73,131 字节、+1,445 行（锁/租约/接管模型约 38,000 字节 + 水位历史链约 12,000 字节 + 测试 T87–T102 约 19,000 字节 + 其余约 4,000 字节；T01–T86 仅 T75 夹具一处改动，见第二节） |
| 模拟运行输出-修订版-2026-12-01.txt | 21,412 / `a7a5f681432ba80ec9469654afe063d067f4431ee0ec63ad965f77001849bbe3`（86/86） | 24,578 / `25b88d45126a0ccd18776df77f208cea404b671b914e4802794ca7cbd6efb5f9`（102/102） | 新运行输出（取第二验证跑，2026-12-02 00:16:15 CST；第一验证跑 2026-12-02 00:14:14 CST，除时间行外逐行一致） |
| 最小修正方案-修订版.md | 80,695 / `4c6ffd2315bc4ce4a6f76b21308fef5b82c5b3a1e47fed197e23a84e8913f80c` | 103,411 / `40ea8c58ac82194fe4947b6aff2574d06837296af4d27198716d3e4b287f4198` | +22,716 字节（第六节 run_stage_e 重构 + 取锁/释放/水位/续租/fencing/teardown/接管 helper + 三小节、S28–S30、T87–T102、风险 22–24、待确认 6–7；一至五节原文承接，第二节加 A7 三条原则） |
| SHA-256清单-A6/A7-2026-12-01.txt | 7,870 / `f75d96a5d062b53ecea1a434f8b3639717f95a82498d32b9c877ce4cba3935a6` | 见 `SHA-256清单-A7-2026-12-01.txt`（本文件不自含哈希） | 按 A7 三项修复对照重写 |
| 修订 Diff | `S23-stageA6-A5到A6修订Diff.md`（15,595 字节） | 本文件 | 重写为 A6→A7 版 |

注：A6 报告 40,635 字节 → A7 报告 45,773 字节，字节数增加主要来自第一节三项核实（含代码原文引用与附加发现）、第三节三项落实与一致性核对表追加、第七节 T87–T102 逐项表与执行问题说明；A6 报告的 T61–T86 逐项表改为分组汇总 + A7 规则说明，未删除 A6 的核实结论（第一节与第三节的 A6 五项落实改为“持续状态”小节指向 A6 报告）。

## 二、模拟代码逐项改动（`s23_stageA7_simulation.py`）

| # | 位置 | A6 | A7 | 改动性质 |
|---|---|---|---|---|
| 1 | 模块题头 docstring | A6 修订依据（GT 第四轮 A5 审查）、相对 A5 的 5 项修订、86/86 证据边界 | A7 修订依据（GT 第五轮 A6 审查）、相对 A6 的 3 项修订（P0-1、P0-2、P1）+ 第 4 项（86 项全保留）、102/102 证据边界 + 新增建模边界（锁覆盖全程/续租接管/水位历史链） | 重写 |
| 2 | 导入 | hashlib、io、json、logging、multiprocessing、os、re、shutil、sys、tempfile、threading、time、urllib.request（无 sqlite3） | 增加 `import sqlite3`（L140，SQLiteClaimStore 用） | 新增 1 项 |
| 3 | `DiskClaimStore` 锁状态 | `_lock_status()` 只返回 absent / live / expired / empty-stale / unparseable；过期判断只看租约 | 增加 `expired-dead`（租约过期且持锁进程已死亡，可接管）与 `expired-live`（租约过期但持有进程仍存活，任何人不得打破）两态；新增 `_holder_alive()`（`os.kill(pid, 0)` 存活核对）与 `_lock_digest()`（锁摘要，供接管二次确认） | 重写 + 新增 |
| 4 | `DiskClaimStore.acquire_lock` | “读状态→`os.unlink`”两步删过期锁；无 fencing 概念 | 改走 `_takeover_lock()`：意向文件 `claim.lock.takeover` 经 `O_EXCL` 串行化 + 读锁摘要二次确认 + 唯一临时文件 + `os.replace` 原子换锁 + 写后重读核对 fencing；新 fencing = 旧值 + 1（无旧值从 1 起）；新增 `_cleanup_stale_intent()`（陈旧意向清理：超 30 秒或 owner 已死亡；解析失败的超 5 秒未变） | 重写 |
| 5 | `DiskClaimStore.release_lock` | 只核对 run_id；签名 `release_lock(self, run_id)` | 核对 owner_pid + run_id + fencing（传入时）；删除前用 `open`+`fstat` 与 `os.stat` 比对 inode；签名 `release_lock(self, run_id, fencing=None)`（向后兼容，调用方均只传一个位置参数） | 重写 |
| 6 | `DiskClaimStore.renew_lease` | 只有定义（L1764）、零调用点；截断原位写 | 原子 replace + `renew_nonce` 写后重读核对；续租前先复核 fencing（锁已易主即拒绝）；新增 `LeaseRenewer` 守护线程（`LEASE_SECONDS//3` 周期调用，失败记错停表）与 `start_renewal` / `stop_renewal`（释放锁前显式停表）；成功续租记 `renew_count` | 重写 + 新增调用机制 |
| 7 | `DiskClaimStore` 新增方法 | 无 | `_assert_fencing()`（每步 E 操作前复核 pid/run_id/fencing 一致且租约未过期）、`recover()` 改两态（只打破 expired-dead/empty-stale，expired-live 上报 `live-expired-lock-kept` 不动，打破前同样用意向文件串行化） | 新增 + 重写 |
| 8 | `MockScriptRun.run_stage_e()` | 顺序：mode 检查 → 取独占锁 → 水位同步 → 信任根验证（强制时）→ D 标记核对 → E 审批验签 → 样本绑定 → 锁内原子认领 → 内存已用补充 → 水位链原子推进 → `finally` 释放锁 → 返回 `"entered-but-not-executed"`（永不执行 E 操作） | 顺序：取锁 → 读 fencing → 启动续租线程 → 内层 try：门禁（同前）→ 认领 → 水位推进 → `e_ops` 逐项执行（每步前 `_run_e_phase` 内复核 fencing）→ 返回 `"e-executed"`；内层 except：安全收尾再抛原异常；内层 else：安全收尾，失败则抛收尾错误；外层 finally：先停续租线程，再释放锁（核对 pid + run_id + fencing） | 重写（核心改动，P0-1） |
| 9 | `MockScriptRun` 新增方法 | 无 | `_run_e_phase()`（执行前复核 fencing；操作只记入操作日志与计数器，不碰真实 WAL/数据库/服务）、`_safe_teardown()`（停实例 → 恢复配置 → 正式库前后对账；每步失败记入清单、不中断其余步骤、不掩盖原异常） | 新增 |
| 10 | `MockScriptRun.__init__` | 日志字段至 `counters` 等 | 增加日志字段 `e_op_log` / `teardown_log` / `teardown_errors` | 新增字段 |
| 11 | 新增模型：SQLite 原子认领 | 无 | `SQLiteClaimStore`（`BEGIN IMMEDIATE` 事务内认领 + 已用镜像，`approval_id` 主键冲突即拒绝；`claim` / `is_claimed` / `consumed_list`）+ 多进程工作函数 `_race_sqlite_worker` | 新增 |
| 12 | 新增模型：水位历史链 | `WatermarkStore`（单条记录 `{value_iso, prev_hash, record_hash}`） | 新增 `WatermarkHistory`（历史文件 `S23-时间水位-历史.jsonl` 只追加 + 锚点文件 `S23-时间水位-链头.jsonl` 独立受保护目录；`load()` 全链验证、`advance()` 先刷新 `.bak` 再依次追加两行、`recover()` 清 `.tmp` + `.bak` 真实恢复验证、`_verify_history` / `_verify_anchor` / `genesis_record`）；旧 `WatermarkStore` 保留不动（T81–T84 回归用），尚未接入 `run_stage_e()`（切换是 B 阶段落地步骤） | 新增（旧类保留） |
| 13 | 新增多进程工作函数 | `_race_claim_worker`（认领竞争） | `_race_e_worker`（双审批并发启动 E）、`_race_takeover_worker`（8 恢复进程同时接管）、`_race_sqlite_worker`（SQLite 认领竞争） | 新增 |
| 14 | 新增脚手架 | `_a6_disk_setup()` | `_a7_wm_setup()`（建工作目录与独立受保护锚点目录，返回已推进两行的 WatermarkHistory；调用方负责 `shutil.rmtree` 清理） | 新增 |
| 15 | 测试 T01–T86 | 86 项 | **除 T75 夹具外逐字节一致**（程序比对 difflib：A6 `run_tests()` 区域 1,878 行 vs A7 T01–T86 区域 1,880 行，相同比例 0.9979；差异仅 3 处：① 插入 4 行注释说明 T75 夹具修正；② 1 行 `stale75 = {"owner_pid": os.getpid(), ...}` → `{"owner_pid": 999999, ...}`；③ 段尾 `return results` + 空行移至 T87–T102 之后，属区域边界、非改动） | 仅 T75 夹具修正 |
| 16 | 测试 T87–T102 | 无 | 新增 16 项：T87–T89（P0-1 锁覆盖全程）、T90–T95（P0-2 续租与接管）、T96–T101（P1 水位历史链）、T102（P0-1/P0-2 失锁即停） | 新增 |
| 17 | `LeaseRenewer` 命名冲突修复 | —（A6 无此线程） | `LeaseRenewer` 首次写入时用 `self._stop = threading.Event()`，覆盖了 `threading.Thread` 内部的 `_stop()` 方法，`join()` 报错 `TypeError: 'Event' object is not callable`，首跑 92/102；已改名 `_stop_event`，并在类注释中写明原因；两遍验证跑均为 102/102 | 执行中修复（见报告第七节） |
| 18 | T90 输出文案 | —（A6 无此测试） | 首版文案含时变计数“续租线程真实调用 %d 次”，两遍验证跑之间在 3 次与 4 次之间波动，输出除时间行外逐行一致的要求不满足；已改为“不少于 2 次”（断言仍为 `renew_count >= 2`，证明力度不变），再连跑两遍验证逐行一致 | 执行中修复（见报告第七节） |
| 19 | `main()` | 标题 A6、范围声明 86/86、T13 核对假 token + 五把测试私钥 | 标题 A7、范围声明 102/102（加锁覆盖全程/续租接管/SQLite 认领/水位历史链）、T13 核对不变 | 更新 |

## 三、修正方案逐项改动（`S23-stageA7-最小修正方案-修订版.md`）

| # | 位置 | A6 | A7 | 改动性质 |
|---|---|---|---|---|
| 1 | 标题与头表 | A6 修订版；依据 86/86；关键变化相对 A5 的五处改动；修正范围 A6 五项 | A7 修订版；依据 102/102；关键变化相对 A6 的三处改动（GT 第五轮 A6 审查）；修正范围加 A7 三项（A6 五项保留）；状态“**A7 通过也不等于批准 B**” | 更新 |
| 2 | 第一节前提 | 4 条（第 4 条：A6 新增五项只在 B 阶段落地） | 第 4 条改为：A7 新增三项只在 B 阶段落地（锁覆盖整个 E 操作、租约续租与接管 fencing、时间水位追加式历史链），A 阶段只做方案 + 模拟（102/102）；A6 新增五项全部保留 | 更新 |
| 3 | 第二节原则 | 15 条 | 加 3 条：锁覆盖全程、租约是活物不是死值、历史链须有独立锚点 | 新增 |
| 4 | 第三、四、五节 | 两处修正、helper、登录序列 | 原文承接，未改动 | 未改动 |
| 5 | 第六节 `run_stage_e()` docstring | A6 三段（信任根先行、独占锁、水位链）与五项门禁 | 加 A7 三段（锁覆盖整个 E 操作、续租线程、水位历史链与切换说明） | 追加 |
| 6 | 第六节 `run_stage_e()` 函数体 | `finally` 先释放锁，然后才执行 E 操作（P0-1 缺陷） | 重构为：取锁 → 启动续租 → 门禁 → 认领 → 全部五步 E 操作（每步前复核 fencing）→ 安全收尾 → `finally` 里最后释放锁；内层 try/except/else（失败收尾再抛原异常 / 成功收尾失败则抛收尾错误）+ 外层 finally（先停续租线程，再释放锁） | 重写（核心改动） |
| 7 | 第六节 `acquire_claim_lock` / `release_claim_lock` | 过期锁可打破（须重试一次确认）；释放“仅锁的持有者（owner_pid 与 run_id 一致）可释放”但代码只查 run_id | 过期分 expired-dead/expired-live 两态 + 接管走意向文件；释放核对 owner_pid + run_id + fencing，删除前比对 inode（代码与注释不一致已修齐） | 重写 |
| 8 | 第六节 `advance_watermark` / `load_watermark` | 单条记录哈希链原子写 / fail-closed 加载 | 原文保留作回归对照；新增 `advance_watermark_history` / `load_watermark_history` / `recover_watermark_history`（追加式历史链 + 独立锚点 + `.bak` 真实恢复验证） | 新增（旧函数保留） |
| 9 | 第六节新增 helper | `acquire_claim_lock` / `release_claim_lock` / `claim_approval` / `advance_watermark` / `load_watermark` / `load_revocation_log` | 新增 `renew_lease`（原子 replace + renew_nonce 写后重读核对）、`start_renewal` / `stop_renewal`（续租线程）、`assert_fencing`（每步复核）、`teardown_e`（安全收尾）、`_takeover_lock`（意向文件串行化 + 原子换锁 + fencing） | 新增 |
| 10 | 第六节新增三小节 | “公钥信任根”、“审批原子认领”、“撤销清单与时间水位” | 新增“锁覆盖整个 E 操作（A7 P0-1 新增）”、“租约续租与接管 fencing（A7 P0-2 新增）”、“时间水位追加式历史链（A7 P1 新增）”；“审批原子认领”小节的“锁的持有期” bullet 修正（A6 文字与代码不一致已写明）、“恢复” bullet 改为两态；“撤销清单与时间水位”小节的水位 bullet 改为指向 A7 新小节 | 新增 + 修正 |
| 11 | 第七节阶段门 | A 行 86/86（本交付即 A6 修订）；B 行信任根/认领/撤销链/水位链/run_id 分支落地；C 行 S1–S27 | A 行 102/102（本交付即 A7 修订）；B 行加锁覆盖全程/续租接管/WatermarkHistory 切换落地；C 行 S1–S30 | 更新 |
| 12 | 第八节静态检查 | S1–S27 | 加 S28（续租真实调用与 fencing 复核）、S29（接管无 TOCTOU）、S30（水位历史链与锚点） | 新增 3 项 |
| 13 | 第八节模拟测试 | T01–T86，86/86 | 标题与引言改为 T01–T102、102/102；测试表加 T87–T89、T90–T95、T96–T101、T102 四行；证据边界加 A7 新增建模边界五条（含 T90 续租次数时变说明与 WatermarkHistory 未接入说明） | 更新 |
| 14 | 第九节风险 | 21 项（含第 13 项“86/86 证明模拟逻辑”） | 加 22–24（锁在真正执行 E 之前就释放、续租无调用点与接管竞态、水位单条记录可回滚）；第 13 项改为“102/102 证明模拟逻辑”并补齐未验证清单；第 3、4、6 项更新为 A7 状态 | 新增 3 项 + 更新 4 项 |
| 15 | 第十节待确认 | 5 项（overview 字段、E 审批签发流程、D/E 传递落地细节、信任根部署传递链路、原子认领部署参数） | 加第 6 项（锁租约与接管部署参数：续租周期、续租线程守护、Windows 存活核对、意向清理时限、互斥锁与 SQLite 二选一）、第 7 项（水位历史链部署参数：历史/锚点路径与 ACL、保留与归档、.bak 保留与清理） | 新增 2 项 |

## 四、报告逐项改动（`S23-stageA7-技术调查报告-修订版.md`）

| # | 位置 | A6 | A7 | 改动性质 |
|---|---|---|---|---|
| 1 | 新增第一节 | “GT 两项 P0 主张逐项核实”（P0-1、P0-2、P1-1、P1-2、P1-3，各附 A5 代码原文行号） | “GT 两项 P0 与一项 P1 主张逐项核实”：P0-1（修正方案第六节 run_stage_e 顺序 + 模拟 L1204–1268 + T76 未建模顺序）、P0-2（renew_lease 零调用点 + `_lock_status` 无存活检查 + 接管两步竞态）、P1（WatermarkStore 单条记录 + `.bak` 全文件只有写没有读 + `recover_temp` 只删 `.tmp`），各附 A6 代码原文行号与核对结果，结论均为属实；另附 MUSE 附加发现（release_lock 注释与代码不一致）与 T75 夹具说明 | 重写 |
| 2 | 第二节 | “A5 已确认事项的持续状态（A6 未改动的部分，仍有效）” | 改为“A6 已确认事项的持续状态（A7 未改动的部分，仍有效）”，加 T75 夹具修正说明 | 重写 |
| 3 | 第三节 | GT 第四轮审查五项修复的逐项落实（P0-1、P0-2、P1-1、P1-2、P1-3）+ 第六项一致性核对表（9 条）+ 第七项 86/86 证据边界 | 改为 GT 第五轮审查三项修复的逐项落实（P0-1、P0-2、P1）+ 第四项一致性核对表追加 10–14 项（含 `_stop` 命名冲突）+ 第五项 102/102 证据边界（含 A7 新增建模边界五条） | 重写 |
| 4 | 第四节阶段门 | A 行 86/86（本交付即 A6 修订）；C 行 S1–S27 | A 行 102/102（本交付即 A7 修订）；B 行加锁覆盖全程/续租接管/水位历史链落地；C 行 S1–S30 | 更新 |
| 5 | 第五节 SHA 清单 | A6 六份交付物（指向 `SHA-256清单-A6-2026-12-01.txt`）；快照与原件值未变 | A7 六份交付物（指向 `SHA-256清单-A7-2026-12-01.txt`）；快照与原件值未变 | 更新 |
| 6 | 第六节修改范围与风险 | A6 修改范围（模拟 +88,801 字节）与风险清单 10 项 | 修改范围改为 A7 模拟新增内容（+73,131 字节）与 T75 夹具修正；风险清单改为 13 项（A7 新增风险 11–13，第 1、3、4、6、9、10 项更新） | 重写 |
| 7 | 第七节模拟测试 | T01–T60 分组汇总表；T61–T86 逐项表（26 行）；汇总 86/86，运行时间 2026-12-01 23:38:01 CST，输出 21,412 字节 | T01–T60 分组汇总表不变；T61–T86 逐项表不变，加 A7 规则说明（T72/T75/T76）；新增 T87–T102 逐项表（16 行）；汇总改为 102/102，验证跑两遍 2026-12-02 00:14:14 / 00:16:15 CST，输出 24,578 字节；加首跑 92/102 与 T90 文案修正说明 | 更新 |
| 8 | 第八节凭据核对 | 凭据安全核对表（A6，10 行） | 保留 A6 对照，加续租线程与接管 fencing、水位历史链回滚、水位历史链部署切换 3 行 | 更新 |
| 9 | 附录 | A5 五份 SHA 复算值 + A6 六份指向清单 + 两跑记录（86/86） | A6 六份 SHA 复算值（未改动）+ A7 六份指向清单 + 两跑记录（102/102）与执行问题说明 | 更新 |

## 五、未改动项（A7 不碰）

- A6 六份原始证据：字节数与 SHA-256 已复算，与 `SHA-256清单-A6-2026-12-01.txt` 一致，未改动（报告 `06e24678f8cd34bcd93d8b9137b2032720e83daa6d81e59cacf2b193b0999e73`、模拟 `1562d44fa5b07efb0583bcf7bdfa95795cd620088e881bdcdc7ed65dff1ded81`、输出 `a7a5f681432ba80ec9469654afe063d067f4431ee0ec63ad965f77001849bbe3`、修正方案 `4c6ffd2315bc4ce4a6f76b21308fef5b82c5b3a1e47fed197e23a84e8913f80c`、清单 `f75d96a5d062b53ecea1a434f8b3639717f95a82498d32b9c877ce4cba3935a6`、Diff `7e74089cd846f0ac43e3af77608839a7fe259efa0fb1ed1b987f1524f0fb3f7d`）。
- 快照文件（`S23-stageA2/` 三份）与原件值（manifest 声明）未变。
- 根因双 bug、A6 五项修复、阶段门 A/B/C/D/E 设计未变；B/C/D/E 继续冻结，首次 S23 FAIL 永久保留。
- 修正方案第三、四、五节（两处修正、helper、登录序列）原文承接，未改动。
- 模拟代码 T01–T86 除 T75 夹具一处改动外逐字节一致（difflib 相同比例 0.9979，见第二节第 15 项）。

## 六、证据边界（重申）

本修订只做技术方案、模拟代码和纯模拟测试。102/102 证明的是模拟逻辑，不能升级为真实脚本安全验收通过。真实批准人密钥注册、公钥信任根防篡改、并发审批认领、撤销记录真实持久化、真实脚本 Ed25519 落地、argparse 真实执行、finally 真实执行顺序、锁覆盖真实 E 操作全程、续租线程真实调用、接管 fencing 真实执行、水位历史链真实部署、overview 真实响应字段均未验证，须在 B→C→D/E 中逐项验证。模拟密钥均由固定测试种子派生，不是凯哥和 GT 的真实批准密钥。
