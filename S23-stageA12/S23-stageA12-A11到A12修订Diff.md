# S23 A11 → A12 修订 Diff

- 基线：A11 固定提交 `47b72a6e574f5bc26a97b088a1930b1f9dbebd9a`，`S23-stageA11/s23_stageA11_simulation.py`（8,361 行，SHA `4093ce830338735492483703074c5208a868fd431f48a4fc965a9593c3cc824b`）。
- 修订后：`S23-stageA12/s23_stageA12_simulation.py`（8,804 行，+443 行）。
- 比对方法：`difflib.SequenceMatcher` 逐行比对；`check()` 调用行逐项比对；两遍模拟运行核对。
- 结论：全部改动只落在下表 13 项补丁区域与新增测试；T01–T146 的 317 处 `check()` 调用行逐行未变、顺序未变（T13 在 `main()` 里核对输出，两遍均 `T13 PASS`）；新增 19 处 `check()` 调用行（T147–T153）。

## 一、逐项修订

### 1. 文件头 docstring（A11 L4–49 → A12 L4–38）

- 标题改为 “S23 A12 修订版纯模拟测试：互斥锁创建写入残留清理、互斥锁统一释放结果处理”。
- 修订依据段：GT 第九轮 → GT 第十轮 A11 独立审查（2026-12-02 17:16，思考 2m 49s；A11 四项补充修复全部通过、146/146 模拟结果接受，GT 独立复算 A11 五份文件 SHA-256 5/5 一致；整体暂缓签署，GT 决定扩大范围）。
- “相对 A10 的修订点（GT 第九轮，共 4 项 P1 补充）”整段替换为“相对 A11 的修订点（GT 第十轮，共 2 项 P1 补充）”：P1-1 互斥锁自身写入失败（A11 报告第一节（五）的附带发现，本轮正式修）、P1-2 全部互斥锁释放点必须检查结果（统一机制）、其余保留项（T01–T146）。

### 2. `DiskClaimStore.__init__` 新增 A12 属性（A11 L2205–2211 → A12 L2210–2230）

```python
# A12 P1-1 测试注入（仅测试用）：fail_mutex_write_mode 为
# "write-empty" / "write-partial" / "fsync" 时，_mutex_acquire()
# 在相应位置注入 OSError；_mutex_cleanup_hook 在残留互斥锁清理前
# 调用，供 T150 模拟他进程替换残留互斥锁。
self.fail_mutex_write_mode = None
self._mutex_cleanup_hook = None
# A12 P1-2 统一释放结果处理：mutex_release_failures 为统一台账
# （[{context, at}]，按调用点记）；renew_mutex_release_failed /
# takeover_mutex_release_failed /
# last_intent_cleanup_release_failed 为各调用点最近一次释放结果
# （True 表示释放失败），供调用方与测试断言读取。
self.mutex_release_failures = []
self.renew_mutex_release_failed = False
self.takeover_mutex_release_failed = False
self.last_intent_cleanup_release_failed = False
# A12 P1-2 测试注入（仅测试用）：fail_mutex_release_contexts 为
# 调用点 context 集合；_mutex_release_checked() 对集合内的调用点
# 模拟释放失败（不实际调 _mutex_release，互斥锁文件仍在，与真实
# 释放失败一致）。context 取值：renew / takeover / intent-cleanup /
# restore-config。
self.fail_mutex_release_contexts = set()
```

### 3. `_restore_config()` 纳入统一释放机制（A11 L1207–1287 → A12 L1196–1285）

- finally（A12 L1266–1280）：注入分支（`fail_restore_mutex_release`）除 `released = False` 外，追加 `self.claim_store._note_mutex_release_failure("restore-config")`，记入统一台账；非注入分支由 `released = self.claim_store._mutex_release(mutex_token)` 改为 `released = self.claim_store._mutex_release_checked(mutex_token, "restore-config")`。
- 其余行为不变：`if not released: self.config_mutex_release_failed = True`；finally 之后标志为真即以 `StageRefused` 拒绝；写操作中途已抛错时该行走不到，主异常仍为写失败，释放失败只记标志供审计。
- 开头复位标志旁追加 A12 注释（A12 L1227–1228）：释放走统一机制，失败同时记入 store 的统一台账。

### 4. `_mutex_acquire()` 写/fsync 失败处理（A11 L2348–2353 → A12 L2368–2402）

改前：`os.write()` → `os.fsync()` 只有 `finally` 关 fd，没有 `except`；失败留残留互斥锁文件。

改后：写/fsync 包进 `try/except OSError`；注入分三档（`"write-empty"` 写前即失败、`"write-partial"` 只写前 10 字节即失败、`"fsync"` 内容写全后 fsync 失败）；失败调 `_cleanup_residual_mutex(fd, token, written)`，按结果分别拒绝（已清理 / 保留现场须人工恢复）；不重试。docstring 追加 A12 P1-1 说明（A12 L2335–2336）。

### 5. 新增 `_cleanup_residual_mutex()`（A12 L2422–2469）

身份核实规则（两项同时满足才删）：(1) `os.fstat(fd)` 与 `os.stat(mutex_path)` 的 `(st_ino, st_dev)` 一致；(2) 内容为空且 `written == 0`，或内容可解析且 `owner_pid == 本进程`、`nonce == 本次创建的 token`。互斥锁文件内容结构是 `{owner_pid, nonce, at}`，核对用 `owner_pid + nonce`，未生搬 claim.lock 的 `run_id/fencing` 字段。任一不满足返回 `False`（保留现场）。测试钩子 `_mutex_cleanup_hook` 在身份核对前调用。

### 6. 新增 `_note_mutex_release_failure()` 与 `_mutex_release_checked()`（A12 L2471–2496）

```python
def _note_mutex_release_failure(self, context):
    self.mutex_release_failures.append(
        {"context": context, "at": _iso(datetime.now(CST))})

def _mutex_release_checked(self, token, context):
    if context in self.fail_mutex_release_contexts:
        self._note_mutex_release_failure(context)
        return False
    try:
        released = self._mutex_release(token)
    except Exception:  # noqa: BLE001
        released = False
    if not released:
        self._note_mutex_release_failure(context)
    return released
```

统一释放结果处理：失败按调用点 context 记入统一台账；本函数不抛错、不删锁、不重试。`_mutex_release()` 本身（A12 L2404–2421）未改。

### 7. `acquire_lock()` 接管后核对释放标志（A11 L2426 → A12 L2545–2559）

改前：

```python
if self._takeover_lock(run_id, status, owner):
    return True
```

改后：

```python
took_over = self._takeover_lock(run_id, status, owner)
if self.takeover_mutex_release_failed:
    raise StageRefused(
        "接管互斥锁释放失败：接管%s，但互斥保护未正常释放，"
        "须人工恢复（失败即停止）"
        % ("成功" if took_over else "失败",))
if took_over:
    return True
```

接管本身成功但互斥锁未释放 ≠ 接管失败，也 ≠ 正常成功，两者分开表达；消息中的“接管成功/失败”按 `_takeover_lock()` 的实际返回值填写。

### 8. `_cleanup_stale_intent()` 返回结果字典（A11 L2611–2622 → A12 L2743–2762）

改前：`finally: self._mutex_release(token)`，返回值丢弃，函数返回 `None`。

改后：

```python
self.last_intent_cleanup_release_failed = False
try:
    token = self._mutex_acquire()
except StageRefused:
    return {"acquired": False, "mutex_release_failed": False}
try:
    self._cleanup_stale_intent_locked()
finally:
    released = self._mutex_release_checked(token, "intent-cleanup")
    self.last_intent_cleanup_release_failed = not released
return {"acquired": True,
        "mutex_release_failed": self.last_intent_cleanup_release_failed}
```

互斥锁获取失败仍返回 `acquired False`——清理未执行，不报告释放失败。

### 9. `_takeover_lock()` finally 走统一机制（A11 L2705 → A12 L2852）

- 开头复位标志（A12 L2767）：`self.takeover_mutex_release_failed = False`，单次调用独立断言。
- finally 由 `self._mutex_release(mutex_token)` 改为：

```python
released = self._mutex_release_checked(mutex_token, "takeover")
self.takeover_mutex_release_failed = not released
```

返回值仍只表达接管本身的结果（True/False 不变）；其后删意向文件的身份核对顺序不变。

### 10. `renew_lease()` 重构为结果捕获式（A11 L2780–2840 → A12 L2928–3011）

改前：`try: … return fencing / finally: self._mutex_release(mutex_token)`，返回值丢弃，已返回正常 fencing。

改后：

```python
self.renew_mutex_release_failed = False
try:
    mutex_token = self._mutex_acquire()
except StageRefused:
    raise
fencing_result = None
renew_exc = None
try:
    …（原体不变，末尾 fencing_result = fencing）…
except BaseException as exc:  # noqa: BLE001
    renew_exc = exc
finally:
    released = self._mutex_release_checked(mutex_token, "renew")
    self.renew_mutex_release_failed = not released
if renew_exc is not None:
    raise renew_exc
if not released:
    raise StageRefused(
        "续租成功但互斥锁释放失败：续租数据已写入（fencing=%r），"
        "互斥保护未正常释放，须人工恢复（失败即停止）"
        % (fencing_result,))
return fencing_result
```

原始续租异常优先穿出（释放失败只记台账，不掩盖）；续租成功但释放失败时拒绝并写明 fencing，不得返回 fencing 报告续租正常成功。docstring 追加 A12 P1-2 说明。

### 11. `recover()` 把意向清理释放失败记入动作清单（A11 L2974 → A12 L3146–3151）

改前：`self._cleanup_stale_intent()`，返回值不读。

改后：

```python
cleanup_result = self._cleanup_stale_intent()
if cleanup_result.get("mutex_release_failed"):
    actions.append("intent-cleanup-mutex-release-failed")
```

恢复本身的结果保留（`broke-expired-lock` 不受影响）。docstring 追加说明。

### 12. 新增测试 T147–T153（A12 L8274–8539）

- T147（P1-1）：`fail_mutex_write_mode = "write-empty"`。断言拒绝消息含“已清理”、互斥锁文件不存在。
- T148（P1-1）：`fail_mutex_write_mode = "write-partial"`。断言拒绝消息含“人工恢复”、互斥锁文件仍在、残留内容实测无法解析。
- T149（P1-1）：`fail_mutex_write_mode = "fsync"`。断言拒绝消息含“已清理”、互斥锁文件不存在。
- T150（P1-1）：`fail_mutex_write_mode = "write-empty"` + `_mutex_cleanup_hook`（清理核对前 unlink 并重建他人互斥锁，inode 已变）。断言拒绝消息含“人工恢复”、互斥锁文件仍在、内容仍是他人锁（`owner_pid` 999999、nonce `OTHER-NONCE`）。
- T151（P1-2）：`fail_mutex_release_contexts = {"renew"}`。(a) 直接调 `renew_lease()`：断言拒绝消息含“续租成功但互斥锁释放失败”“人工恢复”与 `"fencing=1"`、锁文件含 `renew_nonce`、互斥锁文件仍在、台账 `== ["renew"]`。(b) `LeaseRenewer` 线程路径（interval 0.05 秒，`join(timeout=10)`）：断言线程已退出、`stop_renewal()` 返回的 error 为 `StageRefused` 且含“互斥锁释放失败”、`renew_count == 0`、互斥锁文件仍在、台账 `== ["renew"]`。
- T152（P1-2）：`fail_mutex_release_contexts = {"takeover"}`，对 expired-dead 锁调 `acquire_lock()`。断言拒绝消息含“接管互斥锁释放失败”“接管成功”与“人工恢复”、锁已是本运行（fencing 3→4）、互斥锁文件仍在、台账 `== ["takeover"]`。
- T153（P1-2）：`fail_mutex_release_contexts = {"intent-cleanup"}`。(a) 直接调 `_cleanup_stale_intent()`：断言返回值恰为 `{"acquired": True, "mutex_release_failed": True}`、互斥锁文件仍在、台账 `== ["intent-cleanup"]`。(b) 对 expired-dead 锁调 `recover()`：断言动作清单同时含 `"intent-cleanup-mutex-release-failed"` 与 `"broke-expired-lock"`。

### 13. `main()`（A11 L8318 起 → A12 L8760 起）

- 输出头标题改为 A12；范围声明 146/146 改为 153/153，并加两项补充内容（互斥锁创建写入残留清理、互斥锁统一释放结果处理）。

## 二、未改动项

- T01–T146 测试本体：`check()` 调用行逐行未变、顺序未变（317 处；T13 在 `main()` 里核对输出）。
- T102/T113 断言：未变（内容级比对：除文件头第 3 项“其余保留”一句随 T01–T146 改写外，测试本体逐行未变；GT 第八轮已正式裁定接受，第九轮、第十轮再次确认保留）。
- 信任根验证、D 标记验证、E 审批验证、认领原子写、水位历史链、续租/接管互斥协议本身、`_mutex_release()` 本身、`_mutex_unlink_if_identity()` 本身、`LeaseRenewer.run()` 的错误记录与停表机制、日志脱敏、首次 S23 FAIL 记录。
- A11 六份原始证据：未动（SHA 见调查报告第八节）；A10/A9 六份原始证据：未动。

## 三、difflib 改动位置总览（A11 行号 → A12 行号）

| 改动 | A11 行 | A12 行 |
|---|---|---|
| 文件头标题 | L4 | L4 |
| 修订依据段 | L6–12 | L6–11 |
| 修订点列表 | L17–49 | L15–38 |
| `DiskClaimStore.__init__` 新增属性 | L2205–2211 | L2210–2230 |
| `_restore_config` | L1207–1287 | L1196–1285 |
| `_mutex_acquire` | L2304–2356 | L2323–2402 |
| `_mutex_release`（未改） | L2357–2374 | L2404–2421 |
| 新增 `_cleanup_residual_mutex` | — | L2422–2469 |
| 新增 `_note_mutex_release_failure` / `_mutex_release_checked` | — | L2471–2496 |
| `acquire_lock` 接管后核对 | L2426 | L2545–2559 |
| `_cleanup_stale_intent` | L2611–2622 | L2743–2762 |
| `_takeover_lock` | L2623–2714 | L2764–2862 |
| `renew_lease` | L2780–2840 | L2928–3011 |
| `recover` 意向清理动作 | L2974 | L3146–3151 |
| 新增测试 T147–T153 | （L8097 后插入） | L8274–8539 |
| `main()` 标题/范围 | L8318 起 | L8760 起 |
