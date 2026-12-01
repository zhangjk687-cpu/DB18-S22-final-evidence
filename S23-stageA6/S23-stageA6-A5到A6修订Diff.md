# S23 A5 → A6 修订 Diff（逐项改动对照）

修订依据：GT 第四轮 A5 独立审查（2026-12-01 23:23 左右到达 LED 对话，A5 暂缓签署；五份交付物通过、60/60 接受、Ed25519 双签名方向认可，但两项 P0 未通过，另三项 P1；A6 交 GT 第五轮独立审查）。
对照方法：A5 五份交付物（`~/workspace/v1.3-phase2/S23-stageA5/`）与 A6 六份交付物（`~/workspace/v1.3-phase2/S23-stageA6/`）逐项对照；模拟代码 T01–T60 部分已用程序比对，逐字节一致（见第二节）。

## 一、文件对照

| 文件 | A5（字节 / SHA-256） | A6（字节 / SHA-256） | 变化 |
|---|---|---|---|
| 技术调查报告-修订版.md | 59,705 / `a78e3fadeb083031059f84f0594bb7ce6ce8ef5a6cba634a1cd6da7b31d94ca1` | 40,635 / `06e24678f8cd34bcd93d8b9137b2032720e83daa6d81e59cacf2b193b0999e73` | 重写为 A6 版（新增第一节核实、第三节五项落实与一致性核对表、第六节风险、第七节 T61–T86、第八节；A5 报告结构保留，内容按 A6 更新） |
| s23_stageA_simulation.py | 124,678 / `754439ca4a547829dae1a0439c7a29590c60e454a2f7d8cc01d7adb26fc5c091`（2,468 行） | 213,479 / `1562d44fa5b07efb0583bcf7bdfa95795cd620088e881bdcdc7ed65dff1ded81`（4,166 行） | +88,801 字节、+1,698 行（模型代码 44,421 字节 + 测试 T61–T86 38,265 字节 + 题头/补丁约 6,115 字节） |
| 模拟运行输出-修订版-2026-12-01.txt | 16,523 / `805dc9a1111a580e5ea2fa6a739d5d73f64b16f0ec0720faf101ddd69baf15df`（60/60） | 21,412 / `a7a5f681432ba80ec9469654afe063d067f4431ee0ec63ad965f77001849bbe3`（86/86） | 新运行输出（2026-12-01 23:38:01 CST，第一跑；第二跑除时间行外逐行一致） |
| 最小修正方案-修订版.md | 61,310 / `720037de88f6bca71e587154e31725f79dc27e03ef80892b282678904d0e9aca` | 80,695 / `4c6ffd2315bc4ce4a6f76b21308fef5b82c5b3a1e47fed197e23a84e8913f80c` | +19,385 字节（第六节信任根/认领/撤销水位三小节、S23–S27、T61–T86、风险 17–21、待确认 4–5；一至五节原文承接） |
| SHA-256清单-A5/A6-2026-12-01.txt | 7,193 / `93606519a91db5675443706c938fa37ccb0da1380e48cf175fa213a3382e969f` | 见 `SHA-256清单-A6-2026-12-01.txt`（本文件不自含哈希） | 按 A6 五项修复对照重写 |
| 修订 Diff | —（A5 无此文件） | 本文件（A6 新增，GT 任务要求 6 份交付之一） | 新增 |

注：A5 报告 59,705 字节 → A6 报告 40,635 字节，字节数减少不是内容删减——A6 报告未全文复述 A5 报告的根因双 bug 细节与 T01–T60 逐项表（改为“持续状态”小节 + 分组汇总表并指向 A5 报告），新增内容为第一节核实、第三节五项落实与一致性核对表、第六节风险、第七节 T61–T86、第八节凭据核对。

## 二、模拟代码逐项改动（`s23_stageA6_simulation.py`）

| # | 位置 | A5 | A6 | 改动性质 |
|---|---|---|---|---|
| 1 | 模块题头 docstring | A5 修订依据（GT 第四轮 A4 复审 + 第二轮技术审查）、相对 A4 的 5 项修订、60/60 证据边界 | A6 修订依据（GT 第四轮 A5 审查）、相对 A5 的 5 项修订（P0-1、P0-2、P1-1、P1-2、P1-3）+ 第 6 项（60 项全保留）、86/86 证据边界 + 新增建模边界（多进程/撤销链/水位链/run_id 分支/指纹加载） | 重写 |
| 2 | 导入 | hashlib、io、json、logging、os、re、sys、tempfile、urllib.request | 增加 multiprocessing、shutil、threading、time | 新增 4 项 |
| 3 | `ApprovalTrust.__init__` | 参数 public_keys、revoked_ids、consumed_ids、watermark；无指纹字段 | 增加 `fingerprints=None`、`fingerprint_baseline_digest=None` 两个参数；None 表示未登记（`verify_trust_root` 必须拒绝，不默认通过） | 新增参数（向后兼容） |
| 4 | `MockScriptRun` 类 docstring | A4/A5 改注（mode/expected 显式参数、marker 传递、D 标记写入时机） | 追加 A6 改注三段：信任根先行（`enforce_trust_root` 默认 False 只为回归、真实脚本无开关）、锁内认领、水位同步、run_id 分支 | 追加 |
| 5 | `MockScriptRun.__init__` | 参数至 restored_sample、expected_sample | 增加 `enforce_trust_root=False`、`claim_store=None`、`watermark_store=None` 三个参数与赋值 | 新增参数（向后兼容） |
| 6 | `run_stage_e()` | 顺序：mode 检查 → D 标记核对 → E 审批验签 → 样本绑定 → 内存 set 记已用 → 内存水位更新 | 顺序：mode 检查 → 取独占锁（锁在整个 E 操作期间保持，finally 释放）→ 水位从磁盘同步 → 信任根验证（强制时）→ D 标记核对 → E 审批验签 → 样本绑定 → 锁内原子认领 → 内存已用补充 → 水位链原子推进（有存储时）或内存水位（无存储时） | 重写（核心改动） |
| 7 | 新增模型：公钥信任根 | 无（信任材料以内存对象传入，缺口从未建模） | `_key_fingerprint`、`_canonical_fingerprint_file`、`TrustedFingerprints`、`load_trusted_fingerprints`、`verify_trust_root`、`load_public_keys_file`、`load_trust_with_fingerprints`、`_a6_test_trust`、`_rotation_canonical`、`rotate_trust_root`、`_signed_approval_with`、`_attacker_approval`、攻击者测试密钥（固定种子 `s23-a6-test-signing-key-attacker`）、轮换测试密钥（固定种子 `s23-a6-test-rotation-key-kai/gt`） | 新增 |
| 8 | 新增模型：审批原子认领 | 无（内存 set） | `DiskClaimStore`（`claim.lock` 独占锁 O_EXCL、120 秒租约、空锁宽限期 10 秒；`claims/<approval_id>.json` 原子认领；`consumed.json` 仅作审计镜像）、`_e_claim_once`、`_race_claim_worker`（工作进程只经队列回传结果，不打印） | 新增 |
| 9 | 新增模型：撤销链 | 无（普通 JSON set） | `_revocation_canonical`、`make_revocation_entry`（双人签名、`entry_hash` 链住 `prev_hash`）、`verify_revocation_log`（逐条核对 prev_hash、双人 revoked_by、双签名、entry_hash 重算、链头哈希） | 新增 |
| 10 | 新增模型：水位链 | 无（内存 datetime） | `WatermarkStore`（`{value_iso, prev_hash, record_hash}` 哈希链；`load()` fail-closed；`advance()` 只进不退、先备份再原子写；`recover_temp()` 丢弃残留 `.tmp`；`genesis_record()` 创世记录） | 新增 |
| 11 | 新增模型：run_id 分支 | 无（`run_d_process` / `run_e_process` 各自传参，未建模 `main()` 分发位置） | `RunIdCounter`（确定性派生）、`run_d_process_with_run_id`、`script_main_dispatch`（D 分支生成 run_id 一次；E 分支只加载，不生成新值） | 新增 |
| 12 | 新增脚手架 | 无 | `_a6_disk_setup()`（临时目录下建项目目录与独立受保护基线目录，返回各路径与已签发审批；调用方负责 `shutil.rmtree` 清理） | 新增 |
| 13 | 测试 T01–T60 | 60 项（T13 在 `main()` 里） | **逐字节一致**（程序比对：`run_tests()` 从 `def` 行到 A6 插入标记之间 1,116 行，A5 与 A6 完全相同） | 未改动 |
| 14 | 测试 T61–T86 | 无 | 新增 26 项：T61–T67（P0-1）、T68–T76（P0-2，含 8 进程真实并发 T69 与 8 线程真实并发 T70）、T77–T80（P1-1）、T81–T84（P1-2）、T85–T86（P1-3） | 新增 |
| 15 | `main()` | 标题 A5、范围声明 60/60、T13 核对假 token + 凯哥/GT 测试私钥 | 标题 A6、范围声明 86/86（加信任根/认领/撤销链/水位链/run_id 分支）、T13 增加攻击者与轮换测试私钥核对 | 更新 |

## 三、修正方案逐项改动（`S23-stageA6-最小修正方案-修订版.md`）

| # | 位置 | A5 | A6 | 改动性质 |
|---|---|---|---|---|
| 1 | 标题与头表 | A5 修订版；依据 60/60；关键变化相对 A4 的五处改动 | A6 修订版；依据 86/86；关键变化相对 A5 的五处改动（GT 第四轮 A5 审查）；修正范围加 A6 五项；状态“**A6 通过也不等于批准 B**” | 更新 |
| 2 | 第一节前提 | 3 条（只改隔离脚本、第一次 S23 仍记 FAIL、禁止直接重跑完整脚本） | 加第 4 条：A6 新增五项只在 B 阶段落地，A 阶段只做方案 + 模拟 | 新增 |
| 3 | 第二节原则 | 10 条 | 加 5 条：信任根先行、原子认领、链式防删、run_id 单一来源（各 1 条，共 5 条） | 新增 |
| 4 | 第三节两处修正 | 修正 1（`request()` L61–74）、修正 2（L161–162） | 原文承接，未改动 | 未改动 |
| 5 | 第四节 helper | `extract_session_cookie`（约 45 行，逐条 HttpOnly） | 原文承接，未改动 | 未改动 |
| 6 | 第五节登录序列 | 参考实现 + 配套要求 | 原文承接，未改动 | 未改动 |
| 7 | 第六节 `run_stage_e()` | docstring 四项门禁；门禁全开块：内存 set 记已用 → 水位内存更新 → `save_trust(d, trust)` | docstring 加 A6 三段（信任根先行、独占锁、水位链）与五项门禁；先取独占锁（finally 释放），锁内：信任根验证 → D 标记 → 验签 → 样本绑定 → 锁内原子认领 → 水位链推进 | 重写 |
| 8 | 第六节 `load_approval_trust()` | 签名 `load_approval_trust(d)`；直接读公钥文件，无指纹验证；撤销/已用/水位只 `json.loads` | 签名改为 `load_approval_trust(d, protected_dir, expected_digest)`；新增 `load_trusted_fingerprints()`（指纹文件摘要核对 + 内容核对）与 `verify_trust_root()`（指纹先行）；撤销改走 `load_revocation_log()`（哈希链），水位改走 `load_watermark()`（哈希链），已用改走磁盘认领记录 | 重写 |
| 9 | 第六节 `save_trust()` | 普通 `write_text` 写回已用记录与水位 | **已废弃**：改为 `acquire_claim_lock` / `release_claim_lock` / `claim_approval` / `advance_watermark` / `load_watermark` / `load_revocation_log` 六个函数（只在 `run_stage_e()` 锁内调用） | 重写 |
| 10 | 第六节 `main()` | `run_id = "S23-RUN-" + uuid.uuid4().hex` 在分支前生成（L511）；E 分支 `trust = load_approval_trust(d)` 后“先验签” | `run_id` 移入 `--auth-only` 分支内生成一次；E 分支 `trust = load_approval_trust(d, PROTECTED_DIR, EXPECTED_DIGEST)`，注释改为“先验信任根，再验签”；`main()` 内加 `PROTECTED_DIR` / `EXPECTED_DIGEST` 部署定义注释 | 修正 |
| 11 | 第六节新增三小节 | 无 | “公钥信任根（A6 P0-1 新增）”、“审批原子认领（A6 P0-2 新增）”、“撤销清单与时间水位（A6 P1-1、P1-2 新增）” | 新增 |
| 12 | 第七节阶段门 | A 行 60/60（本交付即 A5 修订）；B 行 E 审批签名凭证验证落地；C 行 S1–S22；E 行验证 E 审批签名凭证 | A 行 86/86（本交付即 A6 修订）；B 行加信任根/认领/撤销链/水位链/run_id 分支落地；C 行 S1–S27；E 行验证公钥信任根与 E 审批签名凭证 | 更新 |
| 13 | 第八节静态检查 | S1–S22 | 加 S23（指纹验证）、S24（认领锁机制）、S25（认领写入失败即停止）、S26（撤销链与水位链权限及验证）、S27（run_id 只在 D 分支生成） | 新增 5 项 |
| 14 | 第八节模拟测试 | T01–T60，60/60 | 标题与引言改为 T01–T86、86/86；测试表加 T61–T67、T68–T76、T77–T80、T81–T84、T85–T86 五行；证据边界加 A6 新增建模边界四条 | 更新 |
| 15 | 第九节风险 | 16 项（含第 13 项“60/60 证明模拟逻辑”） | 加 17–21（自签自验、并发认领、锁遗留、撤销/水位被删改、`enforce_trust_root=False` 误读）；第 13 项改为“86/86 证明模拟逻辑”并补齐未验证清单 | 新增 5 项 + 更新 1 项 |
| 16 | 第十节待确认 | 3 项（overview 字段、E 审批签发流程、D/E 传递落地细节） | 加第 4 项（信任根部署传递链路）、第 5 项（原子认领部署参数） | 新增 2 项 |

## 四、报告逐项改动（`S23-stageA6-技术调查报告-修订版.md`）

| # | 位置 | A5 | A6 | 改动性质 |
|---|---|---|---|---|
| 1 | 新增第一节 | 无（A5 第一节为根因双 bug） | “GT 两项 P0 主张逐项核实”：P0-1、P0-2、P1-1、P1-2、P1-3 各附 A5 代码原文行号与核对结果，结论均为属实 | 新增 |
| 2 | 第二节 | 五项待源码确认事项的逐项结论 | 改为“A5 已确认事项的持续状态（A6 未改动的部分，仍有效）” | 重写 |
| 3 | 第三节 | 两轮 GT 审查五项修复的逐项落实（P0 审批真实性、P0-2 marker、P0-3 标记时机、P1 expected、P1-1 六项核对）+ 60/60 证据边界 | 改为 GT 第四轮审查五项修复的逐项落实（P0-1、P0-2、P1-1、P1-2、P1-3）+ 新增第六项“代码与注释一致性逐项核对”（9 条）+ 第七项 86/86 证据边界（含 A6 新增建模边界五条） | 重写 |
| 4 | 第四节阶段门 | A 行 60/60（本交付即 A5 修订）；C 行 S1–S22 | A 行 86/86（本交付即 A6 修订）；B 行加信任根/认领/撤销链/水位链/run_id 分支落地；C 行 S1–S27；E 行验证公钥信任根与 E 审批签名凭证 | 更新 |
| 5 | 第五节 SHA 清单 | A5 五份交付物 | A6 六份交付物（指向 `SHA-256清单-A6-2026-12-01.txt`）；快照与原件值未变 | 更新 |
| 6 | 第六节修改范围与风险 | A5 修改范围与风险清单 | 修改范围改为 A6 模拟新增内容；风险清单改为 10 项（A6 新增风险 2–8，含指纹/并发/锁遗留/撤销水位/`enforce_trust_root` 误读/参考实现误用） | 重写 |
| 7 | 第七节模拟测试 | T01–T60 逐项表（60 行） | T01–T60 改为分组汇总表（16 组，逐项内容见 A5 报告第七节）；新增 T61–T86 逐项表（26 行）；汇总改为 86/86，运行时间 2026-12-01 23:38:01 CST，输出 21,412 字节，复跑逐行一致 | 更新 |
| 8 | 第八节凭据核对 | 凭据安全核对表（A5） | 保留 A5 对照，加攻击者测试私钥、轮换测试私钥、测试密钥声明、公钥被换、审批重复使用、撤销被删改、水位被改、部署目录访问控制 8 行 | 更新 |
| 9 | 附录 | A5 交付物 SHA 清单 | A5 五份 SHA 复算值（未改动）+ A6 六份指向清单 + 两跑记录 | 更新 |

## 五、未改动项（A6 不碰）

- A5 五份原始证据：字节数与 SHA-256 已复算，与 `SHA-256清单-A5-2026-12-01.txt` 一致，未改动（报告 `a78e3fadeb083031059f84f0594bb7ce6ce8ef5a6cba634a1cd6da7b31d94ca1`、模拟 `754439ca4a547829dae1a0439c7a29590c60e454a2f7d8cc01d7adb26fc5c091`、输出 `805dc9a1111a580e5ea2fa6a739d5d73f64b16f0ec0720faf101ddd69baf15df`、修正方案 `720037de88f6bca71e587154e31725f79dc27e03ef80892b282678904d0e9aca`、清单 `93606519a91db5675443706c938fa37ccb0da1380e48cf175fa213a3382e969f`）。
- 快照文件（`S23-stageA2/` 三份）与原件值（manifest 声明）未变。
- 根因双 bug、A5 五项修复、阶段门 A/B/C/D/E 设计未变；B/C/D/E 继续冻结，首次 S23 FAIL 永久保留。
- 修正方案第三、四、五节（两处修正、helper、登录序列）原文承接，未改动。
- 模拟代码 T01–T60 逐字节一致（1,116 行，程序比对）。

## 六、证据边界（重申）

本修订只做技术方案、模拟代码和纯模拟测试。86/86 证明的是模拟逻辑，不能升级为真实脚本安全验收通过。真实批准人密钥注册、公钥信任根防篡改、并发审批认领、撤销记录真实持久化、真实脚本 Ed25519 落地、argparse 真实执行、finally 真实执行顺序、overview 真实响应字段均未验证，须在 B→C→D/E 中逐项验证。模拟密钥均由固定测试种子派生，不是凯哥和 GT 的真实批准密钥。
