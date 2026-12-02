# S23 A12 技术调查报告（修订版）

- 审查对象：A11 固定提交 `47b72a6e574f5bc26a97b088a1930b1f9dbebd9a`，路径 `S23-stageA11/`；本次 A12 修订模拟代码 `s23_stageA12_simulation.py`，153 项测试。
- 修订依据：GT 第十轮 A11 独立审查（2026-12-02 17:16，浏览器逐字抄回，思考 2m 49s）。A11 四项补充修复全部通过、146/146 模拟结果接受，GT 独立复算 A11 五份文件 SHA-256（5/5 一致）；但整体暂缓签署，GT 决定扩大范围，增加 A12 两项 P1 补充，把同一把互斥锁的创建、使用、释放三个环节一次闭环（GT 原话：这次扩大范围不是推翻 A11；不要再让同一个基础安全组件因为遗漏一个调用点，反复产生新一轮返工）。
- 本次工作性质：只做技术方案、模拟代码和纯模拟测试。严禁改真实项目文件、启动服务、连正式数据库、执行 WAL/备份/恢复。A11 六份原始证据未动（SHA 已复算，见第八节）；A9/A10 原始证据同样未动。
- 运行：`python3 -B s23_stageA12_simulation.py`，两遍均为 153/153 通过、退出码 0。

## 第一节 逐项核实结论（先核实、后落方案）

本节逐项核实 GT 第十轮两项 P1 补充主张对照 A11 模拟代码原文的结果。核实方法：直接读 A11 模拟代码（`S23-stageA11/s23_stageA11_simulation.py`，8,361 行）对应行，不依赖任务书转述；另以 `grep` 全文件核对生产调用点清单。结论先行：**两项主张全部属实，无不属实项。**

### （一）P1-1：`_mutex_acquire()` 写互斥锁文件失败留残留——属实

A11 代码 `DiskClaimStore._mutex_acquire()`（L2304 起，写/fsync 在 L2348–2353）：

```python
try:
    os.write(fd, json.dumps(
        {"owner_pid": os.getpid(), "nonce": token,
         "at": _iso(datetime.now(CST))},
        sort_keys=True).encode("utf-8"))
    os.fsync(fd)
finally:
    os.close(fd)
return token
```

**只有 finally，没有 except。** `os.write()` 或 `os.fsync()` 抛 `OSError` 时，异常直接穿出 `_mutex_acquire()`，空互斥锁文件或部分写入的互斥锁文件留在原地，无任何清理、无身份核对、无人工恢复报告。

残留的后续影响（已核实，`_mutex_acquire()` 的 `FileExistsError` 分支，A11 L2322–2346）：下一进程读到该残留文件时，`json.loads` 抛错被 `except Exception` 捕获，置 `stale=False, dead=False`，只能自旋等待至超时拒绝（`StageRefused("互斥锁获取超时…")`）。即一次写失败可能把互斥锁置于持续不可用状态——fail-closed，不会造成两个进程同时进入临界区，但会阻断续租、接管和配置恢复（配置恢复的互斥锁获取超时即转人工恢复，见 A11 `_restore_config()` L1256–1262）。

补充核实：该处正是 A11 报告第一节（五）的附带发现（“`_mutex_acquire()` 是同一形状——只记录、不改代码”，留待 GT 另行任务或 B 阶段处理）。GT 第十轮正式将其纳入 A12 任务范围，本轮正式修，不是新发现的问题。

A12 已改：写/fsync 包进 `try/except OSError`，失败调新增 `_cleanup_residual_mutex(fd, token, written)` 身份核实后清理（A12 L2368–2402、L2422–2469）。复用 A11 `_cleanup_residual_lock()`（L2479 起）的身份核实思路（inode/dev 一致 + 内容身份），但按互斥锁文件内容结构（`owner_pid/nonce/at`）重写核对逻辑，不得生搬 claim.lock 的字段（`run_id/fencing`）——已核对：互斥锁文件内容无 `run_id` 字段，清理核对用 `owner_pid + nonce`，见第二节。

### （二）P1-2：三处 `_mutex_release()` 返回值仍未检查——属实

A11 代码逐项核实：

1. `_cleanup_stale_intent()`（A11 L2611–2622）：
   - L2613–2615：`token = self._mutex_acquire()`，`except StageRefused: return`。
   - L2616–2621：`try: self._cleanup_stale_intent_locked()` → `finally: self._mutex_release(token)`——返回值未被读取、未被检查；函数返回 `None`，释放失败没有任何结果可供调用方读取。
   - 唯一调用方是 `recover()`（A11 L2974），同样不读返回值。
2. `_takeover_lock()`（A11 L2623–2778）：
   - L2705：`finally: self._mutex_release(mutex_token)`——返回值未被读取、未被检查；函数在 `try` 内已 `return True`（L2770），finally 中释放失败仍可能被忽略：接管结果报告成功、共享互斥锁仍遗留。
3. `renew_lease()`（A11 L2780–2897）：
   - L2839：`finally: self._mutex_release(mutex_token)`——返回值未被读取、未被检查；函数在 `try` 内已 `return fencing`（L2837），即使返回 `False`，函数也可能已经返回正常的 fencing 值：续租数据已写入、互斥锁实际未释放、调用方认为续租成功、后续任务获取互斥锁超时。

对照点：`_restore_config()`（A11 L1207–1287）已在 A11 P1-2 修过——finally 里检查返回值（L1272–1281），False 即记 `config_mutex_release_failed` 并拒绝。**该修复本身无问题，但只覆盖了四个生产调用点中的一个。**

全文件核对（生产调用点完整清单，`grep _mutex_release(`，A11）：

| 调用点 | A11 行 | 是否检查返回值 |
|---|---|---|
| `MockScriptRun._restore_config()` | L1277 | 是（A11 P1-2 已修） |
| `DiskClaimStore._cleanup_stale_intent()` | L2621 | 否 |
| `DiskClaimStore._takeover_lock()` | L2705 | 否 |
| `DiskClaimStore.renew_lease()` | L2839 | 否 |

其余 `_mutex_release(` 命中均为测试代码（T129–T131、T135、T142 的工作函数与断言内直接调用）与 `_mutex_release()` 自身定义，不计入生产调用点。**A11 代码中没有第五个生产调用点。**

核实结论：**属实。** 三处释放失败均可能被静默，其中续租与接管两处会把“互斥锁未释放”误报为正常成功。A12 已改：建立统一释放结果处理机制 `_mutex_release_checked(token, context)`（A12 L2477–2496），四个生产调用点全部走统一机制；`_restore_config()` 纳入统一机制，不再留两套规则（A12 L1274）；各调用方按自身语义处置（见第二节）。

## 第二节 修法总览（A11 → A12，共 2 项 P1 补充）

1. **P1-1（互斥锁自身写入失败）：** `_mutex_acquire()` 写/fsync 包进 `try/except OSError`（A12 L2368–2402）；新增 `_cleanup_residual_mutex(fd, token, written)`（A12 L2422–2469）：只允许 inode/dev 一致 + 内容身份确认（空且未写入、或内容可解析且 `owner_pid` 为本进程、`nonce` 为本次创建的 token）时删除残留互斥锁；否则保留现场并报告人工恢复；绝不删他人锁；不重试。注入 `fail_mutex_write_mode`（三档）与 `_mutex_cleanup_hook`（A12 L2210–2215）。新增 T147–T150。
2. **P1-2（统一检查全部 `_mutex_release()` 返回值）：** 新增统一机制 `_mutex_release_checked(token, context)`（A12 L2477–2496）与统一台账 `mutex_release_failures`（A12 L2216–2230）：所有生产调用点只走本函数，释放失败按调用点 context 记账，本函数本身不抛错、不删锁、不重试；处置由各调用方按自身语义决定（见下表）。注入 `fail_mutex_release_contexts`（按 context 模拟释放失败）。新增 T151–T153。

   | 调用点 | 释放失败时的处置（A12） |
   |---|---|
   | `_restore_config()`（已有，纳入统一机制） | 走 `_mutex_release_checked(…, "restore-config")`（A12 L1274）；注入分支同样记入台账（L1268）；False 仍记 `config_mutex_release_failed` 并拒绝、转人工恢复；写操作本身已失败时释放失败只记标志供审计，主异常仍为写失败（行为与 A11 一致） |
   | `renew_lease()` | 续租体改写为结果捕获式（A12 L2928–3011）：原始续租异常优先穿出（释放失败只记台账，不掩盖）；续租成功但释放失败时，以 `StageRefused("续租成功但互斥锁释放失败：续租数据已写入（fencing=…），互斥保护未正常释放，须人工恢复")` 拒绝，消息写明 fencing，**不得返回 fencing 报告续租正常成功**；`renew_count` 不计（`LeaseRenewer` 只在成功返回后才 +1） |
   | `_takeover_lock()` | finally 走统一机制（A12 L2852），失败置 `takeover_mutex_release_failed`（L2767 复位）；`acquire_lock()` 接管后核对标志（A12 L2545–2559）：释放失败即以 `StageRefused("接管互斥锁释放失败：接管成功/失败，但互斥保护未正常释放，须人工恢复")` 拒绝——**接管本身成功但互斥锁未释放 ≠ 接管失败，也 ≠ 正常成功**，两者分开表达 |
   | `_cleanup_stale_intent()` | 返回 `{"acquired": bool, "mutex_release_failed": bool}`（A12 L2743–2762）；释放失败同时记 `last_intent_cleanup_release_failed` 与统一台账；`recover()` 把释放失败记入动作清单 `"intent-cleanup-mutex-release-failed"`（A12 L3146–3151），恢复本身的结果保留 |
   | 续租线程报告路径 | `LeaseRenewer.run()` 已有机制不变：`renew_lease()` 抛出的 `StageRefused` 由线程记入 `error` 并停表；主流程经 `stop_renewal()` 返回的 `(alive, error)` 感知（T151(b) 覆盖）。释放失败不得只记一个局部标志就完事 |

## 第三节 保留项（GT 第十轮已裁定 / 任务书要求）

- **T01–T146 全部保留。** difflib 比对：A12 对 A11 的全部改动只落在第二节所述补丁区域与新增测试；T01–T146 的 317 处 `check()` 调用行在 A12 中全部存在、逐行未变、顺序未变（第 318 项 T13 在 `main()` 里核对输出，两遍均 `T13 PASS`）；新增 19 处 `check()` 调用行（T147–T153，7 个测试编号、19 行调用——每个测试含“未拒绝/未失败”分支断言与外层 `except` 断言）。
- **T102/T113 断言未变。** 内容级比对：除文件头第 3 项“其余保留”一句（“T01–T142”改为“T01–T146”、条目编号随修订点减少而改）外，T102/T113 测试本体逐行未变。GT 第八轮已正式裁定两处改写合理，第九轮、第十轮再次确认保留。
- **T137 三重回滚边界继续如实披露**（水位 `.bak` 三重回滚：锚点不可写即拒绝、历史文件无半推进；T138 同场景锚点不可写断言保留）。
- **Windows 五项待定事项全部保留**（见第七节证据边界）。
- **Linux flock 不得冒充 Windows 命名互斥锁验收。** 本轮互斥锁模拟仍在 Linux flock 上；Windows 命名互斥锁须另行实测验收。
- **首次 S23 FAIL 永久保留**（2026-12-01 14:35，登录 HTTP 200 但 `run_s23_once.py` L162 `login["token"]` 报 KeyError: 'token'；GT 裁定不允许重跑；根因：token 在 HttpOnly session Cookie，脚本 Cookie 名写错且丢响应头）。A9/A10/A11 原始证据不得覆盖、删除或修改。

## 第四节 新增测试 T147–T153（针对真实问题，不凑数）

| 测试 | 针对问题 | 手法 | 关键断言（均通过） |
|---|---|---|---|
| T147 | P1-1：互斥锁写前失败 | `fail_mutex_write_mode = "write-empty"`：写之前即失败，未写入任何字节 | 拒绝消息含“已清理”；互斥锁文件不存在 |
| T148 | P1-1：互斥锁部分写入 | `fail_mutex_write_mode = "write-partial"`：只写前 10 字节即失败，残留截断内容 | 拒绝消息含“人工恢复”；互斥锁文件仍在；残留内容实测无法解析（`json.loads` 抛错），身份确实无法确认 |
| T149 | P1-1：互斥锁 fsync 失败 | `fail_mutex_write_mode = "fsync"`：内容已写全，fsync 失败 | 拒绝消息含“已清理”；互斥锁文件不存在（内容完整且归属本进程本次创建，身份可确认） |
| T150 | P1-1：清理前他进程替换 | `_mutex_cleanup_hook` 在清理核对前 unlink 并重建他人互斥锁（`owner_pid` 999999 / nonce `OTHER-NONCE`），inode 已变；钩子在清理核对与删除之间精确制造替换，不靠随机竞争 | 拒绝消息含“人工恢复”；互斥锁文件仍在；内容仍是他人锁（`owner_pid` 999999、`nonce` `OTHER-NONCE`），未被删除 |
| T151 | P1-2：续租释放失败 | `fail_mutex_release_contexts = {"renew"}`；(a) 直接调 `renew_lease()`；(b) `LeaseRenewer` 线程路径（interval 0.05 秒，`join(timeout=10)` 等线程停表） | (a) 拒绝消息含“续租成功但互斥锁释放失败”“人工恢复”与 `"fencing=1"`；锁文件含 `renew_nonce`（续租数据确实已写入）；互斥锁文件仍在；`renew_mutex_release_failed` 为真；台账 `== ["renew"]`；(b) 线程已退出、`stop_renewal()` 返回的 error 为 `StageRefused` 且含“互斥锁释放失败”；`renew_count == 0`；互斥锁文件仍在；台账 `== ["renew"]` |
| T152 | P1-2：接管释放失败 | `fail_mutex_release_contexts = {"takeover"}`；对 expired-dead 锁（持有者 pid 999999、租约过期、fencing 3）调 `acquire_lock()` | 拒绝消息含“接管互斥锁释放失败”“接管成功”与“人工恢复”；锁已是本运行（`run_id` 一致、fencing 3→4，接管本身成功的结果保留）；互斥锁文件仍在；`takeover_mutex_release_failed` 为真；台账 `== ["takeover"]` |
| T153 | P1-2：意向清理释放失败 | `fail_mutex_release_contexts = {"intent-cleanup"}`；(a) 直接调 `_cleanup_stale_intent()`；(b) 对 expired-dead 锁调 `recover()` | (a) 返回值恰为 `{"acquired": True, "mutex_release_failed": True}`；`last_intent_cleanup_release_failed` 为真；互斥锁文件仍在；台账 `== ["intent-cleanup"]`；(b) 动作清单同时含 `"intent-cleanup-mutex-release-failed"` 与 `"broke-expired-lock"`（释放失败已报告、恢复本身的结果保留） |

## 第五节 模拟运行结果

- 第一遍：153/153 通过，退出码 0（输出头时间 2026-12-02 17:21:52 CST，Python 3.12.3；该遍输出即目录内模拟运行输出文件，36,268 字节）。
- 第二遍：153/153 通过，退出码 0（输出头时间 2026-12-02 17:25:21 CST）。
- 两跑一致性：归一化后（时间戳、进程号、`renew_nonce`、竞争胜者身份、T89 拒绝理由替换为占位符）两份输出完全相同；原始逐行 diff 共 20 行（5 处时变内容 + diff 标记行）：输出头时间行、T89 行、T114 行（墙钟时间戳与接管工作进程 PID）、T128 行（获胜子进程 PID）、T132 行（墙钟时间戳、PID 与 `renew_nonce`）——均为时变内容，不变量（恰 1 获胜、锁一致、无残留）两遍均成立，不是测试结果差异。
- **T89 拒绝理由两跑不同，如实披露：** 第一遍失败方报“认领锁被占用：另一 E 进程正在执行”，第二遍报“D 通过标记 run_id 与本次运行实例不一致”。两条都是失败方可能走到的合法拒绝路径（双审批并发启动 E，失败方先撞上哪一道门禁由竞争时序决定）；两遍断言的不变量——“恰 1 执行、1 拒绝、操作日志 5 行只含一个 run_id”——均成立。T89 是 A6 旧测试，本轮未动（A11 两跑恰好同理由，本轮两跑理由不同，属同一竞争窗口的合法时序差异，不是回归）。
- 假 token 命中：0（两遍输出全文均不含 `SESSION-TEST-PLACEHOLDER` 原文；输出全文仅两处出现 "token" 字样，均为测试描述：T01“无顶层 token”、T09 复现 `login["token"]` KeyError 与已打码 Cookie，无凭据原文；T13 通过）。
- T147–T153 全部通过（见第四节）；验证跑后 ps 复核无残留进程（第二遍结束时 `ps` 瞬时计数 1，立即复核为 0——收尾瞬间未及回收的子进程已退出，无残留 `s23_stageA12` 进程）。

## 第六节 代码与注释一致性核对表

逐项核对模拟代码与修正方案、报告三方表述一致（核对人：MUSE，2026-12-02）：

| 核对项 | 代码位置（A12） | 方案/报告表述 | 一致 |
|---|---|---|---|
| `_mutex_acquire` 写/fsync 包进 `try/except OSError`，失败调残留清理、按结果分别拒绝、不重试 | `_mutex_acquire` L2323–2402（写块 L2368–2402） | 报告第一节（一）、方案第二节 | 是 |
| 残留互斥锁清理：inode/dev 一致 + 内容身份（空且未写入、或可解析且 `owner_pid`/nonce 为本进程本次创建）才删，否则保留 | `_cleanup_residual_mutex` L2422–2469 | 报告第一节（一）、方案第二节 | 是 |
| 互斥锁身份核对按 `owner_pid/nonce/at` 重写，未生搬 claim.lock 的 `run_id/fencing` 字段 | `_cleanup_residual_mutex` L2450–2462 | 报告第一节（一）、方案第二节 | 是 |
| 统一释放机制：所有生产调用点只走 `_mutex_release_checked`，失败记统一台账，本函数不抛错、不删锁、不重试 | `_mutex_release_checked` L2477–2496；`_note_mutex_release_failure` L2471–2475；`__init__` L2216–2230 | 报告第一节（二）、方案第三节 | 是 |
| 生产调用点完整清单：`_restore_config` / `_cleanup_stale_intent` / `_takeover_lock` / `renew_lease`，无第五处 | `_restore_config` L1274；`_cleanup_stale_intent` L2759；`_takeover_lock` L2852；`renew_lease` L2998；grep 核对见第一节（二） | 报告第一节（二）、方案第三节 | 是 |
| `_restore_config` 纳入统一机制，注入分支同样记台账；写失败时释放失败只记标志、不掩盖主异常 | `_restore_config` L1266–1290 | 报告第二节、方案第三节 | 是 |
| 续租：原始异常优先；续租成功但释放失败时拒绝并写明 fencing，不得返回 fencing 报成功；`renew_count` 不计 | `renew_lease` L2928–3011 | 报告第二节、方案第三节 | 是 |
| 接管：释放失败置标志，`acquire_lock` 核对后拒绝；接管成功与释放失败分开表达 | `_takeover_lock` L2764–2862（finally L2852）；`acquire_lock` L2545–2559 | 报告第二节、方案第三节 | 是 |
| 意向清理返回结果字典；`recover()` 把释放失败记入动作清单，恢复结果保留 | `_cleanup_stale_intent` L2743–2762；`recover()` L3146–3151 | 报告第二节、方案第三节 | 是 |
| 续租线程经 `LeaseRenewer.error` / `stop_renewal()` 感知释放失败 | `LeaseRenewer.run()` 未改（已有机制）；T151(b) L8384–8447 | 报告第二节、方案第三节 | 是 |
| T150 钩子在清理核对与删除之间精确替换路径，不靠随机竞争 | `_mutex_cleanup_hook` L2437–2440；T150 L8347–8382 | 报告第四节、方案第五节 | 是 |
| T102/T113 断言未变 | T102、T113 `check()` 行逐行未变（仅文件头保留项一句随 T01–T146 改写） | 报告第三节、方案第六节 | 是 |
| 新增钩子/注入标志仅测试用，真实脚本里不存在 | `fail_mutex_write_mode` L2214、`_mutex_cleanup_hook` L2215、`fail_mutex_release_contexts` L2230、`mutex_release_failures` L2221 | 报告第四节、方案第七节 | 是 |
| 输出头标题与范围声明为 A12/153 | `main()` L8760 起、范围声明 | 报告第五节 | 是 |

## 第七节 证据边界（模拟能证明什么、不能证明什么）

- **模拟证明的是模拟逻辑，不能升级为真实脚本安全验收通过。** 153/153 是 `MockScriptRun`（模拟）通过，不是真实修改后的 `run_s23_once.py` / `app.py` 通过。B/C/D/E 继续冻结，须另行批准。
- **模拟密钥均由固定测试种子派生，不是真实批准密钥。** 审批签名、信任根、D 标记、E 审批均为测试固件；真实批准密钥须另行登记核对。
- **PROTECTED_DIR 与 EXPECTED_DIGEST 仍是待部署确认的参数。** 模拟内为固定测试值；真实部署值须现场确认。
- **`/api/overview` 真实响应字段仍待确认。** D 阶段实测时以真实 overview 字段核对，不得用占位字段代核。
- **Windows 五项待定事项仍待实施验收：** (1) 命名互斥锁替代 Linux flock 的真实验收；(2) ACL/Owner 现场核对（164 对象清单）；(3) Event Log 来源注册；(4) 服务账户创建与权限（交互式设密）；(5) 正式库 `.bak` 回滚边界依赖锚点 ACL 的现场核实。
- **flock 只在 Linux 模拟环境可用。** Windows 下须用命名互斥锁重做验收，本模拟不冒充。
- **身份核验删除只约束协作进程。** 非协作进程直接改目录/锁文件仍须 ACL 防护；模拟内的“偷锁”夹具模拟的是有写权限的攻击者/另一进程，不是无权限者。
- **统一机制只约束“生产调用点走 `_mutex_release_checked`”这一约定。** 模拟内已 grep 全文件核对（生产调用点恰 4 处，无第五处）；真实脚本落地时须以静态检查强制执行该约定，模拟本身不能保证真实代码不绕开它。
- **测试工作函数直接调 `_mutex_release()` 不计入生产清单。** A9/A11 的跨进程工作函数（T128/T131/T133/T135/T144 竞争方）为测试代码，直接调原语是测试手段，不是生产调用点遗漏。
- **T133 多进程竞争胜者身份是非确定性的。** 断言只要求“恰 1 获胜”，不绑定胜者身份。
- **T128/T114/T132 的锁字典内嵌时间戳、PID、`renew_nonce` 是非确定性的。** 两遍归一化后逐行一致；断言只要求“恰 1 获胜”与锁一致，不绑定具体值。
- **T89 失败方的拒绝理由是非确定性的**（见第五节）：两条合法拒绝路径由竞争时序决定；断言只要求“恰 1 执行、1 拒绝”，不绑定拒绝理由。
- **替换前复核与 `os.replace` 之间仍只隔一个系统调用，写后复核能检出但只能报人工恢复**（A10 已披露，本轮不变）。
- **GT 第十轮两项 P1 主张全部属实。** 本轮无路径纠正项；第一节的核实结论即 GT 原文主张的逐行证据。

## 第八节 交付物与 SHA-256（本轮）

| # | 文件 | 字节数 | SHA-256 |
|---|---|---|---|
| 1 | `S23-stageA12-技术调查报告-修订版.md`（本文件） | 见 SHA-256 清单文件 | 见 SHA-256 清单文件 |
| 2 | `s23_stageA12_simulation.py` | 8804 行（见清单） | 见 SHA-256 清单文件 |
| 3 | `模拟运行输出-修订版-2026-12-02.txt` | 36268 | 见 SHA-256 清单文件 |
| 4 | `S23-stageA12-最小修正方案-修订版.md` | 见 SHA-256 清单文件 | 见 SHA-256 清单文件 |
| 5 | `SHA-256清单-A12-2026-12-02.txt` | 以清单文件自身为准（清单不自含） | 清单不记录自身哈希；定稿版 SHA-256 见交接记录，收到后可直接对本文件复算核对 |
| 6 | `S23-stageA12-A11到A12修订Diff.md` | 见 SHA-256 清单文件 | 见 SHA-256 清单文件 |

说明：本报告自身的最终字节数与 SHA-256 见 SHA-256 清单文件——文件无法自含自身定稿哈希，本报告一行不填数值（A9 已废止“填入前一版实测值”的做法，该值是填入前版本的值、不是定稿值，不得引用）。模拟代码 SHA-256 由 MUSE 两次独立复算一致（补丁后与模拟运行后各一次）；输出文件 SHA-256 由 MUSE 对目录内第一验证跑输出实测（36,268 字节，见第五节）。

A11 六份原始证据复算未改动：报告 `80d5d380f0f572f8fc68586a8e7a32468fc46dae32401ca59d4e01c0165d6894`（18,964 字节）、模拟 `4093ce830338735492483703074c5208a868fd431f48a4fc965a9593c3cc824b`（434,482 字节）、输出 `4ba448dc4ad935cca5e656a50db9314961473a6ef5916cd502c7e6e0a2d64344`（35,580 字节）、修正方案 `9899ef4f4f4f6bc77b18f733d5c0a639b788f5baa893452a8c697f9ba98e6147`（17,347 字节）、Diff `0173801a64b24a1d0d89c9f7cfcbcba205b96e0d86b80f512aacac38abebd762`（10,075 字节）、清单 `fa9d56bd8a5743d3267aee5924333aa34abde1369c609b21cdd4e32942e6ae64`（清单本身不自含哈希）。A11 目录 `S23-stageA11/` 内无任何文件被改动。

A10 六份原始证据复算未改动：报告 `0f6500a5a4108259b4f8235973e3bb2803ab7e719d8d28bc41d93d717cf4f19a`（23,457 字节）、模拟 `cbff4b1e4bd8b56712ba6af6c9927a3bb91f85c70a870810e76cc99c301ae405`（413,692 字节）、输出 `7356c3a891388c9d67f6f52814219a31942126fa0bfb5a1e872b1247917739c0`（34,481 字节）、修正方案 `b57548f082d61e48d01f71764bc1c10ec4c4ad7929a371b7ac26efee7944397f`（11,675 字节）、Diff `94d5001bae09ef08485bb82573078ac9c8803b6ff896c13817387a09be0d3cad`（10,062 字节）、清单 `d46ab4333936e3c6b4a7dd2713af5ebc0fd36321218a17217a74165843fa2d15`（4,655 字节）。A10 目录 `S23-stageA10/` 内无任何文件被改动。

A9 六份原始证据复算未改动：报告 `c17e61a2205fff1c1a2b0dfa9d0ee7eef2ef4bc545982c4fcc3ecbe5fe25d073`（85,688 字节）、模拟 `79abc135bdd0c145ce8a7e8ef39c755e003cf03bb1202dd345c77b2b1b2e1f4d`（391,953 字节）、输出 `090348fb8675ffb656d08e102826324128540c4aed9e9ad8a47a5a48a39bd3fe`（33,411 字节）、修正方案 `7f942e5dc49d7b2942868129328d93ee3f1a9700e28ae03470e0116bcd8a4fee`（187,988 字节）、Diff `01c0a30df0620fbf7c7103689e53be77c5447ff00b756be2276bd0a5efbe9f74`（27,730 字节）、清单 `0822d3b032f30b72130d49f55195a25ef1eb76e370774adb7ed3e6f0ee6feb0e`（清单本身不自含哈希）。A9 目录 `S23-stageA9/` 内无任何文件被改动。

## 第九节 未做的事

- 未改真实项目文件；未启动任何服务；未连正式数据库；未执行 WAL/备份/恢复。
- 未发 GT、未上传 GitHub（父代理接手）。
- 未动 A2–A11 任何原始证据；未动调度中心 Issue；未改台账。
- 未验证 Windows 命名互斥锁、未做现场 ACL 核对、未做真实脚本验收（B/C/D/E 冻结）。
