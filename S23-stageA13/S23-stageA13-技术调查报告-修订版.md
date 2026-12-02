# S23 A13 技术调查报告（修订版）

- 审查对象：A12 固定提交 `9e086d3293a5b8aea53473b9e0bcc124679d4dbd`，路径 `S23-stageA12/`；本次 A13 修订模拟代码 `s23_stageA13_simulation.py`，155 项测试。
- 修订依据：GT 第十一轮 A12 独立审查（2026-12-02 20:02，用户贴回全文）。A12 六份交付物全部核实，SHA-256 独立复算 6/6 一致（首次 6/6 含清单本身），153/153 模拟结果接受；T01–T142 与 A11 对应测试代码区间逐字节一致、T143–T146 保留、T147–T153 通过；P1-1 残留清理主体通过、P1-2 统一释放封装主体通过、renew_lease 与 _takeover_lock 通过；但发现两个新问题，整体暂缓签署，增加 A13 两项 P1 补充。GT 本轮最重要的结论：不能因为 153/153 全通过就忽略测试本身可能存在的错误预期，T153 正是需要纠正的例子。
- 本次工作性质：只做技术方案、模拟代码和纯模拟测试。严禁改真实项目文件、启动服务、连正式数据库、执行 WAL/备份/恢复。A12 六份原始证据未动（SHA 已复算，见第八节）；A9/A10/A11 原始证据同样未动。
- 运行：`python3 -B s23_stageA13_simulation.py`，两遍均为 155/155 通过、退出码 0。

## 第一节 逐项核实结论（先核实、后落方案）

本节逐项核实 GT 第十一轮两项 P1 补充主张对照 A12 模拟代码原文的结果。核实方法：直接读 A12 模拟代码（`S23-stageA12/s23_stageA12_simulation.py`，8,804 行）对应行，不依赖任务书转述；另以 `grep` 全文件核对 `os.write(fd, …)` 调用点与全部 `recover()` 定义。结论先行：**两项主张全部属实，无不属实项；T153(b) 断言问题属实。**

### （一）P1-1：`_mutex_acquire()` 的 `os.write()` 无短写检查——属实

A12 代码 `DiskClaimStore._mutex_acquire()`（L2323 起，写块 L2368–2402）：

```python
written = os.write(fd, payload)
if self.fail_mutex_write_mode == "fsync":
    raise OSError("模拟互斥锁文件 fsync 失败")
os.fsync(fd)
```

全文件 `grep` 核实：`written == len(payload)` 在 A12 全文件 **0 命中**；`written == 0` 只出现在两处残留清理核对（`_cleanup_residual_mutex` L2455、`_cleanup_residual_lock` L2641），均不是写后长度检查。A12 L2380 另有一处注入分支 `written = os.write(fd, payload[:10])`，但其后立即 `raise OSError`，不是静默短写路径——真正的静默短写（只写部分字节、不抛异常、fsync 正常完成）没有任何检查会捕获。

后果链（已核实）：`written` 只有在注入分支 `write-partial` 里才被 `_cleanup_residual_mutex(fd, token, written)` 读到；正常路径 `written` 被赋值后从未被读取。静默短写时函数照常 `os.fsync(fd)`、`os.close(fd)`、`return token`，宣称成功取得互斥锁，但锁文件是截断 JSON。下一进程在 `FileExistsError` 分支读该文件时 `json.loads` 抛错被 `except Exception` 捕获，置 `stale=False, dead=False`，自旋至超时拒绝（A12 L2340–2355）；释放时 `_mutex_release()` 同样解析失败返回 `False`。即一次静默短写可把互斥锁置于持续不可用状态——fail-closed，不会造成两个进程同时进入临界区，但会阻断续租、接管、配置恢复与意向清理。

A13 已改：`os.write()` 后立即检查 `written != len(payload)`，一律按写入失败处理，抛 `OSError("互斥锁文件短写：实际写入 %d 字节，请求 %d 字节")`，走现有 `except OSError → _cleanup_residual_mutex()` 身份核验清理流程（A13 L2408–2430）；截断内容无法解析、身份无法确认时保留现场、报告人工恢复；绝不返回 token。见第二节。

附带发现（不在本次修法范围内，如实披露，不冒充已修）：A12 全文件另有两处 `os.write(fd, …)` 同样无长度检查——`acquire_lock()` 的认领锁写入（A12 L2589，`written = os.write(fd, payload)`，其后只检查 `fail_lock_write_mode == "fsync"`）与 `_takeover_lock()` 的意向写入（A12 L2814，`os.write(fd, json.dumps(intent, …))`，返回值直接丢弃）。GT 第十一轮只要求修 `_mutex_acquire()` 的短写检测，本轮未动这两处；它们仍是残留风险，留待 GT 另行任务或 B 阶段处理，不得把本轮说成“全部写点已加短写检测”。

### （二）P1-2：`recover()` 只检查 `mutex_release_failed`、不检查 `acquired`，失败后仍删除 `claim.lock`——属实

A12 代码 `DiskClaimStore.recover()`（L3131 起，意向清理 L3146–3151）：

```python
cleanup_result = self._cleanup_stale_intent()
if cleanup_result.get("mutex_release_failed"):
    # A12 P1-2：意向清理的互斥锁释放失败记入动作清单，不得静默；
    # 清理本身的结果不受影响（见 _cleanup_stale_intent）。
    actions.append("intent-cleanup-mutex-release-failed")
intent_path = self.lock_path + ".takeover"
try:
    fd = os.open(intent_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    ...
    os.unlink(self.lock_path)
    actions.append("broke-expired-lock")
```

核实点逐项：

1. **不检查 `acquired`，属实。** `recover()` 内 `cleanup_result.get("acquired")` 全函数 0 命中。`_cleanup_stale_intent()`（A12 L2743–2762）明确返回 `{"acquired": False, "mutex_release_failed": False}` 的路径：`_mutex_acquire()` 抛 `StageRefused`（互斥锁已被其他进程持有、获取超时）时 `except StageRefused: return {"acquired": False, …}`，清理未执行。此时 `recover()` 仍继续创建接管意向并 `os.unlink(self.lock_path)`，等于在没有取得共享互斥锁的情况下继续进行锁恢复操作。
2. **释放失败后仍删除 `claim.lock`，属实。** `mutex_release_failed=True` 时只 `actions.append("intent-cleanup-mutex-release-failed")`，随后无任何 `return`、无任何分支阻断，控制流直接落入意向创建与 `os.unlink(self.lock_path)`。释放失败可能意味着互斥锁文件已被其他进程替换、当前进程不再拥有该互斥锁、另一进程可能已进入临界区，此时删除 `claim.lock` 是不安全的。
3. **全部 `recover()` 分支已排查，无绕过安全门的路径遗漏（本轮修法后复核，见第二节）。** 全文件 `def recover` 共两处：`DiskClaimStore.recover()`（A12 L3131，唯一调用 `_cleanup_stale_intent()` 并删除 `claim.lock` 的恢复入口）与 `WatermarkHistory.recover()`（A12 L3840，水位历史链 `.bak` 恢复，不调用 `_cleanup_stale_intent()`、不碰 `claim.lock`、不碰互斥锁，不是本安全门的绕过路径）。另有 `WatermarkStore.recover_temp()`（A12 L3594）只删水位 `.tmp`，同样不碰 `claim.lock` 与互斥锁。`DiskClaimStore.recover()` 内除意向清理后的主路径外无第二条 `os.unlink(self.lock_path)`；`_takeover_lock()` 与 `acquire_lock()` 的锁替换走 `os.replace` 接管路径，不经过 `recover()` 的安全门，也不属于 `recover()` 分支（其释放失败已由 A12 的 `takeover_mutex_release_failed` 标志与 `acquire_lock()` 核对处理，T152 覆盖）。

A13 已改：在 `recover()` 内设前置安全门（A13 L3193–3208）：`acquired=False` 或 `mutex_release_failed=True` 时立即停止恢复，不得删除 `claim.lock`；只有 `acquired=True` 且 `mutex_release_failed=False` 才允许继续后续恢复。见第二节。

### （三）T153(b) 断言问题——属实；GT 明令修订断言

A12 测试 T153（L8485–8537），(b) 子情形（L8521–8530）：

```python
store153b.fail_mutex_release_contexts = {"intent-cleanup"}
actions153b = store153b.recover()
sub_ok153b = ("intent-cleanup-mutex-release-failed" in actions153b
              and "broke-expired-lock" in actions153b
              and store153b.last_intent_cleanup_release_failed)
```

核实：旧断言同时要求 `"intent-cleanup-mutex-release-failed"` 与 `"broke-expired-lock"` 并存，即把“互斥保护释放失败后仍然删除过期锁”当成了正确结果。GT 第十一轮裁定这是测试本身的错误预期，须纠正断言，不是篡改历史测试。本轮按 GT 明令修订，旧断言、新断言、改动理由单列如下（改动本身交 GT 第十二轮审查裁定）：

| 项 | 内容 |
|---|---|
| 旧断言（A12 T153(b)，L8523–8524） | `"intent-cleanup-mutex-release-failed" in actions153b and "broke-expired-lock" in actions153b and store153b.last_intent_cleanup_release_failed` |
| 新断言（A13 T153(b)） | `"intent-cleanup-mutex-release-failed" in actions153b and "recover-refused-mutex-release-failed" in actions153b and "broke-expired-lock" not in actions153b and before153b == after153b and os.path.exists(store153b.lock_path) and store153b.last_intent_cleanup_release_failed`（`before153b`/`after153b` 为 recover() 前后 `claim.lock` 文件内容的逐字节比对） |
| 改动理由 | GT 第十一轮裁定：释放失败后继续删除 `claim.lock` 是不安全行为，旧断言把该行为标为正确，是错误预期；新断言要求释放失败须同时记入原失败标记与新增拒绝标记、不得出现 `broke-expired-lock`、原始 `claim.lock` 逐字节保留。直接清理子情形 (a) 的返回值与台账断言未变（`_cleanup_stale_intent()` 本身未改）。 |
| 新增子情形 (c) | 获取失败路径：`_cleanup_stale_intent()` 返回 `acquired=False` 时，`recover()` 须记 `"recover-refused-mutex-not-acquired"`、`"broke-expired-lock"` 不得出现、`claim.lock` 与互斥锁文件逐字节保留。 |

T102/T113 断言未变（见第三节与 Diff）。

## 第二节 修法总览（A12 → A13，共 2 项 P1 补充）

1. **P1-1（互斥锁短写检测）：** `_mutex_acquire()` 写块内，`os.write()` 后立即检查长度（A13 L2408–2430）：新增注入档 `"write-short"`（只写前 10 字节且不抛异常，模拟静默短写）；正常写与短写注入均走同一长度检查 `written != len(payload)` → 抛 `OSError`（消息含“短写”与实际/请求字节数）→ 现有 `except OSError` 调 `_cleanup_residual_mutex(fd, token, written)` 身份核验清理；截断内容无法解析时清理返回 `False`，拒绝消息含“人工恢复”、残留保留。检查点在 `fsync` 注入分支之前：短写不走到 `fsync`，更不返回 token。`_cleanup_residual_mutex()` 本身未改（A12 的身份核实规则继续适用：inode/dev 一致 + 内容身份——空且未写入、或可解析且 `owner_pid`/nonce 为本进程本次创建——才删，否则保留）。新增 T154。
2. **P1-2（`recover()` 互斥锁安全门）：** `DiskClaimStore.recover()` 在 `_cleanup_stale_intent()` 返回后立即设门（A13 L3193–3208），两条拒绝路径均 `return actions`：
   - `acquired=False`：动作清单追加 `"recover-refused-mutex-not-acquired"`，立即返回。不得创建接管意向、不得删除 `claim.lock`、不得清理 `.tmp`。
   - `mutex_release_failed=True`：动作清单追加 `"intent-cleanup-mutex-release-failed"`（原有失败记录保留，不得静默）与 `"recover-refused-mutex-release-failed"`，立即返回。不得删除 `claim.lock`。
   - 只有 `acquired=True` 且 `mutex_release_failed=False` 才继续原有后续恢复（意向创建、二次确认、`os.unlink(self.lock_path)` 记 `"broke-expired-lock"`、`.tmp` 清理）。安全门之后的主路径代码逐行未变。
   - 设计说明（交 GT 第十二轮裁定）：安全门拒绝时 `.tmp` 清理也被一并停止——`recover()` 的 `.tmp` 清理在函数末尾、与删锁同一返回路径上，GT 要求“立即停止恢复”，本轮按最严的 fail-closed 解读执行：拒绝后全部现场保留，`.tmp` 留待下次成功取得互斥锁后的恢复处理；这不是删锁行为本身，但本轮不替 GT 放宽“立即停止”的范围。另：拒绝时动作清单记的是专用拒绝标记，`recover()` 本身返回动作清单、不直接打印“人工恢复”字面文本——调用方凭拒绝标记转人工恢复（见第七节“与 GT 字面要求的差距”一节，本轮如实披露、不冒充字面满足）。
   - 全分支复核：`DiskClaimStore.recover()` 是唯一受门约束的入口；`WatermarkHistory.recover()` 与 `WatermarkStore.recover_temp()` 不碰互斥锁与 `claim.lock`，不是绕过路径；`recover()` 内唯一 `os.unlink(self.lock_path)` 在安全门之后（A13 L3218），门前无任何删锁路径。新增 T155，T153 按第一节（三）修订。

## 第三节 保留项（GT 第十一轮已裁定 / 任务书要求）

- **T01–T152 全部保留。** difflib 比对：A13 对 A12 的全部改动只落在第二节所述补丁区域与新增测试；T01–T152 的 333 处 `check()` 调用行在 A13 中全部存在、逐行未变、顺序未变（第 334 项 T13 在 `main()` 里核对输出，两遍均 `T13 PASS`）；T153 修订 2 处 `check()` 调用行（本体改写，见第一节（三））；新增 4 处 `check()` 调用行（T154、T155 各 2 行：本体断言与外层 `except` 断言）。
- **T102/T113 断言未变。** 内容级比对：T102、T113 测试本体逐行未变（A12 L6480–6550 与 A13 L6538–6608、A12 L6850–6920 与 A13 L6908–6978 逐行一致，仅因前方补丁行数整体后移 58 行）。GT 第八轮已正式裁定两处改写合理，第九、十、十一轮再次确认保留。
- **T153 修订是 GT 明令的断言纠正，不是篡改历史测试。** 旧断言、新断言、改动理由单列于第一节（三），交 GT 第十二轮审查裁定；A12 原始证据（旧断言原文）仍在 `S23-stageA12/` 内冻结保留，可随时对照。
- **T137 三重回滚边界继续如实披露**（水位 `.bak` 三重回滚：锚点不可写即拒绝、历史文件无半推进；T138 同场景锚点不可写断言保留）。
- **Windows 五项待定事项全部保留**（见第七节证据边界）。
- **Linux flock 不得冒充 Windows 命名互斥锁验收。** 本轮互斥锁模拟仍在 Linux flock 上；Windows 命名互斥锁须另行实测验收。
- **首次 S23 FAIL 永久保留**（2026-12-01 14:35，登录 HTTP 200 但 `run_s23_once.py` L162 `login["token"]` 报 KeyError: 'token'；GT 裁定不允许重跑；根因：token 在 HttpOnly session Cookie，脚本 Cookie 名写错且丢响应头）。A9/A10/A11/A12 原始证据不得覆盖、删除或修改。

## 第四节 新增与修订测试 T153–T155（针对真实问题，不凑数）

| 测试 | 针对问题 | 手法 | 关键断言（均通过） |
|---|---|---|---|
| T153（修订） | P1-2：意向清理释放/获取失败后 `recover()` 仍删锁；旧断言把该行为标为正确 | (a) 直接调 `_cleanup_stale_intent()`（注入 `{"intent-cleanup"}`），返回值与台账断言不变；(b) 对 expired-dead 锁（持有者 pid 999999、租约过期、fencing 1）调 `recover()`，释放失败注入；(c) 伪造存活持有者的互斥锁（`owner_pid` 为本进程、`at` 为当前，不陈旧、不死亡），`_cleanup_stale_intent()` 获取互斥锁须超时拒绝（5 秒）返回 `acquired=False`，不靠另一进程、确定性制造获取失败 | (a) 返回值恰为 `{"acquired": True, "mutex_release_failed": True}`，台账 `== ["intent-cleanup"]`；(b) 动作清单同时含 `"intent-cleanup-mutex-release-failed"` 与 `"recover-refused-mutex-release-failed"`，不含 `"broke-expired-lock"`，`claim.lock` 前后逐字节相同、文件仍在；(c) 动作清单含 `"recover-refused-mutex-not-acquired"`，不含 `"broke-expired-lock"`，`claim.lock` 与互斥锁文件前后逐字节相同、均仍在 |
| T154 | P1-1：静默短写无检查 | (a) `fail_mutex_write_mode = "write-short"`：只写前 10 字节且不抛异常；(b) 对照：无注入时正常写全 | (a) 拒绝消息含“短写”与“人工恢复”；互斥锁文件仍在；残留恰 10 字节、内容无法解析（`json.loads` 抛错），身份确实无法确认；无 token 返回；(b) 返回 token，锁文件内容可解析且 `owner_pid`/`nonce` 与 token 一致，释放后无残留——长度检查不误伤正常完整写入 |
| T155 | P1-2：独立进程持互斥锁期间 `recover()` 的竞争 | 真实子进程（fork，复用 `_a9_mutex_holder_worker`）持互斥锁后，父进程对 expired-dead 的 `claim.lock` 调 `recover()`；持有者放行后须能正常释放 | 动作清单含 `"recover-refused-mutex-not-acquired"`，不含 `"broke-expired-lock"`；原始 `claim.lock` 前后逐字节相同；互斥锁文件前后逐字节相同，内容 `owner_pid` 为持有者进程、`nonce` 为持有者 token；持有者放行后释放消息为 `("released", pid, True)`，无残留。不得用线程代替进程 |

## 第五节 模拟运行结果

- 第一遍：155/155 通过，退出码 0（输出头时间 2026-12-02 20:12:28 CST，Python 3.12.3；该遍输出即目录内模拟运行输出文件，36,633 字节）。
- 第二遍：155/155 通过，退出码 0（输出头时间 2026-12-02 20:16:09 CST）。
- 两跑一致性：归一化后（时间戳、进程号、`renew_nonce`、竞争胜者身份、T89 拒绝理由替换为占位符）两份输出完全相同；原始逐行 diff 共 32 行（统一 diff 格式 32 行：4 处时变内容（每处 2 行正文）加头部与上下文行）——均为时变内容，不变量（恰 1 获胜、锁一致、无残留）两遍均成立，不是测试结果差异。
- **作废跑说明（执行过程如实记录）：** 本轮曾先跑两遍（155/155、退出码 0），随后为把 `main()` 范围声明补上 A13 两项（“互斥锁短写检测与 recover() 互斥锁安全门”，此前范围声明只列到 A12 的两项、标题与汇总已是 A13/155），改了模拟代码 1 行，该两遍随即作废、未作交付依据；最终代码重新跑两遍（即本节第一、二遍），交付的模拟运行输出为最终代码的第一遍。作废跑未删除任何文件、未改动 A12 证据。
- 假 token 命中：0（两遍输出全文均不含 `SESSION-TEST-PLACEHOLDER` 原文；输出全文仅两处出现 "token" 字样，均为测试描述：T01“无顶层 token”、T09 复现 `login["token"]` KeyError 与已打码 Cookie，无凭据原文；T13 通过）。
- T153–T155 全部通过（见第四节）；验证跑后 ps 复核无残留进程（验证跑后 ps 复核无残留 python 模拟进程（`ps aux | grep "[p]ython3 -B s23_stageA13"` 无命中；pgrep 曾只命中执行检查的 shell 本身，已排除））。

## 第六节 代码与注释一致性核对表

逐项核对模拟代码与修正方案、报告三方表述一致（核对人：MUSE，2026-12-02）：

| 核对项 | 代码位置（A13） | 方案/报告表述 | 一致 |
|---|---|---|---|
| `_mutex_acquire` 写后立即检查 `written != len(payload)`，短写抛 `OSError` 走现有 `except → _cleanup_residual_mutex()`，不 fsync、不返回 token | `_mutex_acquire` L2347–2444（写块 L2396–2430，检查 L2417–2425） | 报告第一节（一）、方案第二节 | 是 |
| 短写注入档 `"write-short"`：只写前 10 字节且不抛异常 | `_mutex_acquire` L2408–2413；`__init__` L2233–2236 | 报告第二节、方案第二节 | 是 |
| 残留互斥锁清理规则未改：inode/dev 一致 + 内容身份（空且未写入、或可解析且 `owner_pid`/nonce 为本进程本次创建）才删，否则保留 | `_cleanup_residual_mutex` L2463–2511 | 报告第一节（一）、方案第二节 | 是 |
| `recover()` 前置安全门：`acquired=False` 与 `mutex_release_failed=True` 各记拒绝标记并立即返回，不得删锁、不得建意向、不得清 `.tmp` | `recover()` L3172–3235（安全门 L3193–3208） | 报告第一节（二）、方案第三节 | 是 |
| 安全门之后主路径逐行未变：唯一 `os.unlink(self.lock_path)` 在门后 | `recover()` L3218 | 报告第二节、方案第三节 | 是 |
| `WatermarkHistory.recover()` 与 `WatermarkStore.recover_temp()` 不碰互斥锁与 `claim.lock`，不是绕过路径 | `recover_temp` L3652；`WatermarkHistory.recover` L3898 | 报告第一节（二）、方案第三节 | 是 |
| T153 修订：释放失败路径新断言（两标记 + 无 `broke-expired-lock` + 锁逐字节保留）；获取失败路径新增子情形 (c)；直接清理 (a) 未变 | T153 L8543–8652 | 报告第一节（三）、方案第五节 | 是 |
| T154 短写测试：拒绝消息含“短写”与“人工恢复”、残留 10 字节不可解析；正常写全对照 token/身份/释放均正常 | T154 L8655–8717 | 报告第四节、方案第五节 | 是 |
| T155 竞争测试：真实子进程持锁（fork，`_a9_mutex_holder_worker`），`recover()` 拒绝删锁、竞争进程锁状态与原始锁文件完整、持有者可正常释放 | T155 L8719–8779 | 报告第四节、方案第五节 | 是 |
| T102/T113 断言未变（本体逐行一致，仅行号后移 58 行） | T102、T113 `check()` 行逐行未变 | 报告第三节、方案第六节 | 是 |
| 新增钩子/注入标志仅测试用，真实脚本里不存在 | `fail_mutex_write_mode` L2238（含 `"write-short"`）、`fail_mutex_release_contexts` | 报告第四节、方案第七节 | 是 |
| 输出头标题与范围声明为 A13/155 | `main()` L9002 起、范围声明 L9005–9019 | 报告第五节 | 是 |
| 安全门拒绝时动作清单记专用拒绝标记、`.tmp` 一并停止（设计说明交 GT 裁定）；`recover()` 不直接打印“人工恢复”字面文本 | `recover()` L3193–3208；报告第二节、第七节 | 报告第二节、方案第三节 | 是（差距已披露，见第七节） |

## 第七节 证据边界（模拟能证明什么、不能证明什么）

- **模拟证明的是模拟逻辑，不能升级为真实脚本安全验收通过。** 155/155 是 `MockScriptRun`（模拟）通过，不是真实修改后的 `run_s23_once.py` / `app.py` 通过。B/C/D/E 继续冻结，须另行批准。
- **模拟密钥均由固定测试种子派生，不是真实批准密钥。** 审批签名、信任根、D 标记、E 审批均为测试固件；真实批准密钥须另行登记核对。
- **PROTECTED_DIR 与 EXPECTED_DIGEST 仍是待部署确认的参数。** 模拟内为固定测试值；真实部署值须现场确认。
- **`/api/overview` 真实响应字段仍待确认。** D 阶段实测时以真实 overview 字段核对，不得用占位字段代核。
- **Windows 五项待定事项仍待实施验收：** (1) 命名互斥锁替代 Linux flock 的真实验收；(2) ACL/Owner 现场核对（164 对象清单）；(3) Event Log 来源注册；(4) 服务账户创建与权限（交互式设密）；(5) 正式库 `.bak` 回滚边界依赖锚点 ACL 的现场核实。
- **flock 只在 Linux 模拟环境可用。** Windows 下须用命名互斥锁重做验收，本模拟不冒充。
- **身份核验删除只约束协作进程。** 非协作进程直接改目录/锁文件仍须 ACL 防护；模拟内的“偷锁”夹具模拟的是有写权限的攻击者/另一进程，不是无权限者。
- **短写检查只约束 `_mutex_acquire()` 这一处写点。** 模拟内已 grep 全文件核对（`os.write(fd, …)` 共 5 处：互斥锁写 2 处——正常写与注入写，均过同一长度检查；认领锁写 2 处、意向写 1 处未加检查，见第一节（一）附带发现）；真实脚本落地时须以静态检查强制执行该约定，模拟本身不能保证真实代码不绕开它。
- **安全门只约束 `DiskClaimStore.recover()` 这一入口。** 真实脚本落地时须以静态检查确认无第二条删锁路径绕过本门，模拟本身不能保证真实代码不绕开它。
- **与 GT 字面要求的差距（本轮如实披露，交 GT 第十二轮裁定）：** GT 第七节第 5 点要求失败时“明确报告人工恢复”。本轮实现：短写路径的拒绝消息字面含“人工恢复”（T154 已断言）；`recover()` 安全门拒绝时，动作清单记的是专用拒绝标记（`"recover-refused-mutex-not-acquired"` / `"recover-refused-mutex-release-failed"`，另保留 `"intent-cleanup-mutex-release-failed"`），`recover()` 本身不直接打印“人工恢复”字面文本，调用方凭拒绝标记转人工恢复。报告第二节已把该设计说明写明，不冒充字面满足；是否须在动作清单里另加字面标记，由 GT 第十二轮裁定。
- **安全门拒绝时 `.tmp` 一并停止，是本轮对“立即停止恢复”的最严解读，交 GT 裁定。** `.tmp` 清理本身不删锁；若 GT 认为 `.tmp` 清理可继续，本轮设计须调整（见第二节）。
- **T133 多进程竞争胜者身份是非确定性的。** 断言只要求“恰 1 获胜”，不绑定胜者身份。
- **T128/T114/T132 的锁字典内嵌时间戳、PID、`renew_nonce` 是非确定性的。** 两遍归一化后逐行一致；断言只要求“恰 1 获胜”与锁一致，不绑定具体值。
- **T89 失败方的拒绝理由是非确定性的**（见 A12 报告第五节）：两条合法拒绝路径由竞争时序决定；断言只要求“恰 1 执行、1 拒绝”，不绑定拒绝理由。
- **替换前复核与 `os.replace` 之间仍只隔一个系统调用，写后复核能检出但只能报人工恢复**（A10 已披露，本轮不变）。
- **GT 第十一轮两项 P1 主张全部属实。** 本轮无路径纠正项；第一节的核实结论即 GT 原文主张的逐行证据。

## 第八节 交付物与 SHA-256（本轮）

| # | 文件 | 字节数 | SHA-256 |
|---|---|---|---|
| 1 | `S23-stageA13-技术调查报告-修订版.md`（本文件） | 见 SHA-256 清单文件 | 见 SHA-256 清单文件 |
| 2 | `s23_stageA13_simulation.py` | 9046 行（见清单） | 见 SHA-256 清单文件 |
| 3 | `模拟运行输出-修订版-2026-12-02.txt` | 见清单 | 见 SHA-256 清单文件 |
| 4 | `S23-stageA13-最小修正方案-修订版.md` | 见 SHA-256 清单文件 | 见 SHA-256 清单文件 |
| 5 | `SHA-256清单-A13-2026-12-02.txt` | 以清单文件自身为准（清单不自含） | 清单不记录自身哈希；定稿版 SHA-256 见交接记录，收到后可直接对本文件复算核对 |
| 6 | `S23-stageA13-A12到A13修订Diff.md` | 见 SHA-256 清单文件 | 见 SHA-256 清单文件 |

说明：本报告自身的最终字节数与 SHA-256 见 SHA-256 清单文件——文件无法自含自身定稿哈希，本报告一行不填数值（A9 已废止“填入前一版实测值”的做法，该值是填入前版本的值、不是定稿值，不得引用）。模拟代码 SHA-256 由 MUSE 两次独立复算一致（补丁后与模拟运行后各一次）；输出文件 SHA-256 由 MUSE 对目录内第一验证跑输出实测。

A12 六份原始证据复算未改动：报告 `31f4a84d2edf163856b18c95f57bdd354d67a078ed85ca5294f601289c9b9ff1`（25,563 字节）、模拟 `978d869ab1b2705acb91b096e45239c9e46f6d1a036f687fe55ff98d138c7a0b`（459,281 字节）、输出 `645e19510765ae0f8f4ad0c67dc5c257771e3658ae44594d711e75eb26edf674`（36,268 字节）、修正方案 `6092add2c0b179397554dd6ab1de86ff81caf314fa203833016f762660bb0d9e`（21,712 字节）、Diff `eff43e3a2d6a40eb3f4ffc62a005a57186fd36c521f326054ed07ae86ec34bb4`（13,324 字节）、清单 `SHA-256清单-A12-2026-12-02.txt`（6,515 字节，清单本身不自含哈希）。A12 目录 `S23-stageA12/` 内无任何文件被改动。

A11 六份原始证据复算未改动：报告 `80d5d380f0f572f8fc68586a8e7a32468fc46dae32401ca59d4e01c0165d6894`（18,964 字节）、模拟 `4093ce830338735492483703074c5208a868fd431f48a4fc965a9593c3cc824b`（434,482 字节）、输出 `4ba448dc4ad935cca5e656a50db9314961473a6ef5916cd502c7e6e0a2d64344`（35,580 字节）、修正方案 `9899ef4f4f4f6bc77b18f733d5c0a639b788f5baa893452a8c697f9ba98e6147`（17,347 字节）、Diff `0173801a64b24a1d0d89c9f7cfcbcba205b96e0d86b80f512aacac38abebd762`（10,075 字节）、清单 `fa9d56bd8a5743d3267aee5924333aa34abde1369c609b21cdd4e32942e6ae64`（清单本身不自含哈希）。A11 目录 `S23-stageA11/` 内无任何文件被改动。

A10 六份原始证据复算未改动：报告 `0f6500a5a4108259b4f8235973e3bb2803ab7e719d8d28bc41d93d717cf4f19a`（23,457 字节）、模拟 `cbff4b1e4bd8b56712ba6af6c9927a3bb91f85c70a870810e76cc99c301ae405`（413,692 字节）、输出 `7356c3a891388c9d67f6f52814219a31942126fa0bfb5a1e872b1247917739c0`（34,481 字节）、修正方案 `b57548f082d61e48d01f71764bc1c10ec4c4ad7929a371b7ac26efee7944397f`（11,675 字节）、Diff `94d5001bae09ef08485bb82573078ac9c8803b6ff896c13817387a09be0d3cad`（10,062 字节）、清单 `d46ab4333936e3c6b4a7dd2713af5ebc0fd36321218a17217a74165843fa2d15`（4,655 字节）。A10 目录 `S23-stageA10/` 内无任何文件被改动。

A9 六份原始证据复算未改动：报告 `c17e61a2205fff1c1a2b0dfa9d0ee7eef2ef4bc545982c4fcc3ecbe5fe25d073`（85,688 字节）、模拟 `79abc135bdd0c145ce8a7e8ef39c755e003cf03bb1202dd345c77b2b1b2e1f4d`（391,953 字节）、输出 `090348fb8675ffb656d08e102826324128540c4aed9e9ad8a47a5a48a39bd3fe`（33,411 字节）、修正方案 `7f942e5dc49d7b2942868129328d93ee3f1a9700e28ae03470e0116bcd8a4fee`（187,988 字节）、Diff `01c0a30df0620fbf7c7103689e53be77c5447ff00b756be2276bd0a5efbe9f74`（27,730 字节）、清单 `0822d3b032f30b72130d49f55195a25ef1eb76e370774adb7ed3e6f0ee6feb0e`（清单本身不自含哈希）。A9 目录 `S23-stageA9/` 内无任何文件被改动。

## 第九节 未做的事

- 未改真实项目文件；未启动任何服务；未连正式数据库；未执行 WAL/备份/恢复。
- 未发 GT、未上传 GitHub（父代理接手）。
- 未动 A2–A12 任何原始证据；未动调度中心 Issue；未改台账。
- 未验证 Windows 命名互斥锁、未做现场 ACL 核对、未做真实脚本验收（B/C/D/E 冻结）。
- 未修认领锁写入（A12 L2589）与接管意向写入（A12 L2814）的短写检查（见第一节（一）附带发现，留待 GT 另行任务或 B 阶段处理）。
