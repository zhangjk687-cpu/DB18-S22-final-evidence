# S23 A8 技术调查报告（修订版）

修订依据：GT 第六轮 A7 独立审查（2026-12-02 13:34 到达，思考 1m 31s，A7 暂缓签署；六份交付物通过、102/102 接受、锁覆盖 E 操作的设计方向认可，但四项 P0 控制流缺陷与两项 P1 未通过/待完成，不批准 B；A8 交 GT 第七轮独立审查）。
本次为 A8 修订，只做技术方案、模拟代码和纯模拟测试，不改任何实际项目文件、不启动服务、不连正式数据库、不重跑 S23、不执行 WAL/备份/恢复。B/C/D/E 继续冻结，首次 S23 FAIL 永久保留，A2–A7 全部原始证据不得改动。

## 事实分层声明（本报告的证据纪律）

- **已核实**：对照 A7 模拟代码（`s23_stageA7_simulation.py`，286,610 字节，5,610 行）与 A7 修正方案（`S23-stageA7-最小修正方案-修订版.md`，103,411 字节）及 A8 模拟代码（`s23_stageA8_simulation.py`，335,583 字节，6,556 行）与 A8 修正方案逐行核对的结果，行号以各文件原文为准（见第一节、第三节）。六项主张全部由 MUSE 亲自复核，不只信 GT 的说法；其中控制流五种路径为本次 GT 明确要求先检查的部分，放在第一节最前。
- **模拟证明**：A8 模拟（`s23_stageA8_simulation.py`，335,583 字节，6,556 行）122/122 通过、退出码 0，四遍有效跑逐行一致（见第三节第六项与第七节），证明的是模拟逻辑。
- **未验证**：真实批准人密钥注册、公钥信任根防篡改、并发审批认领、撤销记录真实持久化、真实脚本 Ed25519 落地、argparse 真实执行、finally 真实执行顺序、锁覆盖真实 E 操作全程、续租线程真实调用、接管 fencing 真实执行、互斥锁真实部署、水位历史链真实部署、overview 真实响应字段，均未验证（见第三节第六项、第八节对照表与修正方案第十节）。
- **测试密钥**：本模拟的全部密钥（凯哥/GT 测试密钥、攻击者测试密钥、轮换测试密钥）均由固定测试种子派生，只为让模拟能真实伪造、真实拒绝，绝不是凯哥和 GT 的真实批准密钥。

### 快照文件清单（MUSE 独立复算，与 manifest 一致）

| 文件 | 字节 | SHA-256 |
|---|---|---|
| `S23-stageA2/app.py`（快照） | 15,222 | `f8d8065c66d428e3783a60746f9da276dfa390bae3b75895cc93938928dfa776` |
| `S23-stageA2/run_s23_once.py`（快照） | 8,276 | `59be34516366da0ba0839e78cc75f6212294f9596a27c85b3131aba1927565d6` |
| `S23-stageA2/manifest.csv` | 533 | `58e98fd762c98ff72362b0c8ee89e610f24fd1b039d33952820bbb56b5d37ac6` |

## 一、控制流检查结论（GT 第六轮明确要求，先检查控制流，再增加测试）

检查方法：逐行读 A7 模拟 `run_stage_e()`（`s23_stageA7_simulation.py` L1259–1362）与 A8 模拟 `run_stage_e()`（`s23_stageA8_simulation.py` L1271–1433）原文，不凭印象；关键行号由 MUSE 亲自 grep 与逐行读码复核。先列 A7 在五种情况下的实际执行路径，再列 A8 改后路径，最后逐项核实 GT 六项主张。

### （一）A7 `run_stage_e()` 五种情况下的实际执行路径

A7 函数骨架（行号以 A7 文件原文为准）：

```python
# A7 run_stage_e()（L1259 起）
lock_acquired = False
fencing = None
renewer = None
if self.claim_store is not None:
    self.claim_store.acquire_lock(expected.run_id)      # L1304
    lock_acquired = True
    fencing = self._read_lock_fencing(expected.run_id)  # L1306
    renewer = self.claim_store.start_renewal(expected.run_id)  # L1308
try:                                                    # L1309（外层 try）
    try:                                                # L1310（内层 try）
        ...  # 水位 load（L1314）、门禁、认领、水位 advance（L1333）、E 操作
        if e_ops:
            for op in e_ops:
                self._run_e_phase(op, expected.run_id, fencing)
            ...
            return "e-executed"                        # L1342
        ...
        return "entered-but-not-executed"               # L1344
    except StageRefused:                                # L1345
        self._safe_teardown()                           # L1348
        raise
    else:                                               # L1350
        teardown_errors = self._safe_teardown()         # L1351
        ...
finally:                                                # L1355
    if renewer is not None:
        self.claim_store.stop_renewal(renewer)          # L1359
    if lock_acquired:
        self.claim_store.release_lock(expected.run_id, fencing)  # L1361
```

| # | 情形 | A7 实际执行路径 | 安全收尾是否执行 |
|---|---|---|---|
| 1 | 成功：5 步 E 操作全部成功（`return "e-executed"`，L1342）或入口到达（`return "entered-but-not-executed"`，L1344） | 内层 try 执行 `return` → `else` 不执行（Python 语义：try 内 return 即跳过 else）→ `finally`（L1355）停续租、释放锁 | **不执行**。成功路径永不进 `_safe_teardown()` |
| 2 | `StageRefused`（门禁、认领、水位、E 操作任一步拒绝） | `except StageRefused`（L1345）→ `_safe_teardown()`（L1348）→ `raise` 原异常 → `finally` 释放 | 执行 |
| 3 | 普通异常（如 `RuntimeError`，非 `StageRefused`） | `except` 只捕 `StageRefused`，普通异常不被捕获 → 直接穿出内层 try；异常时 `else` 也不执行 → 无收尾 → `finally` 只停续租、释放锁，原异常上抛 | **不执行** |
| 4 | 初始化失败：取锁成功后读 fencing（L1306）或启动续租（L1308）失败 | `acquire_lock`（L1304）→ `_read_lock_fencing`（L1306）→ `start_renewal`（L1308）全在外层 try（L1309）**之前**；任一步抛异常 → 外层 `finally`（L1355）不执行 → 锁没有经过统一释放流程；若取锁已成功（`lock_acquired = True`）而后步失败，锁遗留 | **无清理路径** |
| 5 | 续租线程未退出 | `finally`（L1355）只调 `stop_renewal()`（L1359）；A7 `stop_renewal()`（L2118–2125）只有 `renewer.stop()` + `renewer.join(timeout=10)`，无返回值、无 `is_alive()` 检查、无线程异常检查；join 超时返回后仍执行 `release_lock`（L1361）。`LeaseRenewer.run()`（A7 L2287–2294）只捕 `StageRefused`，其他异常丢到线程未处理异常打印里，主线程看不到 | 收尾与释放照常执行，**不确认线程真正退出** |

结论先行：**五种路径中，三种有缺口（成功路径、普通异常、初始化失败），一种有隐患（续租线程未退出）**。A7 虽然把锁覆盖了 E 操作，却没有把成功收尾真正纳入执行路径——GT 第六轮 P0-1 的判断属实（见下逐项核实）。

### （二）A8 改后五种路径（对照 A8 代码行号）

A8 `run_stage_e()`（L1271–1433）重写为显式结果变量结构：

```python
# A8 run_stage_e()（L1271 起）
result = None                                            # L1336
error = None                                             # L1337
teardown_errors = []
lock_acquired = False
fencing = None
renewer = None
renewer_started = False
renewer_alive = False
renewer_error = None
try:                                                     # L1345（外层 try）
    # ---- 资源获取（外层 try 内；任一步失败都走统一 finally）----
    if self.claim_store is not None:
        self.claim_store.acquire_lock(expected.run_id)   # L1348
        lock_acquired = True
        fencing = self._read_lock_fencing(expected.run_id)  # L1350
        renewer = self.claim_store.start_renewal(expected.run_id)  # L1351
        renewer_started = True
        self.last_renewer = renewer
    # ---- 执行阶段（不用 return；结果与异常记入变量）----
    try:                                                 # L1355（内层 try）
        ...  # 水位历史链 load（L1358–1359）、门禁、认领、水位 advance（L1380–1381）、E 操作
        if e_ops:
            for op in e_ops:
                self._run_e_phase(op, expected.run_id, fencing)
            ...
            result = "e-executed"                       # L1392
        else:
            ...
            result = "entered-but-not-executed"         # L1395
    except StageRefused as exc:                          # L1396
        error = exc
    except Exception as exc:                             # L1398
        error = exc
    # ---- 安全收尾：成功与失败路径都执行，不用 else、不用 return 绕过 ----
    teardown_errors = self._safe_teardown()              # L1402
    if teardown_errors and error is None:                # L1403–1405
        error = StageRefused("E 安全收尾失败：%s" % ...)
finally:                                                 # L1406
    if renewer is not None and renewer_started:
        renewer_alive, renewer_error = self.claim_store.stop_renewal(
            renewer)                                     # L1410
    if renewer_error is not None and error is None:      # L1412
        error = StageRefused("续租线程异常：%r" % (renewer_error,))
    if lock_acquired:
        if renewer_alive:                                # L1414–1422
            self.lock_left_unreleased = True
            if error is None:
                error = StageRefused("续租线程未退出：锁未释放，须人工恢复")
        else:
            released = self.claim_store.release_lock(
                expected.run_id, fencing)                # L1424
            if not released:                             # L1430
                self.lock_release_failed = True
if error is not None:                                    # L1431
    raise error
return result                                            # L1433
```

| # | 情形 | A8 改后执行路径 |
|---|---|---|
| 1 | 成功 | 执行阶段不用 `return`，结果记入 `result`（L1392/L1395）；`_safe_teardown()` 在执行阶段之后无条件执行一次（L1402）；收尾无错则 `finally` 后返回 `result`（L1433） |
| 2 | `StageRefused` | 内层 `except StageRefused`（L1396）记入 `error` → 无条件收尾（L1402）→ `finally` → 按 `error` 抛原异常（L1431） |
| 3 | 普通异常 | 内层 `except Exception`（L1398）同样记入 `error`，不静默、不绕过 → 同样收尾（L1402）→ 抛原异常（L1431），异常类型保留 |
| 4 | 初始化失败 | 取锁→读 fencing→启动续租全在外层 try（L1345）内（L1348–1352），任一步失败都走统一 `finally`（L1406）：停续租（若已启动）、释放锁（若已取得） |
| 5 | 续租线程未退出 | `finally` 里 `stop_renewal()` 返回 `(alive, error)`（L1410）；线程仍存活（`renewer_alive` 为真）时不释放锁、不报告成功，置 `lock_left_unreleased = True` 并以“续租线程未退出”拒绝（L1414–1422），锁留待人工恢复；线程内异常由主线程检查上报（L1412） |

### （三）GT 六项主张逐项核实（对照 A7 代码与方案原文）

结论先行：**六项主张均属实**（P1-1 含水位与意向两个子项，见下）。核对方法：逐项读 A7 修正方案与 A7 模拟代码原文，不凭印象；关键行号由 MUSE 亲自 grep 与逐行读码复核。

#### P0-1——成功路径没有执行安全收尾：属实

证据（A7 代码原文，见上（一））：

1. 内层 try 内 `return "e-executed"`（L1342）与 `return "entered-but-not-executed"`（L1344）直接返回；按 Python `try/except/else` 语义，try 内执行 `return` 即跳过 `else`，`else` 中的 `_safe_teardown()`（L1351）永不执行。
2. `except` 只捕 `StageRefused`（L1345）：普通异常（`RuntimeError` 等）不进收尾（见（一）第 3 行）。
3. A7 修正方案第六节 `run_stage_e()` 参考实现的 docstring 与注释声称“锁覆盖整个 E 操作……安全收尾都在锁内完成”，但代码顺序使成功路径绕过收尾——文字与代码不一致；T87（5 步全程持锁）只证明锁覆盖，未建模“收尾是否执行”——该缺口在 A7 模拟里也没暴露，由 A8 的 T103–T108 补齐。

**A8 修法**：显式 `result` / `error` 变量（L1336–1337）；执行阶段不用 `return`（结果赋值 L1392/L1395）；`except StageRefused`（L1396）+ `except Exception`（L1398）都记入 `error`；`_safe_teardown()` 在执行阶段之后无条件执行一次（L1402），不用 `else`；收尾失败且无原异常则以收尾失败拒绝（L1403–1405），有原异常则保留原异常、收尾失败记入 `teardown_errors` 上报；最后按 `error` 决定抛原异常（L1431）或返回 `result`（L1433）。证明：T103（成功后收尾三步执行、锁在收尾后释放）、T104（收尾先于释放）、T105（5 个位置逐个失败都观察到收尾）、T106（普通 `RuntimeError` 进收尾、原异常类型保留）、T107（收尾失败不能返回成功）、T108（收尾失败不掩盖原异常）。

#### P0-2——取锁后的初始化失败可能遗留锁：属实

证据（A7 代码原文，见上（一））：

1. 顺序是 `acquire_lock`（L1304）→ `_read_lock_fencing`（L1306）→ `start_renewal`（L1308）→ 外层 `try`（L1309）：三步全在 `try` 之前。
2. 取锁成功后读 fencing 失败，或续租线程启动失败，程序在进入 `try/finally` 之前退出，`finally`（L1355）的停续租、释放锁均不执行，锁没有经过统一释放流程。
3. A7 的 T87–T102 均从“取锁成功且初始化成功”的前提起步，未建模初始化失败路径——该缺口由 A8 的 T109–T110 补齐。

**A8 修法**：取锁、读 fencing、启动续租全部纳入同一个外层 `try/finally`（L1345，L1348–1352）；任一步失败都走统一 `finally`（L1406）清理；以 `lock_acquired` / `renewer_started` 显式标志区分锁是否真正取得、续租线程是否启动（L1339–1344），`finally` 里只对已取得的资源清理。证明：T109（取锁后读 fencing 失败：锁被统一 finally 释放、`lock_left_unreleased` 为假）、T110（取锁后续租线程启动失败：不得遗留活动锁）。

#### P0-3——续租线程停止后，没有确认线程真正退出：属实

证据（A7 代码原文）：

1. A7 `stop_renewal()`（L2118–2125）只有 `renewer.stop()` + `renewer.join(timeout=10)`，无返回值、无 `is_alive()` 检查、无线程异常检查；`join` 超时返回不代表线程已结束。
2. A7 `run_stage_e()` 的 `finally`（L1355–1361）在 `stop_renewal()`（L1359）后无条件执行 `release_lock`（L1361）：续租线程仍在写锁文件时，主线程已删锁，旧续租线程随后一次 `os.replace` 可能复活已释放的锁、或覆盖新持有者的锁。
3. A7 `LeaseRenewer.run()`（L2287–2294）只捕 `StageRefused`（L2292），其他异常（如磁盘 `OSError`）丢到线程未处理异常打印里，主线程看不到。

**A8 修法**：`stop_renewal()`（L2384）返回 `(alive, error)`——`alive` 为真表示 `join` 超时后线程仍存活，`error` 为续租线程内捕获的异常；`renewer` 为 `None` 时返回 `(False, None)`。`LeaseRenewer.run()`（L2557–2566）改捕 `BaseException`，任何异常（`StageRefused` 或其他如磁盘 `OSError`）都记入 `self.error`，由主线程检查上报。`run_stage_e()` 的 `finally`（L1406–1430）：先停续租线程并确认真正退出（L1410）、检查线程异常（L1412）、线程仍存活则不释放锁并标记 `lock_left_unreleased`（L1414–1422）、否则释放锁并复核 fencing（L1424–1430）。`start_renewal`（L2372）：`interval` 未给时用 `store.renew_interval`（测试可调小），再未给时用 `LEASE_SECONDS//3`（`LEASE_SECONDS = 120`，`RENEW_INTERVAL_DIVISOR = 3`，模拟 L1843/L1846；`LeaseRenewer.__init__` 回退逻辑见模拟 L2550）。证明：T111（续租线程内普通异常由主线程检查上报）、T112（续租线程卡在文件写入阶段：join 超时后线程仍存活，不得释放锁、不报告成功；钩子放开后线程退出，方可人工释放）、T113（释放前再次验证归属，见下）。

#### P0-4——续租原子替换与锁接管之间仍有竞态窗口：属实

证据（A7 代码原文）：

1. A7 `renew_lease()`（L2066）是读旧锁、核对 owner、写临时文件、`os.replace`、重读核对 `renew_nonce`；A7 `_takeover_lock()`（L1923）同样以 `os.replace` 换锁；两者之间无共享互斥机制。
2. 可能的交错：续租线程读旧锁、核对通过 → 接管进程判断旧锁过期且持有者死亡、替换旧锁生成新 fencing → 原续租线程继续执行 `os.replace`，覆盖接管进程的新锁。写后 nonce 检查只能事后发现，不能阻止覆盖。
3. A7 的 T93（8 进程接管恰 1 成功）只证明接管本身的串行化，未建模续租与接管同时发生——该缺口由 A8 的 T114–T116 补齐。

**A8 修法**：`DiskClaimStore` 新增互斥锁文件 `claim.lock.mutex`（`MUTEX_NAME`，模拟 L1848；`MUTEX_STALE_SECONDS = 10`，L1849；`STOP_TIMEOUT = 10`，L1850）。`_mutex_acquire(timeout=5.0)`（L1913）：O_EXCL 创建、nonce 令牌（`os.urandom(8).hex()`，L1921）、持有者已死且文件超 10 秒未变才删重建、超时报 `StageRefused`；`_mutex_release(token)`（L1960）：nonce + owner_pid 一致才删。续租与接管共用同一互斥锁：`renew_lease()`（L2311）与 `_takeover_lock()`（L2154）各自在屏障会合（测试用）后取互斥锁，整个“读锁→核对→写临时文件→`os.replace`→重读核对”临界区全程串行化；另有三个测试钩子（默认 `None`）：`_pre_replace_barrier`、`_renew_write_hook`、`_intent_cleanup_hook`（L1870–1872）。证明：T114（续租与接管在两个关键时刻同步屏障会合后竞争：恰一个获胜、锁文件始终一致、败者不覆盖胜者）、T115（旧持有者不得替换新持有者的锁）、T116（续租前后都验证 fencing）。

#### P1-1——水位历史链已经实现，但没有接入 E 主流程；意向文件清理仍有竞态：属实（两个子项）

**（水位）属实**。证据：

1. A7 `run_stage_e()` 内仍调旧类：`stored = self.watermark_store.load()`（A7 L1314）、`self.watermark_store.advance(now)`（A7 L1333）；`MockScriptRun.__init__` 根本没有 `watermark_history` 参数。
2. A7 修正方案明确写切换是 B 阶段落地步骤（S30），A7 报告第三节第三项亦已写明。T96–T101 只证明历史链独立功能，不能直接认定 E 主流程具备水位抗回滚能力。

**A8 修法（水位）**：`MockScriptRun.__init__` 新增 `watermark_history=None` 参数（L1057）；`run_stage_e()` 内优先接入 `WatermarkHistory`：执行前加载并全链验证历史与锚点（L1358–1359）、推进时同时验证两个链头（L1380–1381）；未提供时沿用旧 `WatermarkStore`（T01–T102 回归）。`WatermarkHistory.load()`（L3113）新增 `.bak` 交叉核对——`.bak` 链头比当前链头还新时拒绝（疑似历史与锚点同时回滚）；残留限制已注明：回滚目标恰好等于 `.bak` 状态时本检查不触发，须靠锚点目录 ACL 兜底。证明：T117（接入后 E 成功推进一个 seq、锚点与链头一致）、T118（历史文件回滚时 E 不执行、E 操作计数为零、审批未被认领）、T119（锚点回滚时 E 不执行）、T120（历史与锚点同时回滚到一致旧状态：两头核对通过，但 `.bak` 链头更新，`load()` 须拒绝、E 操作计数为零）。

**（意向）属实**。证据：A7 `_cleanup_stale_intent()`（L1894）读意向、判陈旧后直接 `os.unlink(intent_path)`（约 L1919），读删之间无身份核对：恢复进程 A 按旧读数删除意向路径时，可能删掉进程 B 刚新建的意向。

**A8 修法（意向）**：`_cleanup_stale_intent` 重写（公开版 L2142、内部版 L2092）：`_intent_fingerprint`（L2057，owner_pid / run_id / at / old_digest 四项）、`_read_intent`（L2065）、`_intent_is_stale`（L2073，A7 规则原样保留：超 30 秒或 owner 死亡为陈旧，解析失败残留须超 5 秒未变）；公开版取互斥锁后调内部版；内部版删前重读核对指纹、不符即放弃，删除经改名到唯一垃圾名再删垃圾名，绝不直接 unlink 意向路径本身。证明：T121（清理判断陈旧后、删除前另一进程新建意向：清理须核对身份后放弃，新意向完好；无干扰时陈旧意向正常删除）。

#### P1-2——Windows 真实环境实现尚未形成可验收方案：属实

证据：A7 只给 Windows 命名互斥锁部署设计、不在 Linux 模拟内伪造；`os.kill(pid, 0)` 只是模拟中的存活判定；Windows 实现二选一最终决定未定。

**A8 修法**：存活判定平台适配器——新增 `_platform_alive(pid)`（L1883，Linux 实现用 `os.kill(pid, 0)`，L1895），`_holder_alive`（L1876）改为唯一入口委托；全文件 `os.kill` 仅剩 1 处（`_platform_alive` 内，T122 核对）。Windows 正式实现：修正方案定为存活判定走 `OpenProcess`、执行互斥走命名互斥锁、进程异常退出时系统回收互斥锁（见修正方案第六节新增小节“Windows 正式环境锁机制设计”，方案 L1133 起；定稿版已由父代理复核，见第三节第四项第 24 条）。Linux 模拟结果不能冒充 Windows 实际验收。证明：T122（全文件仅一处进程探活调用，适配器行为正确：活进程真、死进程假、非法 pid 假）。

## 二、A6/A7 已确认事项的持续状态（A8 未改动的部分，仍有效）

- 根因双 bug（`run_s23_once.py` L162 误读 `login["token"]`、L65 Cookie 名 `session_token` 错误、L66–74 全程不读响应头）仍以快照为准，A8 未改动，见 A5 报告第一节。
- A6 的五项修复（P0-1 公钥信任根、P0-2 审批原子认领、P1-1 撤销清单、P1-2 时间水位、P1-3 run_id 分支）全部保留；A7 的三项修复（P0-1 锁覆盖整个 E 操作、P0-2 租约续租与接管 fencing、P1 时间水位追加式历史链）全部保留，模拟 T01–T102 全部保留并通过（见第七节）；本轮无夹具改动（A7 的 T75 夹具修正已保留在 A8 代码中，不再重复改动）。
- 阶段门 A/B/C/D/E 设计不变（见第四节）；B/C/D/E 继续冻结，首次 S23 FAIL 永久保留。
- 快照文件与原件值不变（见第五节）。

## 三、GT 第六轮审查六项修复的逐项落实

### 第一项（P0-1）——E 安全收尾控制流重构：显式结果变量 + 无条件收尾 + 收尾失败不伪装成功

修法（模拟 `s23_stageA8_simulation.py` 的 `run_stage_e` / `_safe_teardown`，修正方案第六节新增“E 安全收尾控制流重构”小节）：

- **新结构**：`result` / `error` 显式变量（L1336–1337）→ 外层 try（L1345）内取锁、读 fencing、启动续租（L1348–1352）→ 执行阶段内层 try（L1355）：门禁、认领、水位推进、全部五步 E 操作（每步前复核 fencing），结果记入 `result`（L1392/L1395），不用 `return` → `except StageRefused`（L1396）与 `except Exception`（L1398）都记入 `error` → `_safe_teardown()` 在执行阶段之后无条件执行一次（L1402）→ 收尾失败且无原异常则以收尾失败拒绝（L1403–1405），有原异常则保留原异常 → `finally`（L1406）统一资源清理 → 最后按 `error` 决定抛原异常（L1431）或返回 `result`（L1433）。
- **收尾不掩盖原异常**：`_safe_teardown()`（L1255）三步各记失败清单、不中断其余步骤；失败路径抛原异常，成功路径收尾失败才抛收尾错误。
- **锁必须一直保持到收尾完成**：释放锁是 `finally` 里的最后一步（先停续租线程并确认退出，再释放），收尾在释放之前（T104 证明顺序）。

证明：T103（成功路径收尾三步执行、锁在收尾后释放）、T104（收尾先于释放）、T105（5 个位置逐个失败都观察到收尾、锁每次都释放）、T106（普通 `RuntimeError` 进收尾、原异常类型保留）、T107（收尾失败不能返回成功）、T108（收尾失败不掩盖原异常）。

### 第二项（P0-2）——取锁与初始化统一资源管理：三步全在外层 try 内

修法（模拟 `run_stage_e` 外层 try，修正方案第六节新增“取锁与初始化统一资源管理”小节）：

- **新顺序**：取锁（L1348）→ 读 fencing（L1350）→ 启动续租（L1351）全部纳入同一个外层 `try/finally`（L1345/L1406）；任一步失败都走统一 `finally` 清理，不遗留活动锁。
- **显式区分**：`lock_acquired` / `renewer_started` 标志（L1339–1344）区分锁是否真正取得、续租线程是否启动；`finally` 里只清理已取得的资源（已取锁才释放、已启动才停续租）；`renewer` 为 `None` 时 `stop_renewal` 返回 `(False, None)`，不做任何事。

证明：T109（取锁后读 fencing 失败：锁被统一 finally 释放、`lock_left_unreleased` 为假）、T110（取锁后续租线程启动失败：不得遗留活动锁）。

### 第三项（P0-3）——续租线程退出确认与线程异常上报：stop_renewal 返回 (alive, error)

修法（模拟 `DiskClaimStore.stop_renewal` / `LeaseRenewer.run` / `run_stage_e` 的 `finally`，修正方案第六节新增“续租线程退出确认”小节）：

- **`stop_renewal()`（L2384）**：返回 `(alive, error)`——`alive` 为真表示 `join(timeout=10)`（`STOP_TIMEOUT`，L1850；测试可调小）后线程仍存活，`error` 为续租线程内捕获的异常；`renewer` 为 `None` 时返回 `(False, None)`。
- **`LeaseRenewer.run()`（L2557–2566）**：改捕 `BaseException`，任何异常（`StageRefused` 或其他如磁盘 `OSError`）都记入 `self.error`，由主线程检查上报；线程本身不再把异常丢到 threading 的未处理异常打印里。
- **`finally`（L1406–1430）**：停续租线程并确认真正退出（L1410）→ 检查线程异常（L1412，无原异常时以“续租线程异常”拒绝）→ 线程仍存活则不释放锁并标记 `lock_left_unreleased`（L1414–1422，锁留待人工恢复）→ 否则释放锁并复核 fencing（L1424–1430，释放失败只记 `lock_release_failed`、不改写执行结果，见第六节第 15 项设计取舍）。
- **`start_renewal`（L2372）**：`interval` 未给时用 `store.renew_interval`（测试可调小），再未给时用 `LEASE_SECONDS//3`。

证明：T111（续租写盘报 `OSError`：主线程以“续租线程异常”拒绝，不报成功，锁释放）、T112（续租线程卡在文件写入阶段：join 超时后线程仍存活，不得释放锁、不报告成功；钩子放开后线程退出，方可人工释放）、T113（收尾期间锁被他人换走：释放不动别人的锁并记录；E 本身已成功，仍报告成功，但 `lock_release_failed` 为真、他人锁文件完好）。

### 第四项（P0-4）——续租与接管共用原子互斥锁：临界区全程串行化

修法（模拟 `DiskClaimStore` 新增互斥锁 + `_takeover_lock` / `renew_lease` 重写，修正方案第六节新增“续租与接管共用原子互斥锁”小节）：

- **互斥锁**：`claim.lock.mutex`（`MUTEX_NAME`，L1848），O_EXCL 创建、nonce 令牌（`os.urandom(8).hex()`，L1921）；持有者已死且文件超 `MUTEX_STALE_SECONDS = 10` 秒未变才删重建（崩溃恢复），否则自旋等待至超时（`timeout=5.0`）即报 `StageRefused`，不无限等；`_mutex_release(token)`（L1960）仅当 nonce 与 owner_pid 一致才删。
- **续租**：`renew_lease()`（L2311）顺序固定——屏障会合（测试用）→ 取互斥锁 → 读锁核对 owner → 写临时文件 → `_renew_write_hook`（测试用）→ `os.replace` → 重读核对 `renew_nonce` + fencing + owner/run_id → `finally` 释放互斥锁；写盘 `OSError` 仍按旧契约报 `StageRefused`。
- **接管**：`_takeover_lock()`（L2154）顺序固定——屏障会合（测试用）→ 取互斥锁 → 互斥锁内清理陈旧意向（内部版，不重入）→ O_EXCL 建意向 → 二次确认摘要与状态（锁内容须仍是接管前读到的那一份）→ 写临时文件 → `os.replace` → 写后重读核对 → `finally` 释放互斥锁 + 身份核对后删意向（只删本进程创建的那一份：重读意向、指纹须与本进程建意向时的 `own_fp` 一致，否则不动）。新 fencing = 旧值 + 1。
- **三个测试钩子**（默认 `None`，仅测试用）：`_pre_replace_barrier`（续租/接管进入临界区前等待的同步屏障）、`_renew_write_hook`（续租写临时文件后、`os.replace` 前调用）、`_intent_cleanup_hook`（意向清理删前重读前调用，用于模拟另一进程新建意向）。
- **续租前后都验证 fencing**：替换前核对 owner/fencing，替换后重读核对 `renew_nonce` + fencing；旧持有者不得替换新持有者的锁。

证明：T114（续租与接管在两个关键时刻同步屏障会合后竞争：恰一个获胜、锁文件始终一致、败者不覆盖胜者）、T115（锁已被接管换新后，旧 run_id 调 `renew_lease` 须拒绝、锁不变）、T116（两次续租后 fencing 不变、每步前复核通过、租约延长）。

### 第五项（P1-1）——水位历史链接入 E 主流程 + .bak 交叉核对

修法（模拟 `MockScriptRun.__init__` / `run_stage_e` 水位调用点 / `WatermarkHistory.load`，修正方案第六节新增“水位历史链接入 E 主流程”小节）：

- **接入点**：`MockScriptRun.__init__` 新增 `watermark_history=None` 参数（L1057）；`run_stage_e()` 内优先用 `WatermarkHistory`：执行前加载并全链验证历史与锚点（L1358–1359）、推进时同时验证两个链头（L1380–1381）；未提供时沿用旧 `WatermarkStore`（T01–T102 回归）。真实脚本的调用点切换仍是 B 阶段落地步骤，须 C 阶段静态检查核对（S30 已修订）。
- **`.bak` 交叉核对**：`WatermarkHistory.load()`（L3113）新增——`.bak` 是上一次推进前的历史副本，其链头正常比当前链头恰好老一个 seq；若 `.bak` 链头比当前链头还新，说明历史与锚点被同时回滚到了更早的一致状态（两头核对已通过），拒绝，不静默接受回滚。残留限制：回滚目标恰好等于 `.bak` 状态时本检查不触发，须靠锚点目录 ACL 兜底。
- **旧类保留**：旧 `WatermarkStore` 类保留不动（T81–T84 回归用）；`WatermarkHistory.advance`（L3152）与 `recover`（L3181）与 A7 一致。

证明：T117（接入后 E 成功推进一个 seq、锚点与链头一致、事后 `load()` 全链通过）、T118（删最新一条历史记录：`load()` 拒绝、E 操作计数为零、审批未被认领）、T119（删最新一条锚点行：`load()` 拒绝、E 操作计数为零、审批未被认领）、T120（历史与锚点同时回滚到一致旧状态：两头核对通过，但 `.bak` 链头更新，`load()` 须拒绝、E 操作计数为零）。

### 第六项（P1-1）——意向文件身份核验与原子接管：删前重读核对 + 垃圾名删除

修法（模拟 `DiskClaimStore._cleanup_stale_intent` / `_intent_fingerprint` / `_read_intent` / `_intent_is_stale`，修正方案第六节新增“意向文件身份核验”小节）：

- **指纹四项**：`_intent_fingerprint`（L2057）：owner_pid / run_id / at / old_digest。
- **陈旧规则原样保留**（`_intent_is_stale`，L2073）：超 30 秒或 owner 死亡为陈旧，解析失败残留须超 5 秒未变。
- **公开版**（L2142）：取互斥锁后调内部版；取锁失败即返回（不清理、不报错——清理是尽力而为的善后，不是门禁）。
- **内部版**（L2092）：读意向 → 判陈旧 → 测试钩子 `_intent_cleanup_hook`（仅测试用）→ 删前重读核对指纹、不符即已有他人新建、放弃 → 改名到唯一垃圾名再删垃圾名，绝不直接 unlink 意向路径本身。

证明：T121（清理判断陈旧后、删除前另一进程新建意向：清理须核对身份后放弃，新意向完好；无干扰时陈旧意向正常删除）。

### 第七项（P1-2）——平台存活判定适配器：_platform_alive 为唯一探活入口

修法（模拟 `DiskClaimStore._platform_alive` / `_holder_alive`，修正方案第六节新增“平台存活判定适配器”小节）：

- **适配器**：`_platform_alive(pid)`（L1883），本模拟的 Linux 实现用 `os.kill(pid, 0)`（L1895）；Windows 真实脚本须把本函数体换成 `OpenProcess` 句柄核对，其余代码只调本函数，不直接碰进程 API。
- **唯一入口**：`_holder_alive`（L1876）改为唯一入口委托；全文件 `os.kill` 仅剩 1 处（`_platform_alive` 内）。
- **Windows 正式实现**：存活判定走 `OpenProcess`、执行互斥走命名互斥锁、进程异常退出时系统回收互斥锁；Linux 模拟结果不能冒充 Windows 实际验收（该小节见修正方案第六节 L1133 起，定稿版已由父代理复核，见下第四项第 24 条）。

证明：T122（全文件仅一处进程探活调用，适配器行为正确：活进程真、死进程假、非法 pid 假）。

### 第四项——代码与注释一致性逐项核对（GT 明确要求）

核对范围与方法：对照 A8 修正方案与 A8 模拟代码逐项核对代码和注释一致性。方案核对快照：2026-12-02 约 14:00 CST，`S23-stageA8-最小修正方案-修订版.md`，1,083 行 / 95,182 字节，SHA-256 `e51295cf98a07b6e9c398ac4be8727471a1beca6112c9a0cc62b7c73924ac998`——该文件在核对时仍在并行修订中（核对期间由 37,360 字节 / 425 行增至 95,182 字节 / 1,083 行）。定稿版复核（父代理，2026-12-02）：1,319 行 / 155,806 字节，SHA-256 `30feabec14c535397b2acb1ed9855ac98595dd715d7a5085b3a1b09b221a2527`；第六节 Windows 设计小节（L1133 起）、第七至十节、S30（L1195）、S31（L1196）、第九节第 27 项（L1297）与第 28 项（L1298）均已补齐；下表第 24 条已按定稿版更新，其余各条结论以快照核对为准、定稿版未改动对应内容。A7 的 5 项核对（见 A7 报告第三节第四项第 10–14 项）全部保留，其中第 13 项（水位保存）因本轮改动须重新核对，见下表第 22 项：

| # | 核对项 | A7 状态 | A8 状态 |
|---|---|---|---|
| 10 | `run_stage_e()` 注释“锁在整个 E 操作期间保持（finally 释放）” vs 代码 | 已改（A7）：取锁 → 门禁 → 认领 → 全部 E 操作 → 安全收尾 → finally 最后释放；每步 E 操作前复核 fencing。T87–T89、T102 证明 | 仍一致：A8 保持同一顺序，收尾改为无条件执行（L1402），释放仍是 finally 最后一步（L1406–1430）。T103–T104、T113 证明 |
| 11 | `release_claim_lock` 注释“仅锁的持有者（owner_pid 与 run_id 一致）可释放” vs 模拟 `release_lock` 代码 | 已改（A7）：核对 owner_pid + run_id + fencing，删除前比对 inode。T92、T94 证明 | 仍一致：A8 未改释放核对三项；新增释放失败只记 `lock_release_failed`、不改写执行结果（L1424–1430）。T113 证明 |
| 12 | `renew_lease` 设计“租约 120 秒” vs 调用点与过期判断 | 已改（A7）：续租线程真实调用；过期分 expired-dead/expired-live；接管走意向文件 + 原子换锁 + fencing。T90–T93 证明 | 仍一致，并加互斥锁：续租线程真实调用（`LeaseRenewer.run` L2557–2566）；续租与接管共用互斥锁（L1913/L1960、L2154、L2311）。T111、T114–T116 证明 |
| 13 | `WatermarkStore` 注释“先备份旧记录” vs 恢复路径 | 已改（A7）：WatermarkHistory 追加式历史链 + 独立锚点 + .bak 真实恢复验证。T96–T101 证明；旧类保留作回归，切换是 B 阶段落地步骤（修正方案 S30） | 已改：WatermarkHistory 已接入 `run_stage_e()`（L1358–1359、L1380–1381）；真实脚本调用点切换仍是 B 阶段落地步骤，须 C 阶段静态检查核对（S30 已修订，定稿版见方案 L1195，已由父代理复核，见第 24 条）。T117–T120 证明 |
| 14 | 模拟 `LeaseRenewer` 属性名 `_stop` vs `threading.Thread` 内部方法 | 已改（A7）：改名 `_stop_event`，类注释写明原因；两遍验证跑均为 102/102 | 仍一致：`_stop_event` 保留（L2554 附近注释）；`run()` 改捕 `BaseException`（L2562） |
| 15 | `run_stage_e()` 注释“成功与失败路径都执行安全收尾” vs 代码 | —（A7 缺口，见第一节） | **一致**：结果变量（L1336–1337）+ 内层双 except（L1396/L1398）+ 无条件收尾（L1402）+ 收尾失败规则（L1403–1405）。T103–T108 证明 |
| 16 | 外层 try 覆盖“取锁→读 fencing→启动续租” vs 方案第六节参考实现 | —（A7 缺口，见第一节） | **一致**：代码三步在外层 try 内（L1348–1352）；方案参考实现同样三步在 try 内，并有逐段差异表对照 A7。T109–T110 证明 |
| 17 | `stop_renewal` 返回语义 `(alive, error)` vs 方案 | —（A7 只有 join，无返回） | **一致**：代码（L2384–2395）返回 `(renewer.is_alive(), getattr(renewer, "error", None))`，`None` 时返回 `(False, None)`；方案摘要与第六节参考实现均写同一语义。T111–T113 证明 |
| 18 | 互斥锁覆盖范围 vs 方案 | —（A7 无互斥锁） | **一致**：互斥锁覆盖续租（L2311）与接管（L2154）及公开版意向清理（L2142）；`release_lock` 不在互斥锁内，方案亦未声称其在内（方案顺序只列续租/接管，释放走 `finally` 内的归属复核）。T114、T121 证明 |
| 19 | 续租线程调用点 vs 方案 | A7：`start_renewal` 在取锁后调用（但位置在 try 外） | **一致**：`start_renewal` 在外层 try 内调用（L1351）；`renew_lease` 唯一生产调用点是 `LeaseRenewer.run`（L2557–2566），其余为测试直接调用（T115、T116）。方案同一说法 |
| 20 | fencing 复核点 vs 方案 | A7：每步 E 操作前复核 | **一致**：每步 E 操作前（`_run_e_phase` 内）+ 续租替换前/后（L2311）+ 释放前（L1424–1430）；方案第六节参考实现在五步 E 操作前各置一次 `assert_fencing`，并在 finally 表中写释放前复核 fencing |
| 21 | WatermarkHistory 接入点 vs 方案 | A7：未接入（旧类调用点 L1314/L1333） | **一致**：代码 `load`（L1358–1359）、`advance`（L1380–1381）；方案第六节参考实现用 `load_watermark_history` / `advance_watermark_history`（真实脚本形态的自由函数，模拟内为方法——建模差异，见第 25 条），并有模拟行号对照（方案 L423） |
| 22 | `.bak` 交叉核对的残留限制 vs 方案 | —（A7 无交叉核对） | **一致**：代码注释（`load()` L3113 起）与方案 `load_watermark_history` docstring 均写同一规则与同一残留限制——回滚目标恰好等于 `.bak` 状态时本检查不触发，须靠锚点目录 ACL 兜底。T120 证明。方案引用的“第九节第 28 项”定稿版已写入（方案 L1298，已由父代理复核，见第 24 条）。 |
| 23 | T113 锁被偷时“仍报告成功仅记录”的处理 vs 方案 | —（A7 无此分支） | **一致**：代码（L1424–1430）释放失败只置 `lock_release_failed = True`，不改写已定的执行结果；方案第六节参考实现注释（L404 附近）与 finally 对照表（L419）均写“释放失败只记 `lock_release_failed`、不改写执行结果”。方案未用 “T113” 之名，但设计陈述一致 |
| 24 | Windows 正式环境锁机制设计小节 vs 方案 | A7：只给部署设计 | **一致（定稿版已补齐，父代理复核）**：核对时快照（1,083 行 / 95,182 字节，SHA `e51295cf…`）中该小节正文确实缺失，文件仅含一至六节，“第九节第 27/28 项”、S30、S31 均为前向引用——该缺失是并行修订中的中间状态，不是定稿结论。定稿版（1,319 行 / 155,806 字节，SHA `30feabec…`）已补齐：第六节新增小节“Windows 正式环境锁机制设计”在 L1133 起（含 OpenProcess 存活判定、命名互斥锁、进程异常退出与锁释放、文件锁与命名互斥锁选用结论、五项未定事项、Linux 模拟不能冒充 Windows 验收的声明）；第七至十节齐全；S30 在 L1195、S31 在 L1196；第九节第 27 项在 L1297、第 28 项在 L1298。代码侧 `_platform_alive` docstring 的指向与定稿版一致 |
| 25 | 异常形态 `StageRefused` vs `RuntimeError`（模拟 vs 方案参考实现） | — | **已声明的建模差异，非不一致**：方案“异常形态说明”（L425）明言模拟用 `StageRefused`（模拟 L526，`FailStop` 子类）、方案其余参考函数用 `RuntimeError`，两者控制流等价（先捕拒绝异常、后捕普通异常；收尾失败与原异常的保留规则相同），真实脚本落地时二选一、全文统一，C 阶段静态检查核对（S31）。函数签名差异同理：方案参考实现用真实脚本形态的自由函数（`acquire_claim_lock(d, …)`、`stop_renewal(d, renewer)`），模拟内为 `DiskClaimStore` 方法——同一建模差异 |
| 26 | 方案“模拟行号对照”（L423）引用的全部行号 vs 代码实测 | — | **逐项一致**：`_safe_teardown` L1255；`run_stage_e` L1271–1433；`result` / `error` L1336–1337；外层 try L1345；取锁→读 fencing→启动续租 L1348–1352；内层 try L1355；水位 load L1358–1359、advance L1380–1381；`except StageRefused` L1396、`except Exception` L1398；无条件收尾 L1402；收尾失败处理 L1403–1405；finally L1406；停续租 L1410；线程异常检查 L1412；线程仍存活处理 L1414–1422；释放锁 L1424–1430；抛异常 L1431、返回 result L1433；`MockScriptRun.__init__` L1057、标志 L1082–1083、`last_renewer` L1085；另核：`result` 赋值 L1392/L1395、`_mutex_acquire` L1913、`WatermarkHistory.load` L3113、`advance` L3152、`recover` L3181——全部与实测一致 |

### 第五项——122/122 的证据边界（GT 第六轮复审，必须说清）

模拟证明的是**模拟客户端逻辑与入口门禁逻辑**（提取、pin 源、失败即停止、凭据不外泄、D/E 入口门禁、E 审批签名凭证验证、D 标记六项核对、MODE/expected 显式参数、D/E 两进程 marker 衔接、D PASS 标记写入时机、公钥信任根验证、审批原子认领、撤销链、水位链、run_id 分支、**锁覆盖整个模拟 E 操作、租约续租与接管 fencing、SQLite 原子认领、水位追加式历史链、E 安全收尾控制流（成功/失败/异常三路）、续租与接管原子互斥、水位历史链接入 E 主流程**），不是真实服务的行为，也不是真实修改后脚本的行为——模拟建模的是 MockScriptRun，不是实际修改后的 `run_s23_once.py`。它不连接真实服务、不验证真实登录、不验证真实 overview、不执行 WAL/备份/恢复。**122/122 不能直接升级为真实脚本安全验收通过。**

新增建模边界（A8）：

- 控制流测试（T103–T113）建模的是 `run_stage_e()` 的 Python 控制流（return/else/except/finally 语义、线程 join/is_alive 语义），不是真实脚本的 argparse 分发与 finally 真实执行顺序；真实脚本的异常形态（`StageRefused` 与 `RuntimeError` 二选一）须在 B 阶段全文统一、C 阶段静态检查核对（S31）。
- 互斥锁竞争测试（T114–T115）用同步屏障精确制造竞争，建模的是文件互斥锁的语义，不是真实部署目录的锁文件 Owner 与 ACL；互斥锁文件与锁文件的 Owner 与 ACL 由 C 阶段静态检查核对（修正方案 S24–S25）。
- 续租线程（T111–T112）的线程调度受时序影响：T112 把 `STOP_TIMEOUT` 调小（1 秒）以确定性复现 join 超时；T114 行内嵌墙钟时间戳与接管工作进程 PID，是时变内容（两遍输出除时间行与 T114 行外逐行一致已验证，见第七节）。
- 水位历史链接入（T117–T120）建模的是文件格式、验证逻辑与 E 主流程调用点，不是真实部署目录的访问控制；`.bak` 交叉核对有残留限制（回滚目标恰好等于 `.bak` 状态时不触发），锚点目录 ACL 仍是最终边界；真实脚本的调用点切换仍是 B 阶段落地步骤（S30）。
- `os.kill(pid, 0)` 存活核对建模的是判定本身，Windows 真实脚本改走 `OpenProcess`；Windows 命名互斥锁的正式设计小节见修正方案第六节 L1133 起（定稿版已由父代理复核，见上表第 24 条），Linux 模拟内不伪造实现。
- 模拟密钥（凯哥/GT 测试密钥、攻击者测试密钥、轮换测试密钥）均由固定测试种子派生，不是凯哥和 GT 的真实批准密钥；真实批准人密钥注册流程未验证（修正方案第十节第 2 项）。
- `PROTECTED_DIR` 与 `EXPECTED_DIGEST` 仍是待部署确认的参数；`/api/overview` 真实响应字段仍待确认。

## 四、阶段审批门 A / B / C / D / E 的设计

| 门 | 内容 | 准入条件 | 通过标准 | 批准方 | 越级规则 |
|---|---|---|---|---|---|
| A | 纯模拟 | GT 任务书；不碰实际文件、不启动服务 | 技术调查报告 + 模拟 122/122 + 最小修正方案，GT 独立审查通过 | GT 独立审查（本交付即 A8 修订） | 不通过则停，不进入 B |
| B | 仅隔离验收脚本修正 | A 通过 + 凯哥明确批准 | 按修正方案改 `run_s23_once.py` 登录认证相关行 + 入口模式重构；L166–194 移入 `run_stage_e()`；E 审批签名凭证验证、公钥信任根、原子认领、撤销链、水位链、run_id 分支落地；**新增：E 安全收尾控制流重构（显式结果变量、无条件收尾）、取锁与初始化统一资源管理、续租线程退出确认与线程异常上报、续租与接管共用原子互斥锁、水位历史链调用点切换（S30）、意向文件身份核验、平台存活判定适配器**；不改其他文件 | 凯哥批准后 Codex 本机执行 | 未批不得改；改完不自动进入 C |
| C | 静态检查 | B 完成 | 修正方案第八节的静态检查表全过（S1–S31，含新增 S31 异常形态统一检查与已修订的 S30 水位历史链切换检查） | GT 独立审查 | 不通过则停，不进入 D |
| D | 认证验证（单独批准） | C 通过 + 单独批准 | 以 `--auth-only` 实际启动隔离实例，验证登录 + overview 授权结果符合预期；通过后即正常退出，不续跑 WAL/备份/恢复；保存 D 通过标记；归档证据 | 单独批准（凯哥 + GT） | D 通过不自动进入 E；D 失败即停 |
| E | WAL、备份及恢复测试（单独批准） | D 通过 + 单独批准 + D 通过标记存在 + **E 独立审批凭证有效** | 以 `--wal-restore` 执行 WAL TRUNCATE、独立复制、备份、恢复验证、`integrity_check`、再次启动；`run_stage_e()` 首行验证 E 审批凭证与信任根（缺失、过期或不匹配即拒绝）；正式库前后对账一致 | 单独批准（凯哥 + GT） | E 通过后仍须生产上线单独批准 |

**硬规则**：任何阶段不得自动跨越下一阶段；任一阶段失败即停，不重试、不降级、不猜字段；失败后重跑须新方案、新窗口、新批准；第一次 S23 仍记 FAIL，不得追溯改写。**A8 通过也不等于批准 B，更不等于批准 D 或 E**（GT 多轮审查均特别强调）。

**时间标注**：模拟运行时间统一用 Asia/Shanghai（UTC+8）并明确标注 `CST`（A3 起已统一；A2 输出 `13:51:55` 是未标注的 UTC，与清单 `21:51 CST` 是同一时刻）。本轮输出时间见第七节。

## 五、SHA-256 清单

### 快照文件（MUSE 独立复算，与 manifest 一致）

| 文件 | 字节 | SHA-256 |
|---|---|---|
| `S23-stageA2/app.py`（快照） | 15,222 | `f8d8065c66d428e3783a60746f9da276dfa390bae3b75895cc93938928dfa776` |
| `S23-stageA2/run_s23_once.py`（快照） | 8,276 | `59be34516366da0ba0839e78cc75f6212294f9596a27c85b3131aba1927565d6` |
| `S23-stageA2/manifest.csv` | 533 | `58e98fd762c98ff72362b0c8ee89e610f24fd1b039d33952820bbb56b5d37ac6` |

### 原件值（manifest 声明值，MUSE 未持有原件、无法逐字节核验）

| 文件 | 原件字节（manifest 声明） | 原件 SHA-256（manifest 声明，未独立核验） |
|---|---|---|
| `02-测试实例\\07-工作台\\backend\\app.py` | 15,242 | `0215BE6FFE0A284EDBA4FC39D8ADE76DCE30C979B8A2ADA75A8985D5AC4F14B2` |
| `02-测试实例\\run_s23_once.py` | 8,310 | `0561E8361ADB2600AEC04E15C6BA453BE8C18BA654E8FF72FD94724BAC0CB076` |

说明：GT 未能独立复算三份文件的 SHA-256（她只拿到 Git Blob SHA），本节即为补齐的证据链；原件值以 manifest 为准，MUSE 未持有原件，不得声称已核验原件。

### 修订交付物（六份，均在 `S23-stageA8/`）

| 文件 | 字节 | SHA-256 |
|---|---|---|
| `S23-stageA8-技术调查报告-修订版.md`（本报告） | 见 SHA-256 清单文件 | 见 SHA-256 清单文件 |
| `s23_stageA8_simulation.py` | 335,583 | `57db3da0485cec1e076f1345a59663ddc3bc5c5bf208f6798b526dbdcb1b4c77` |
| `模拟运行输出-修订版-2026-12-02.txt` | 29,703 | `ac80c3eae7c78b4a6753064ce4c5477458973be70de829581ae879f494e96f50` |
| `S23-stageA8-最小修正方案-修订版.md` | 155,806 | `30feabec14c535397b2acb1ed9855ac98595dd715d7a5085b3a1b09b221a2527` |
| `S23-stageA8-A7到A8修订Diff.md` | 见 SHA-256 清单文件 | 见 SHA-256 清单文件 |
| `SHA-256清单-A8-2026-12-02.txt` | 以清单文件自身为准（清单不自含） | 清单不记录自身哈希；定稿版 SHA-256 见交接记录，收到后可直接对本文件复算核对 |

说明：模拟代码 SHA-256 由 MUSE 两次独立复算一致（本报告撰写前与撰写中各一次，均为 `57db3da0…`）；输出文件 SHA-256 由 MUSE 对目录内第三验证跑输出实测。修正方案定稿版已由父代理复核（1,319 行 / 155,806 字节，SHA-256 `30feabec…`，见上表）；核对时快照为 2026-12-02 约 14:00 CST、1,083 行 / 95,182 字节、SHA-256 `e51295cf98a07b6e9c398ac4be8727471a1beca6112c9a0cc62b7c73924ac998`，该快照值仅记录核对时点、不作定稿值。Diff 由父代理最后统一核对，以 SHA-256 清单文件为准。本报告自身的最终字节数与 SHA-256 见 SHA-256 清单文件——文件无法自含自身定稿哈希，上表本报告一行不填数值；此前填入前一版实测值（82,180 字节 / `857b7f85fc386d28f771f8c306410746f7843d03700b80f6b88c0ccf5e967f8b`）的做法已废止，该值是填入前版本的值、不是定稿值，不得引用。

**本报告最终值**：见 `SHA-256清单-A8-2026-12-02.txt`（父代理定稿后统一复算填入）。

## 六、修改文件范围与风险

### 修改范围

- 只改模拟文件 `s23_stageA8_simulation.py`（A7 模拟 286,610 字节 → A8 模拟 335,583 字节，新增 48,973 字节）与本报告；不改任何实际项目文件、不改 A7 六份原始证据（A7 文件 SHA 已复算，与 A7 清单一致，未改动——报告 `ab4006a1…`、模拟 `60966eab…`、输出 `25b88d45…`、修正方案 `40ea8c58…`、Diff `3b589344…`）。
- 模拟新增与改动：`DiskClaimStore` 改动（互斥锁文件 `claim.lock.mutex` + `_mutex_acquire` / `_mutex_release`、三个测试钩子、`renew_interval` 可配属性、`_platform_alive` 平台适配器 + `_holder_alive` 改为唯一入口、`_cleanup_stale_intent` 重写为公开版/内部版 + 指纹四项 + 垃圾名删除、`_takeover_lock` 重写为互斥锁内全流程、`renew_lease` 重写为互斥锁内全流程、`start_renewal` 区间回退、`stop_renewal` 返回 `(alive, error)`、`LeaseRenewer.run` 改捕 `BaseException`）、`MockScriptRun` 改动（`watermark_history=None` 参数、`lock_left_unreleased` / `lock_release_failed` 标志、`last_renewer`、`run_stage_e` 整体重写为显式结果变量 + 无条件收尾 + 统一 finally）、`WatermarkHistory.load` 新增 `.bak` 交叉核对、`main()` 文案改为 A8、范围声明改为 122/122、测试脚手架（`_a8_make_run` / `_a8_ok_op` / `_a8_slow_op` / `_a8_e_args`）与新增测试 T103–T122；修正方案与 Diff、清单由父代理另行定稿，不在本报告修改范围内。

### 风险清单

| # | 风险 | 状态 / 对策 |
|---|---|---|
| 1 | 模拟结果被误读为真实验收 | **必须说清**：122/122 证明模拟逻辑，不是真实脚本；真实批准人密钥注册、公钥信任根防篡改、并发审批认领、撤销记录真实持久化、真实脚本 Ed25519 落地、argparse 真实执行、finally 真实执行顺序、锁覆盖真实 E 操作全程、续租线程真实调用、接管 fencing 真实执行、互斥锁真实部署、水位历史链真实部署、overview 真实响应字段均尚未实际验证；不得把模拟通过说成真实验收通过 |
| 2 | 攻击者同时换公钥与审批（自签自验） | **A6 P0-1，已落实为指纹验证**：指纹来自独立受保护基线，E 入口先验指纹后验签；攻击者自签自验被拒绝（T62、T67 证明）；但登记摘要的传递链路仍待部署时双人确认（修正方案第十节新增第 4 项） |
| 3 | 两个 E 进程同时认领同一审批 | **A6 P0-2，已落实为原子认领；A7 P0-1 再落实为锁覆盖全程；A8 P0-4 再落实为续租/接管互斥锁**：独占锁在整个 E 操作期间保持，锁内重读、原子写入；8 进程真实并发恰 1 个成功（T69 证明）；两个不同有效审批同时启动 E 时恰 1 执行（T89 证明）；续租与接管竞争恰 1 获胜、败者不覆盖胜者（T114 证明）；但真实部署目录的锁文件与互斥锁文件 Owner 与 ACL 须 C 阶段静态检查（S24–S25） |
| 4 | 锁遗留（死进程留锁）导致 E 永久阻塞 | **A6 已处理、A7 再分两态、A8 再统一 finally**：120 秒租约 + 续租线程（长 E 操作不断租）+ expired-dead 可接管 / expired-live 不得打破 + 空锁宽限期 + 无法解析拒绝；初始化失败也走统一 finally（T109–T110 证明）；续租线程未退出时不释放锁、留待人工恢复（T112 证明）；恢复程序打破过期死锁、清理临时文件（T72、T75、T91–T93 证明）；租约时长（120 秒）与 E 操作实际耗时须在 B 阶段按真实 E 执行时间复核 |
| 5 | 撤销记录被删或被改，审批死灰复燃 | **A6 P1-1，已落实为哈希链**：删一条即断链、改一条即哈希不符（T79、T80 证明）；但撤销记录文件的 Owner 与 ACL 须 C 阶段静态检查（S26） |
| 6 | 水位文件被改或损坏，时间回拨防线失效 | **A6 P1-2 已落实为哈希链；A7 P1 再落实为追加式历史链 + 独立锚点；A8 P1-1 再落实为主流程接入 +.bak 交叉核对**：删最新记录、重算旧记录回滚、旧.bak 冒充、篡改锚点均被拒绝（T96–T99 证明）；历史与锚点同时回滚亦被 `.bak` 交叉核对拒绝（T120 证明）；崩溃恢复只认与锚点一致的.bak（T100 证明）；但水位文件与锚点文件的 Owner 与 ACL 须 C 阶段静态检查（S26、S30）；水位重建基线须双批准（修正方案第十节第 2 项）；**残留限制**：回滚目标恰好等于 `.bak` 状态时 `.bak` 交叉核对不触发，须靠锚点目录 ACL 兜底 |
| 7 | `enforce_trust_root=False` 默认值被误读为“真实脚本也可关指纹验证” | **必须说清**：默认值只为 T01–T60 回归；真实脚本的指纹验证在 `load_approval_trust()` 内无条件执行，无开关（见第三节第四项第 25 条的异常形态说明） |
| 8 | 模拟的 Ed25519 参考实现被当成生产密码学用 | **必须说清**：模拟内是纯 Python RFC 8032 参考实现，只用于建模门禁逻辑；真实脚本落地必须用受检库（cryptography 的 Ed25519），禁止把参考实现当作生产密码学用 |
| 9 | 阶段越级 | B/C/D/E 按门走；任一失败即停，不自动进入下一阶段；A8 通过也不等于批准 B/D/E |
| 10 | 追溯改写 | 第一次 S23 仍记 FAIL；修正后走新方案、新窗口、新批准；A7 六份原始证据 SHA 已复算，未改动 |
| 11 | 锁在真正执行 E 之前就释放 | **A7 P0-1，已落实为新顺序；A8 P0-1，再落实为收尾控制流**：锁覆盖门禁、认领、全部五步 E 操作与安全收尾，`finally` 里最后释放；每步 E 操作前复核 fencing；成功与失败路径都执行收尾（T103–T108 证明）；A6/A7 的顺序缺陷与收尾绕过已在第一节写明并给出证据 |
| 12 | 续租无调用点、过期锁接管有竞态 | **A7 P0-2，已落实为续租线程 + 接管 fencing；A8 P0-4，再落实为互斥锁**：续租线程真实调用（T90、T111 证明）；过期分已死亡可接管 / 仍存活不可打破两态（T91–T92 证明）；接管走意向文件串行化 + 原子换锁 + 写后重读核对（T93 证明）；续租与接管共用互斥锁、屏障同步竞争恰 1 获胜（T114 证明）；释放核对三项（T94 证明）；SQLite 原子认领作替代方案（T95 证明）；Windows 命名互斥锁正式设计小节见修正方案第六节 L1133 起（定稿版已由父代理复核，见第三节第四项第 24 条），不在 Linux 模拟内伪造 |
| 13 | 水位单条记录可被重算旧记录回滚 | **A7 P1，已落实为追加式历史链 + 独立锚点；A8 P1-1，再落实为主流程接入 +.bak 交叉核对**：历史链与锚点链逐条重算、两头逐项比对；删最新记录、重算旧记录、旧.bak 冒充、篡改锚点、历史与锚点同时回滚均被拒绝（T96–T99、T118–T120 证明）；崩溃恢复只认与锚点一致的.bak（T100 证明）；旧 `WatermarkStore` 保留作回归对照，真实脚本调用点切换是 B 阶段落地步骤（修正方案 S30） |
| 14 | 互斥锁持有者被误判死亡，旧持有者与接管者同时进临界区 | **A8 P0-4，已建模**：Linux 下几乎不可能发生——接管只发生在 expired-dead（持有者已死亡）时，活持有者的续租线程与接管不会同时进入临界区；竞态须持有者被误判死亡才出现（T114 建模的正是该情形：锁已过期、持有者被误判死亡，两者同时进入临界区，恰一个获胜、锁文件始终一致）；互斥锁清理重建须同时满足“持有者已死 + 文件超 10 秒未变”双条件（`MUTEX_STALE_SECONDS = 10`），误判时旧持有者续租被 nonce/owner 核对拒绝 |
| 15 | T113 设计取舍：锁被他人换走时 E 本身已成功，仍报告成功、仅记 `lock_release_failed` | **设计取舍，已明言**：安全不变量（不删他人锁）本身已成立——释放未动别人的锁；释放失败只记录，不把已定的执行结果改写。取舍依据见修正方案第九节第 27 项（方案 L1297，定稿版已由父代理复核，见第三节第四项第 24 条）；`lock_release_failed` 标志须在上报中可见，不得静默丢弃 |
| 16 | T122 首跑失败被误读为设计问题 | **已查明是测试自查 bug**：第一遍 121/122，T122 失败原因是测试自查逻辑统计全文件含 `os.kill(` 的行，数到了测试自身的两处字面量（共 3 行：1 处真实调用 + 2 处测试自身），不是设计问题；修法为只统计 `# T122` 标记之前的生产代码；语法已复查通过；修复后两遍均为 122/122（见第七节） |
| 17 | 运行时重启打断一次后台运行 | **已废弃，不计入验证跑**：第一遍之前还有一次后台运行被运行时重启打断（约 55 秒后无存活输出），已废弃；上述三遍（第一遍 121/122、第二遍与第三遍 122/122）为有效跑，另有 MUSE 独立复跑一遍 122/122（见第七节） |

## 七、模拟测试说明与结果

模拟文件：`s23_stageA8_simulation.py`（6,556 行，335,583 字节，标准库 only，mock 传输层，零真实网络）。运行：`python3 -B s23_stageA8_simulation.py`。输出记录：`模拟运行输出-修订版-2026-12-02.txt`（29,703 字节，取第三验证跑）。

### T01–T60（A5 全部保留，逐项 PASS）

| 用例 | 覆盖的修正点 | 结果 |
|---|---|---|
| T01–T03 | 登录契约、Set-Cookie 提取、全链路（统一出口） | PASS |
| T04–T07 | 源 pin、端口无关、跨 host、重定向不跟随 | PASS |
| T08 | 无 Set-Cookie 即停止 | PASS |
| T09 | 旧逻辑复现（`KeyError: 'token'`、L65 `session_token` 错名 401） | PASS |
| T10–T13 | 日志、落盘、内存清理、输出脱敏 | PASS |
| T14–T19 | P1-2 六类异常（登录 302、缺 session、缺 HttpOnly、带 Secure、重复设置、overview 200 但授权不符预期） | PASS |
| T20–T23 | P0 D/E 确定性隔离（--auth-only 退出后 E 不可达、E 函数自检、D 标记门禁、门禁全开仍不执行 E 操作；A4 改：门禁全开须 D 标记 + E 审批双全） | PASS |
| T24–T25 | P1 逐条 HttpOnly（属性不一致即停止；两条都有 HttpOnly 可接受） | PASS |
| T26 | P0 无 flag 拒绝运行（不设默认全链条） | PASS |
| T27–T32 | P0 E 独立审批凭证（无 E 审批拒绝、错误实例拒绝、错误 D 标记拒绝、过期拒绝、双审批有效仅可通过门禁仍不执行 E 操作、auth-only 成功后计数器为零；A5 改：T28/T29/T38/T39 的凭证现为双人真实签名，拒绝发生在绑定或结构核对） | PASS |
| T33 | P1-2 MODE 作用域（旧形状报 NameError 对照；显式传参 mode=auth-only 拒绝、mode=wal-restore 门禁全开进入） | PASS |
| T34–T37 | P1-1 D 标记六项核对（旧标记重复使用、错误实例、标记篡改两种子情形、无效标记两种子情形；A5 改：核对由四项扩到六项） | PASS |
| T38–T39 | P0 E 审批凭证（批准人不全缺 GT 拒绝、stage 不是 E 拒绝；A5 改：凭证现为双人真实签名） | PASS |
| T40–T49 | P0 E 审批签名真实性 + P1 expected 统一（伪造 approvers 字段、伪造 approval_id、修改签名内容两种子情形、只有凯哥签名、只有 GT 签名、双签名有效仅可通过门禁、旧凭证重复使用、审批撤销后、时间无效或时区不一致四种子情形、expected 与实际实例不一致两种子情形） | PASS |
| T50–T54 | P0-2 D/E 两次独立运行 marker 一致性（两次独立进程完整衔接、E 自生成新 marker 拒绝、D 标记文件途中被改两种子情形、恢复库样本被换两种子情形、运行实例不一致） | PASS |
| T55–T60 | P0-3 D PASS 标记写入时机（finally 对账失败与登录失败无标记、服务停止失败无标记、配置恢复失败无标记、旧顺序对照证明 A4 顺序缺陷、全部成功后才写标记内容六项齐全、标记写入失败无有效标记） | PASS |

T01–T60 的逐项内容见 A5 报告第七节；A8 运行输出中 T01–T60 逐行均为 PASS（输出记录可查）。

### T61–T86（A6 新增 26 项，逐项 PASS）

| 用例 | 内容 | 结果 |
|---|---|---|
| T61 | P0-1：正确公钥 + 登记指纹 → 指纹验证通过，E 入口全开 | PASS |
| T62 | P0-1：攻击者同时替换公钥文件与审批文件（自签自验）→ 指纹不符即拒绝，且拒绝原因为“指纹”，不是签名 | PASS |
| T63 | P0-1：只替换公钥文件（审批仍为真实签名）→ 指纹不符即拒绝 | PASS |
| T64 | P0-1：指纹文件本身被篡改 → 加载时摘要不符即拒绝；未篡改的指纹文件加载通过（对照） | PASS |
| T65 | P0-1：指纹缺失 → 拒绝（指纹文件缺 GT 指纹；信任对象根本未登记指纹，两种子情形） | PASS |
| T66 | P0-1：合法轮换（双签名）→ 新密钥通过、旧审批拒绝；单方签名轮换 → 拒绝 | PASS |
| T67 | P0-1：指纹检查在签名验证之前——无指纹检查时攻击者验签会通过（缺口实证）；有指纹检查时先行拒绝，拒绝原因为“指纹” | PASS |
| T68 | P0-2：顺序二次认领 → 第二次拒绝（审批已认领，认领记录落盘） | PASS |
| T69 | P0-2：**8 个真实工作进程**并发认领同一审批，恰 1 个成功、7 个拒绝、0 异常；认领记录落盘唯一 | PASS |
| T70 | P0-2：8 线程并发认领同一审批，恰 1 个成功、7 个拒绝、0 异常 | PASS |
| T71 | P0-2：认领写入失败即停止（认领记录写入失败），不带未记录的已用状态执行 E；修复后审批仍可认领 | PASS |
| T72 | P0-2：死进程遗留的过期锁 → 下一运行打破后可正常认领 | PASS |
| T73 | P0-2：live 锁被占用时，后来者立即拒绝，不打破 live 锁；持有者释放后锁消失 | PASS |
| T74 | P0-2：认领写完、E 执行前崩溃 → 审批保持已用，新运行拒绝（须双批准重发新审批） | PASS |
| T75 | P0-2：认领写之前崩溃（锁被持有、无认领记录）→ 恢复程序打破过期锁并清理临时文件后，审批可重新认领（A7 夹具修正已保留：owner_pid 999999 死进程） | PASS |
| T76 | P0-2：锁在整个 E 操作期间保持——执行窗口内后来者取不到锁 | PASS |
| T77 | P1-1：双人确认的撤销记录、链完整 → 审批被撤销，E 拒绝 | PASS |
| T78 | P1-1：单方签名撤销记录 → 日志验证失败，E 拒绝（fail-closed） | PASS |
| T79 | P1-1：删除一条撤销记录 → 断链（prev_hash 与链头均不符），拒绝 | PASS |
| T80 | P1-1：篡改一条撤销记录 → entry_hash 不符，拒绝 | PASS |
| T81 | P1-2：水位文件损坏 → 加载拒绝（fail-closed） | PASS |
| T82 | P1-2：水位文件缺失 → 加载拒绝（须双批准重建基线，不猜旧值） | PASS |
| T83 | P1-2：写水位时崩溃留下的 .tmp → 丢弃后用最后一次好记录 | PASS |
| T84 | P1-2：水位值被篡改（链哈希不符）→ 加载拒绝 | PASS |
| T85 | P1-3：D 分支生成 run_id 一次；E 分支只加载 D 的 run_id，不生成新值；两端 run_id 一致，E 入口全开 | PASS |
| T86 | P1-3：E 分支拿到 run_id 不符的审批 → 拒绝，且生成计数仍为 1（E 没有自己生成一个新 run_id 去“补”不一致） | PASS |

T61–T86 在 A8 规则下的说明：T72（遗留锁 owner_pid 999999，死进程）仍按 expired-dead 可打破，断言不变；T75 夹具修正（owner_pid 由 `os.getpid()` 改为 999999）已保留，测试意图与断言不变；T76 仍通过，但它只证明 2 秒睡眠窗口内后来者取不到锁，未建模释放先于 E 操作的顺序——该缺口由 A7 的 T87 补齐，收尾绕过缺口由 A8 的 T103–T108 补齐。

### T87–T102（A7 新增 16 项，逐项 PASS）

| 用例 | 内容 | 结果 |
|---|---|---|
| T87 | P0-1：5 步 E 操作全程持锁（窗口内后来者被拒绝），操作完成并收尾后锁才释放 | PASS |
| T88 | P0-1：中途失败即停、收尾三步执行、锁已释放、认领保持已用 | PASS |
| T89 | P0-1：两个不同有效审批同时启动 E——多进程，恰 1 执行 5 步、1 在取锁时被拒绝，共享日志只含一个 run_id | PASS |
| T90 | P0-2：续租线程真实调用（不少于 2 次）、长 E 操作完成；不续租时 2.5 秒后 fencing 复核失败 | PASS |
| T91 | P0-2：租约过期但持有进程存活 → 后来者被拒绝；持有者释放后锁消失 | PASS |
| T92 | P0-2：死进程过期锁接管成功（新 fencing = 旧 5 + 1）、旧 fencing 复核即停、旧释放不动 | PASS |
| T93 | P0-2：8 个恢复进程同时接管同一过期死锁——恰 1 成功、7 拒绝，锁文件完好归属胜者 | PASS |
| T94 | P0-2：释放核对 owner_pid/run_id/fencing 任一不符即不动；三项全符才释放 | PASS |
| T95 | P0-2：8 进程 SQLite 原子认领——恰 1 成功、7 拒绝，认领与已用镜像一致 | PASS |
| T96 | P1：删除最新历史记录 → 链头与锚点不一致拒绝 | PASS |
| T97 | P1：重算旧记录回滚——伪造链本身哈希自洽，`_verify_history` 能通过，抓住它的只是锚点 | PASS |
| T98 | P1：用旧 .bak 恢复成当前水位 → 拒绝 | PASS |
| T99 | P1：篡改锚点（改链头值 / 删最新锚点行）均被拒绝 | PASS |
| T100 | P1：崩溃恢复——有效 .bak 恢复成功（链头回到 seq 2）；过期 .bak 拒绝回滚 | PASS |
| T101 | P1：推进追加、seq 连续、值严格递增、时间倒退即拒绝 | PASS |
| T102 | P0-1/P0-2：E 执行中途锁被他人接管 → 下一步 fencing 复核即停、剩余阶段不执行、收尾已执行、认领保持已用、释放未动别人的锁 | PASS |

T87–T102 在 A8 规则下的说明：T87/T88/T102 在 A8 控制流下仍通过，但 A7 的控制流缺口（成功路径绕过收尾、普通异常不进收尾）由 A8 的 T103–T108 补齐；T96–T101 独立功能仍通过，但主流程接入改由 T117–T120 证明。

### T01–T102 保留情况比对实测（MUSE 亲自复算，与父代理实测一致）

比对方法：取 A7 模拟 T01 注释行起至 T102 末尾（A7 L3075–5566，共 2,492 行）与 A8 模拟对应段（A8 L3359–5878，共 2,520 行），`difflib.SequenceMatcher`（`autojunk=False`）逐行比对：

- **相同比例 0.9944**（不是 1.0——A7 报告时无此比对，A8 首次实测）。
- **差异全部是插入，没有任何一行被改动或删除**：共 3 处插入、28 行，全部位于 T102 之后、T103 之前——1 行空行 + 11 行（“A8 新增测试 T103–T122”小节注释 + `_a8_make_run` 定义）+ 16 行（`_a8_ok_op` / `_a8_slow_op` / `_a8_e_args` 三个脚手架函数定义）。
- 结论：**T01–T102 测试本体逐行未变**；新增 28 行全部是 A8 测试脚手架。

### T103–T122（A8 新增 20 项，逐项 PASS）

测试注释行号（以 A8 模拟代码为准）：T103 L5879、T104 L5903、T105 L5934、T106 L5972、T107 L6002、T108 L6027、T109 L6055、T110 L6081、T111 L6106、T112 L6134、T113 L6179、T114 L6215、T115 L6277、T116 L6305、T117 L6330、T118 L6355、T119 L6386、T120 L6417、T121 L6450、T122 L6490。

| 用例 | 内容 | 结果 |
|---|---|---|
| T103 | P0-1：成功路径必须执行安全收尾——5 步全部成功后，teardown_log 须为三步，锁在收尾后释放。A7 缺口：try 内 return 绕过 else 收尾，成功路径 teardown_log 为空 | PASS |
| T104 | P0-1：收尾先于释放——记录 `_safe_teardown` 与 `release_lock` 的调用顺序，须为 teardown 在前、release 在后 | PASS |
| T105 | P0-1：每一步失败都必须观察到安全收尾——5 个位置逐个注入 StageRefused，收尾三步每次都执行、锁每次都释放 | PASS |
| T106 | P0-1：普通 RuntimeError 也必须进入收尾——原异常类型保留（不被转成 StageRefused），收尾三步执行、锁释放 | PASS |
| T107 | P0-1：收尾失败时不能返回成功——5 步全部成功但正式库对账失败，run_stage_e 须以收尾失败拒绝，不返回 "e-executed" | PASS |
| T108 | P0-1：收尾失败不掩盖原异常——E 操作失败且收尾也失败，抛出的须是原异常（integrity_check），收尾失败记入 teardown_errors | PASS |
| T109 | P0-2：取锁后读 fencing 失败不得遗留活动锁——注入读失败，锁文件须被统一 finally 释放，run 拒绝且 lock_left_unreleased 为假 | PASS |
| T110 | P0-2：取锁后续租线程启动失败不得遗留活动锁 | PASS |
| T111 | P0-3：续租线程内普通异常须由主线程检查上报——续租写盘报 OSError，run_stage_e 须以“续租线程异常”拒绝，不报成功，锁释放 | PASS |
| T112 | P0-3：续租线程卡在文件写入阶段——join 超时后线程仍存活，不得释放锁、不报告成功；钩子放开后线程退出，方可人工释放 | PASS |
| T113 | P0-3：释放前再次验证归属——收尾期间锁被他人换走，释放须不动别人的锁并记录；E 本身已成功，仍报告成功，但 lock_release_failed 为真、他人锁文件完好 | PASS |
| T114 | P0-4：续租与接管在两个关键时刻同步屏障会合后竞争——锁已过期、持有者被误判死亡（模拟 Windows 下 OpenProcess 误判），两者同时进入临界区；恰一个获胜，锁文件始终一致，败者不覆盖胜者 | PASS |
| T115 | P0-4：旧持有者不得替换新持有者的锁——锁已被接管换新（fencing 2、新 run_id），旧 run_id 调 renew_lease 须拒绝，锁不变 | PASS |
| T116 | P0-4：续租前后都验证 fencing——两次续租后 fencing 不变，每步前复核通过，租约延长 | PASS |
| T117 | P1-1：水位历史链接入 E 主流程——E 成功后历史链推进一个 seq，锚点与链头一致，事后 load() 全链通过 | PASS |
| T118 | P1-1：历史文件回滚时 E 不执行——删最新一条历史记录，load() 拒绝，E 操作计数为零，审批未被认领 | PASS |
| T119 | P1-1：锚点回滚时 E 不执行——删最新一条锚点行，load() 拒绝，E 操作计数为零，审批未被认领 | PASS |
| T120 | P1-1：历史与锚点同时回滚到一致旧状态——两头核对通过，但 .bak 链头更新，load() 须拒绝，E 操作计数为零 | PASS |
| T121 | P1-1：意向清理读删竞态——清理判断陈旧后、删除前，另一进程新建了意向；清理须核对身份后放弃，新意向完好。无干扰时陈旧意向正常删除 | PASS |
| T122 | P1-2：存活判定只经过平台适配器——全文件仅一处进程探活调用（_platform_alive 内），其余代码只调 _holder_alive；适配器本身行为正确（活进程真、死进程假、非法 pid 假） | PASS |

**汇总：122/122 通过，退出码 0。** 运行环境：Python 3.12.3，时间统一标注 CST（见第四节）。输出记录 29,703 字节（取第三验证跑）；shell grep 复核：输出中 `^T[0-9]+ PASS` 行 122 条（T01–T122 逐项齐全，无缺失、无重复）、`FAIL` 行 0 条、`PASS` 命中 132 行（含 10 行 `INFO S23 AUTH PASS` 日志行）、假 token 字面量（SESSION-TEST-PLACEHOLDER）0 命中；运行目录内无 `__pycache__`（以 `-B` 运行）。验证跑四遍——第一遍 2026-12-02 13:47 前 121/122、退出码 1（T122 测试自查 bug，见第六节第 16 项；修复后第二遍 2026-12-02 13:47:55 CST、第三遍 2026-12-02 13:50:32 CST 均为 122/122、退出码 0；MUSE 独立复跑第四遍 2026-12-02 13:57:06 CST，122/122、退出码 0）。第二遍与第三遍除时间行外逐行一致，唯一差异是 T114 行——该行内嵌墙钟时间戳（acquired_at、lease_expires）与接管工作进程 PID，是时变内容，不是测试结果差异；其余全部行完全一致。第四遍与第三遍逐行 diff 仅 3 处差异：时间行、T114 行（墙钟时间戳与 PID：3529 vs 2881）、尾部 `EXIT=0` 包装行（第三遍输出文件由 shell 追加 `EXIT=0`；第四遍直接运行脚本，无此行）。此前一次后台运行被运行时重启打断（约 55 秒后无存活输出），已废弃，不计入验证跑。

**模拟的证明边界（必须说清，GT 第六轮复审）**：模拟证明的是**模拟客户端逻辑与入口门禁逻辑**（提取、pin 源、失败即停止、凭据不外泄、D/E 入口门禁、E 审批签名凭证验证、D 标记六项核对、MODE/expected 显式参数、D/E 两进程 marker 衔接、D PASS 标记写入时机、公钥信任根验证、审批原子认领、撤销链、水位链、run_id 分支、锁覆盖整个模拟 E 操作、租约续租与接管 fencing、SQLite 原子认领、水位追加式历史链、E 安全收尾控制流、续租与接管原子互斥、水位历史链接入 E 主流程），不是真实服务的行为，也不是真实修改后脚本的行为——模拟建模的是 MockScriptRun，不是实际修改后的 `run_s23_once.py`。它不连接真实服务、不验证真实登录、不验证真实 overview、不执行 WAL/备份/恢复。真实脚本的 argparse 分发、finally 执行顺序、E 审批机制、真实 overview 字段均尚未实际验证，须在 B→C→D/E 中逐项验证。**122/122 不能直接升级为真实脚本安全验收通过。**

## 八、凭据安全核对（逐项对照修订版模拟代码）

| 风险点 | 模拟中的对照 | 结论 |
|---|---|---|
| 假 token 外泄 | `FAKE_TOKEN`（SESSION-TEST-PLACEHOLDER）只作 mock 构造；T13 核对运行输出全文 0 命中（本轮复核：第三遍与第四遍输出中该字面量均为 0 命中；输出中仅有的两处 "token" 提及是描述性文字：T01“无顶层 token”、T09 已脱敏的 Cookie 值） | 通过 |
| 凯哥/GT 测试私钥外泄 | `_KAI_TEST_SK`、`_GT_TEST_SK` 只存内存、永不打印；T13 核对输出全文 0 命中 | 通过 |
| 攻击者测试私钥外泄 | `_ATK_TEST_SK`（固定种子 `s23-a6-test-signing-key-attacker` 派生）只存内存、永不打印；T13 核对输出全文 0 命中 | 通过 |
| 轮换测试私钥外泄 | `_ROT_KAI_SK`、`_ROT_GT_SK`（固定种子派生）只存内存、永不打印；T13 核对输出全文 0 命中 | 通过 |
| 测试密钥被误认为真实批准密钥 | 模拟题头、报告事实分层声明、修正方案第六节均写明：全部测试密钥由固定测试种子派生，绝不是凯哥和 GT 的真实批准密钥；真实密钥注册流程未验证 | 已声明 |
| 公钥被换后自签自验 | 指纹验证在验签之前；T62、T67 证明攻击者同时换公钥与审批仍被指纹检查拒绝 | 通过（模拟内） |
| 审批重复使用 | 内存 set + 磁盘原子认领双重防线；T46（顺序）、T68–T70（并发）证明 | 通过（模拟内） |
| 撤销记录被删改 | 哈希链 + 双签名；T79、T80 证明删改即拒绝 | 通过（模拟内） |
| 水位被改（时钟回拨） | 哈希链 + 原子写；T81–T84 证明损坏/缺失/篡改即拒绝；历史链 + 锚点 + .bak 交叉核对；T96–T99、T118–T120 证明删/改/回滚/同时回滚即拒绝 | 通过（模拟内） |
| 真实部署目录的访问控制 | 模拟不建模 Owner 与 ACL；锁文件、互斥锁文件、认领文件、撤销记录、水位文件、锚点文件的 Owner 与 ACL 由 C 阶段静态检查核对（修正方案 S24–S26、S30） | 未验证，见修正方案第八节 |
| 续租线程与接管 fencing | fencing token + 续租线程 + 接管意向文件 + 互斥锁；T90–T94 证明续租真实调用、过期两态、接管原子性、释放三项核对；T111–T116 证明线程异常上报、退出确认、互斥串行化 | 通过（模拟内） |
| 水位历史链回滚 | 追加式历史链 + 独立锚点 + .bak 交叉核对；T96–T101 证明删/改/回滚/旧 .bak 冒充/篡改锚点即拒绝；T117–T120 证明主流程接入后回滚即 E 操作计数为零 | 通过（模拟内） |
| 水位历史链的部署切换 | `WatermarkHistory` 已接入模拟 `run_stage_e()`（L1358–1359、L1380–1381）；真实脚本的调用点切换仍是 B 阶段落地步骤，须 C 阶段静态检查核对（修正方案 S30） | 模拟内已接入，真实落地未验证 |
| 互斥锁 nonce 与续租 nonce | 互斥锁 nonce（`os.urandom(8).hex()`，L1921）与续租 nonce（`os.urandom(8).hex()`，L2339）均为每次随机生成、只存内存与锁文件，不含凭据、不进日志；`_mutex_release` 只比对 nonce 与 owner_pid | 通过（模拟内） |
| 锁未释放 / 释放失败标志 | `lock_left_unreleased` / `lock_release_failed`（L1082–1083）只记状态，不含凭据、不进锁文件；T109–T113 证明各分支置位正确 | 通过（模拟内） |

## 附录

- GT 第六轮 A7 独立审查全文存档：`~/workspace/v1.3-phase2/GT-A7第六轮独立审查-2026-12-02.md`（2026-12-02 13:34 到达，思考 1m 31s）。
- A5 五份交付物（`~/workspace/v1.3-phase2/S23-stageA5/`）SHA 已复算，与 A5 清单一致，未改动：报告 `a78e3fadeb083031059f84f0594bb7ce6ce8ef5a6cba634a1cd6da7b31d94ca1`（59,705 字节）、模拟 `754439ca4a547829dae1a0439c7a29590c60e454a2f7d8cc01d7adb26fc5c091`（124,678 字节）、输出 `805dc9a1111a580e5ea2fa6a739d5d73f64b16f0ec0720faf101ddd69baf15df`（16,523 字节）、修正方案 `720037de88f6bca71e587154e31725f79dc27e03ef80892b282678904d0e9aca`（61,310 字节）、清单 `93606519a91db5675443706c938fa37ccb0da1380e48cf175fa213a3382e969f`（7,193 字节）。
- A6 六份交付物（`~/workspace/v1.3-phase2/S23-stageA6/`）SHA 已复算，与 A6 清单一致，未改动：报告 `06e24678f8cd34bcd93d8b9137b2032720e83daa6d81e59cacf2b193b0999e73`（40,635 字节）、模拟 `1562d44fa5b07efb0583bcf7bdfa95795cd620088e881bdcdc7ed65dff1ded81`（213,479 字节）、输出 `a7a5f681432ba80ec9469654afe063d067f4431ee0ec63ad965f77001849bbe3`（21,412 字节）、修正方案 `4c6ffd2315bc4ce4a6f76b21308fef5b82c5b3a1e47fed197e23a84e8913f80c`（80,695 字节）、清单 `f75d96a5d062b53ecea1a434f8b3639717f95a82498d32b9c877ce4cba3935a6`（7,870 字节）、Diff `7e74089cd846f0ac43e3af77608839a7fe259efa0fb1ed1b987f1524f0fb3f7d`（15,595 字节）。
- A7 六份交付物（`~/workspace/v1.3-phase2/S23-stageA7/`）SHA 已复算，与 A7 清单一致，未改动：报告 `ab4006a106a76b6aeaa3066d45f42236f709506daa383e750c6a0aa0e2a1ebd7`（45,773 字节）、模拟 `60966eab6773c3d72d6492e003c91d38a470948e0a321d194145cac517af2c09`（286,610 字节）、输出 `25b88d45126a0ccd18776df77f208cea404b671b914e4802794ca7cbd6efb5f9`（24,578 字节）、修正方案 `40ea8c58ac82194fe4947b6aff2574d06837296af4d27198716d3e4b287f4198`（103,411 字节）、Diff `3b5893444d942a7b6e54b0d0923e737cd74f6a065a5d29323eb9ef335d444948`（20,003 字节）、清单不自含（清单不记录自身哈希；定稿版 SHA-256 见交接记录）。
- A8 六份交付物（`~/workspace/v1.3-phase2/S23-stageA8/`）：模拟代码 `57db3da0485cec1e076f1345a59663ddc3bc5c5bf208f6798b526dbdcb1b4c77`（335,583 字节）、输出 `ac80c3eae7c78b4a6753064ce4c5477458973be70de829581ae879f494e96f50`（29,703 字节）；本报告字节数与 SHA-256 见第五节实测值；修正方案、Diff、清单三份以 SHA-256 清单文件为准（父代理最后统一复算后补入）。
- 模拟运行：有效跑四遍——第一遍 121/122、退出码 1（T122 测试自查 bug，修复后第二遍 2026-12-02 13:47:55 CST、第三遍 2026-12-02 13:50:32 CST、MUSE 独立复跑第四遍 2026-12-02 13:57:06 CST 均为 122/122、退出码 0）；输出记录取第三遍（29,703 字节）。此前一次后台运行被运行时重启打断（约 55 秒后无存活输出），已废弃，不计入验证跑。
