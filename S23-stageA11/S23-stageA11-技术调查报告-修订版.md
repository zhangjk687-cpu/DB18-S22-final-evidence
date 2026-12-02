# S23 A11 技术调查报告（修订版）

- 审查对象：A10 固定提交 `51f8b773a3c825a881b79388325f1adc7a5f10c9`，路径 `S23-stageA10/`；本次 A11 修订模拟代码 `s23_stageA11_simulation.py`，146 项测试。
- 修订依据：GT 第九轮 A10 独立审查（2026-12-02 16:39，浏览器逐字抄回，思考 9m 32s）。A10 核心 P0 修复通过核心审查、整体暂缓签署，不批准 B/C/D/E；六份交付物齐全、A10 五份文件 SHA-256 GT 独立复算 5/5 一致、A9 五份文件 SHA-256 GT 独立复算 5/5 一致、142/142 模拟结果接受；GT 正式纠正第八轮 P0-1 的执行路径描述（MUSE 的路径纠正被接受）；须补充四项 P1。
- 本次工作性质：只做技术方案、模拟代码和纯模拟测试。严禁改真实项目文件、启动服务、连正式数据库、执行 WAL/备份/恢复。A10 六份原始证据未动（SHA 已复算，见第八节）。
- 运行：`python3 -B s23_stageA11_simulation.py`，两遍均为 146/146 通过、退出码 0。

## 第一节 逐项核实结论（先核实、后落方案）

本节逐项核实 GT 第九轮四项 P1 补充主张对照 A10 模拟代码原文的结果。核实方法：直接读 A10 模拟代码（`S23-stageA10/s23_stageA10_simulation.py`，7,996 行）对应行，不依赖任务书转述。结论先行：**四项主张全部属实，无不属实项。**

### （一）P1-1：初始化失败捕获只针对 StageRefused——属实

A10 代码 `MockScriptRun.run_stage_e()` 初始化段（L1588–1623）：

- S0 取锁段（L1595–1602）：`acquire_lock()` 包在 `try` 里，`except StageRefused as exc:`（L1596）。
- S1 初始化段（L1603–1610）：`fencing = self._read_lock_fencing(expected.run_id)`（L1606）、`renewer = self.claim_store.start_renewal(expected.run_id)`（L1607），`except StageRefused as exc:`（L1610）。
- `DiskClaimStore.start_renewal()`（A10 L2713–2723）：`renewer = LeaseRenewer(self, run_id, interval=interval)`（L2721）后直接 `renewer.start()`（L2722），无 try；`LeaseRenewer` 是 `threading.Thread` 子类（A10 L2879）。Python 的 `Thread.start()` 在线程无法启动时抛 `RuntimeError`（如无法创建新线程），不一定是 `StageRefused`。

核实结论：**属实。** 若 `start()` 抛 `RuntimeError`，异常穿出外层 try（只有 finally）到 `finally`：`renewer` 仍为 None（赋值未完成）、`renewer_started` 为 False，跳过停续租；`lock_acquired` 为 True，走 `release_lock()` 释放锁；但 S1 受限收尾（`_safe_teardown(allow_config_restore=False)`）根本没走到，`teardown_state` 停在 `"acquired"`，状态记录不能准确反映初始化失败。A11 已改：初始化段 except 扩大为所有普通 `Exception`（A11 L1651），`BaseException` 不捕获；其余 S1 处理不变（见第二节）。

### （二）P1-2：`_restore_config()` 的 finally 未检查 `_mutex_release()` 返回值——属实

A10 代码 `MockScriptRun._restore_config()`（L1188–1251）最后：

- L1249–1251：`finally: if mutex_token is not None: self.claim_store._mutex_release(mutex_token)`——返回值未被读取、未被检查。
- `DiskClaimStore._mutex_release()`（A10 L2300 起）返回布尔值：身份不符或删除失败返回 `False`，真正释放返回 `True`。

核实结论：**属实。** 释放失败时 `config_restored` 已在 L1250 之前置为 True，`_safe_teardown()` 的通用 `except Exception` 分支无错误可记，会把“恢复配置”记入 `teardown_log`，运行仍可能报告成功；互斥保护的完整释放状态没有被确认。A11 已改：finally 里检查返回值，False 即记 `config_mutex_release_failed` 并以 `StageRefused` 拒绝、转人工恢复（A11 L1269–1287）。

### （三）P1-3：T142 的竞争方在同一进程内——属实

A10 代码 T142（L7711–7753）：

- L7727–7734：`hook142()` 在 `_restore_config_after_check_hook` 里直接调 `store142._mutex_acquire(timeout=0.5)`；钩子在父进程内执行，竞争方与配置恢复方是同一进程、同一 `DiskClaimStore` 对象。文件通篇无 T142 的 `multiprocessing` 调用（`multiprocessing.get_context("fork")` 只出现在 T69/T89/T127–T136/T139 的工作函数里）。

核实结论：**属实。** T142 能证明第二次获取无法进入当前互斥区，但不能单独作为跨进程临界区验收证据。A11 新增 T144（真实独立子进程，见第四节），T142 本体保留（同一进程协作竞争仍是有效证据，与 T144 互补）。

### （四）新增资源获取边界：`acquire_lock()` 写/fsync 失败留残留锁——属实

A10 代码 `DiskClaimStore.acquire_lock()`（L2350–2394）：

- L2383–2394：`os.open(self.lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)` 成功后，`try:` 内 `os.write(fd, json.dumps(owner, sort_keys=True).encode("utf-8"))`（L2390）→ `os.fsync(fd)`（L2391）→ `finally: os.close(fd)`（L2392–2393）。**只有 finally，没有 except。** `os.write()` 或 `os.fsync()` 抛 `OSError` 时，异常直接穿出 `acquire_lock()`，空锁文件或部分写入的锁文件留在原地，无任何清理、无身份核对、无人工恢复报告。

残留的后续影响（已核实，`_lock_status()` A10 L2316 起）：空文件在宽限期内判 `"live"`（创建中）、过期后判 `"empty-stale"` 可接管；部分写入内容无法解析，判 `"unparseable"`、须人工恢复——即一次写失败可能把后续认领也堵住。A11 已改：写/fsync 包进 `try/except OSError`，失败调 `_cleanup_residual_lock()` 身份核实后清理（A11 L2440–2523）。

### （五）附带发现：`_mutex_acquire()` 是同一形状——只记录、不改代码

核实中发现：`DiskClaimStore._mutex_acquire()`（A10 L2247 起，写/fsync 在 L2290–2295；A11 L2304 起，写/fsync 在 L2348–2353）写互斥锁文件处是同一形状——`os.write()` → `os.fsync()` 只有 `finally` 关 fd、无 `except`。写失败同样留残留互斥锁文件；下一次 `_mutex_acquire()` 读到无法解析的互斥锁文件时，`stale` 与 `dead` 均为 False，会自旋至超时拒绝，残留须人工清理。

处理：**本轮按任务范围只修 `acquire_lock()`，该处未动。** 已在模拟代码文件头、修正方案第十一节第 2 项与本报告第七节如实记录，留待 GT 另行任务或 B 阶段处理；不得把“已修 acquire_lock”说成“全部写路径已闭环”。

## 第二节 修法总览（A10 → A11，共 4 项 P1 补充）

1. **P1-1（初始化异常覆盖不完整）：** `run_stage_e()` 初始化段 S1 except 由 `StageRefused` 扩大为所有普通 `Exception`（A11 L1651–1663）；`BaseException`（`KeyboardInterrupt` / `SystemExit`）不捕获、不改写；其余 S1 处理不变（记 `acquired-init-failed`、受限收尾、保留原始异常并原样穿出）。`start_renewal()` 注入 `fail_start_renewal_runtime`（A11 L2850），模拟 `Thread.start()` 抛 `RuntimeError`。新增 T143。
2. **P1-2（互斥锁释放失败没有检查）：** `_restore_config()` 的 finally 检查 `_mutex_release()` 返回值（A11 L1269–1287）：False 即记 `config_mutex_release_failed`；写操作本身已成功时以 `StageRefused("恢复配置互斥锁释放失败：互斥保护未干净结束，须人工恢复")` 拒绝；写操作本身已失败时释放失败只记标志供审计，主异常仍为写失败。`__init__` 新增 `config_mutex_release_failed` 与注入标志 `fail_restore_mutex_release`（A11 L1130–1136）。新增 T145。
3. **P1-3（T142 竞争测试缺少独立进程）：** 新增 T144（真实独立子进程 `_a11_mutex_contender_worker`，A11 L8298–8316）：父进程钩子阻塞等子进程完成一次获取尝试，子进程 `_mutex_acquire(timeout=0.5)` 必须超时拒绝；父进程写操作正常完成 1 次。T142 本体保留。
4. **新增资源获取边界（`acquire_lock()` 残留锁）：** 写/fsync 包进 `try/except OSError`（A11 L2440–2477）；新增 `_cleanup_residual_lock()`（A11 L2479–2523）：只允许 inode 一致 + 内容身份确认（空且未写入、或内容可解析且归属本进程本次运行）时删除残留锁；否则保留现场并报告人工恢复；绝不删他人锁。注入 `fail_lock_write_mode`（三档）与 `_acquire_residual_hook`（A11 L2205–2211）。新增 T146（四子情形）。

## 第三节 保留项（GT 第九轮已裁定 / 任务书要求）

- **T01–T142 全部保留。** difflib 比对：A11 对 A10 的全部改动只落在第一节（五）所述补丁区域与新增测试；T01–T142 的 305 处 `check()` 调用行在 A11 中全部存在、逐行未变、顺序未变（第 306 项 T13 在 `main()` 里核对输出全文，不以 `check()` 调用行出现，两遍输出均含 `T13 PASS`）；新增 11 处 `check()` 调用行（T143–T146）。
- **T102/T113 新断言保留，不再回退。** GT 第八轮已正式裁定两处改写合理，第九轮再次确认保留。A11 的 S1 捕获扩大不影响两处：两处在 `finally` 前 error 已非空（T102 为 E 阶段 fencing 拒绝；T113 为收尾失锁），模拟结果两处均为 PASS。
- **T137 三重回滚边界继续如实披露**（水位 `.bak` 三重回滚：锚点不可写即拒绝、历史文件无半推进；T138 同场景锚点不可写断言保留）。
- **Windows 五项待定事项全部保留**（见第七节证据边界）。
- **Linux flock 不得冒充 Windows 命名互斥锁验收。** 本轮互斥锁模拟仍在 Linux flock 上；Windows 命名互斥锁须另行实测验收。
- **首次 S23 FAIL 永久保留**（2026-12-01 14:35，登录 HTTP 200 但 `run_s23_once.py` L162 `login["token"]` 报 KeyError: 'token'；GT 裁定不允许重跑；根因：token 在 HttpOnly session Cookie，脚本 Cookie 名写错且丢响应头）。A9/A10 原始证据不得覆盖、删除或修改。

## 第四节 新增测试 T143–T146（针对真实问题，不凑数）

| 测试 | 针对问题 | 手法 | 关键断言（均通过） |
|---|---|---|---|
| T143 | P1-1：初始化 RuntimeError 未覆盖 | `fail_start_renewal_runtime` 注入：`start_renewal()` 在构造 `LeaseRenewer` 后、调 `start()` 前抛 `RuntimeError` | 异常类型与消息原样保留（`"can't start new thread"`）；状态 `acquired-init-failed`；写操作 0 次、skipped 为真；teardown_log `["停实例", "正式库对账"]`；锁已释放；捕获到的不是 `RuntimeError` 即记“原始异常被改写”失败 |
| T144 | P1-3：T142 缺少独立进程 | 真实独立子进程（fork）：父进程钩子置事件后阻塞等子进程队列回执；子进程在临界区内 `_mutex_acquire(timeout=0.5)` | 子进程回执为 `("refused", …)`；父进程写操作 1 次、配置 ORIGINAL、结果 `"e-executed"`、锁已释放；`go_event` 15 秒未到子进程报 `("no-go", …)` 返回 |
| T145 | P1-2：释放失败未检查 | `fail_restore_mutex_release` 注入：模拟 `_mutex_release()` 返回 False（不实际调，互斥锁文件仍在） | 拒绝消息含“互斥锁释放失败”与“人工恢复”；`config_mutex_release_failed` 为真；写操作本身已完成 1 次、配置 ORIGINAL；互斥锁文件仍在；认领锁已释放 |
| T146 | 资源获取边界：残留锁清理 | `fail_lock_write_mode` 三档注入 + 清理前钩子模拟他进程替换 | (a) 写前失败：空残留已清理、锁不存在、消息含“已清理”；(b) 部分写入：截断内容无法解析、残留保留、锁仍在、消息含“人工恢复”；(c) fsync 失败：内容完整且归属本进程、已清理、锁不存在、消息含“已清理”；(d) 清理前钩子 unlink 并重建他人锁（inode 已变）：不删、他人锁完好、消息含“人工恢复” |

## 第五节 模拟运行结果

- 第一遍：146/146 通过，退出码 0（输出头时间 2026-12-02 16:44:32 CST，Python 3.12.3）。
- 第二遍：146/146 通过，退出码 0（输出头时间 2026-12-02 16:48:22 CST）。
- 两跑一致性：归一化后（时间戳、进程号、`renew_nonce`、竞争胜者身份替换为占位符）两份输出完全相同；原始逐行 diff 共 18 行（10 行时变内容 + diff 标记行），均为时变内容（输出头时间、T114/T132 锁字典内嵌时间戳与 PID/nonce、T128 竞争胜者 PID、T133 胜者 RACE-0 vs RACE-3，均为“恰 1 获胜”的合法结果）。
- 假 token 命中：0（两遍输出全文均不含 `SESSION-TEST-PLACEHOLDER` 原文；T13 通过）。
- T143–T146 全部通过（见第四节）；验证跑后 ps 复核无残留进程。

## 第六节 代码与注释一致性核对表

逐项核对模拟代码与修正方案、报告三方表述一致（核对人：MUSE，2026-12-02）：

| 核对项 | 代码位置（A11） | 方案/报告表述 | 一致 |
|---|---|---|---|
| S1 捕获扩大为 `Exception`，`BaseException` 不捕，原异常保留 | `run_stage_e` L1651–1663 | 报告第一节（一）、方案第二节 | 是 |
| `start_renewal` 注入在构造后、`start()` 前抛 `RuntimeError`，线程未启动 | `start_renewal` L2850；`DiskClaimStore.__init__` L2205 | 报告第一节（一）、方案第二节 | 是 |
| `_restore_config` finally 检查释放返回值；False 记标志并拒绝 | `_restore_config` L1269–1287；`__init__` L1130–1136 | 报告第一节（二）、方案第三节 | 是 |
| 写操作已失败时释放失败只记标志、不掩盖主异常 | `_restore_config` L1281–1287 注释 | 报告第一节（二）、方案第三节 | 是 |
| T144 子进程竞争方真实独立进程，父进程钩子阻塞等回执 | `_a11_mutex_contender_worker` L8298–8316；T144 L7929–7980 | 报告第一节（三）、方案第四节 | 是 |
| 残留锁清理：inode 一致 + 内容身份确认才删，否则保留 | `_cleanup_residual_lock` L2479–2523；`acquire_lock` L2440–2477 | 报告第一节（四）、方案第五节 | 是 |
| 写失败不重试（重试只针对锁被占用路径） | `acquire_lock` L2440–2477（拒绝直接穿出） | 方案第五节 | 是 |
| `_mutex_acquire()` 同形残留只记录、不改代码 | 文件头 L44；未改写/fsync 块 `L2348–2353` | 报告第一节（五）、方案第十一节 | 是 |
| T102/T113 断言未变；S1 扩大不影响两处（finally 前 error 已非空） | T102、T113 `check()` 行逐行未变 | 报告第三节、方案第八节 | 是 |
| 新增钩子/注入标志仅测试用，真实脚本里不存在 | `_acquire_residual_hook` L2211、`fail_lock_write_mode` L2210、`fail_restore_mutex_release` L1136、`fail_start_renewal_runtime` L2205 | 报告第四节、方案第七节 | 是 |
| 输出头标题与范围声明为 A11/146 | `main()` L8318 起、范围声明 | 报告第五节 | 是 |

## 第七节 证据边界（模拟能证明什么、不能证明什么）

- **模拟证明的是模拟逻辑，不能升级为真实脚本安全验收通过。** 146/146 是 `MockScriptRun`（模拟）通过，不是真实修改后的 `run_s23_once.py` / `app.py` 通过。B/C/D/E 继续冻结，须另行批准。
- **模拟密钥均由固定测试种子派生，不是真实批准密钥。** 审批签名、信任根、D 标记、E 审批均为测试固件；真实批准密钥须另行登记核对。
- **PROTECTED_DIR 与 EXPECTED_DIGEST 仍是待部署确认的参数。** 模拟内为固定测试值；真实部署值须现场确认。
- **`/api/overview` 真实响应字段仍待确认。** D 阶段实测时以真实 overview 字段核对，不得用占位字段代核。
- **Windows 五项待定事项仍待实施验收：** (1) 命名互斥锁替代 Linux flock 的真实验收；(2) ACL/Owner 现场核对（164 对象清单）；(3) Event Log 来源注册；(4) 服务账户创建与权限（交互式设密）；(5) 正式库 `.bak` 回滚边界依赖锚点 ACL 的现场核实。
- **flock 只在 Linux 模拟环境可用。** Windows 下须用命名互斥锁重做验收，本模拟不冒充。
- **身份核验删除只约束协作进程。** 非协作进程直接改目录/锁文件仍须 ACL 防护；模拟内的“偷锁”夹具模拟的是有写权限的攻击者/另一进程，不是无权限者。
- **T133 多进程竞争胜者身份是非确定性的。** 两遍胜者不同（S23-RUN-RACE-0 / S23-RUN-RACE-3），断言只要求“恰 1 获胜”，不绑定胜者身份。
- **T128/T114/T132 的锁字典内嵌时间戳、PID、`renew_nonce` 是非确定性的。** 两遍归一化后逐行一致；断言只要求“恰 1 获胜”与锁一致，不绑定具体值。
- **GT 第九轮四项 P1 主张全部属实。** 本轮无路径纠正项；第一节（五）的 `_mutex_acquire()` 同形残留是核实中的附带发现，只记录、未改代码。

## 第八节 交付物与 SHA-256（本轮）

| # | 文件 | 字节数 | SHA-256 |
|---|---|---|---|
| 1 | `S23-stageA11-技术调查报告-修订版.md`（本文件） | 见 SHA-256 清单文件 | 见 SHA-256 清单文件 |
| 2 | `s23_stageA11_simulation.py` | 434482 | `4093ce830338735492483703074c5208a868fd431f48a4fc965a9593c3cc824b` |
| 3 | `模拟运行输出-修订版-2026-12-02.txt` | 35580 | `4ba448dc4ad935cca5e656a50db9314961473a6ef5916cd502c7e6e0a2d64344` |
| 4 | `S23-stageA11-最小修正方案-修订版.md` | 17347 | `9899ef4f4f4f6bc77b18f733d5c0a639b788f5baa893452a8c697f9ba98e6147` |
| 5 | `SHA-256清单-A11-2026-12-02.txt` | 以清单文件自身为准（清单不自含） | 清单不记录自身哈希；定稿版 SHA-256 见交接记录，收到后可直接对本文件复算核对 |
| 6 | `S23-stageA11-A10到A11修订Diff.md` | 10075 | `0173801a64b24a1d0d89c9f7cfcbcba205b96e0d86b80f512aacac38abebd762` |

说明：本报告自身的最终字节数与 SHA-256 见 SHA-256 清单文件——文件无法自含自身定稿哈希，本报告一行不填数值（A9 已废止“填入前一版实测值”的做法，该值是填入前版本的值、不是定稿值，不得引用）。模拟代码 SHA-256 由 MUSE 两次独立复算一致（补丁后与模拟运行后各一次，均为 `4093ce83…`）；输出文件 SHA-256 由 MUSE 对目录内第一验证跑输出实测（35,580 字节，见第五节）。

A10 六份原始证据复算未改动：报告 `0f6500a5…`、模拟 `cbff4b1e…`、输出 `7356c3a8…`、方案 `b57548f0…`、Diff `94d5001b…`、清单 `d46ab433…`（完整值见 `SHA-256清单-A10-2026-12-02.txt`）。A10 目录 `S23-stageA10/` 内无任何文件被改动。

## 第九节 未做的事

- 未改真实项目文件；未启动任何服务；未连正式数据库；未执行 WAL/备份/恢复。
- 未发 GT、未上传 GitHub（父代理接手）。
- 未动 A2–A10 任何原始证据；未动调度中心 Issue；未改台账。
- 未验证 Windows 命名互斥锁、未做现场 ACL 核对、未做真实脚本验收（B/C/D/E 冻结）。
