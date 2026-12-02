# S23 A12 → A13 修订 Diff

- 基线：A12 固定提交 `9e086d3293a5b8aea53473b9e0bcc124679d4dbd`，`S23-stageA12/s23_stageA12_simulation.py`（8,804 行，SHA `978d869ab1b2705acb91b096e45239c9e46f6d1a036f687fe55ff98d138c7a0b`）。
- 修订后：`S23-stageA13/s23_stageA13_simulation.py`（9,046 行，+242 行，SHA 见 SHA-256 清单）。
- 比对方法：`difflib.SequenceMatcher` 逐行比对；`check()` 调用行逐项比对；两遍模拟运行核对。
- 结论：全部改动只落在下表 12 项补丁区域与新增/修订测试；T01–T152 的 333 处 `check()` 调用行逐行未变、顺序未变（T13 在 `main()` 里核对输出，两遍均 `T13 PASS`）；T153 修订 2 处 `check()` 调用行（本体改写）；新增 4 处 `check()` 调用行（T154、T155 各 2 行）。

## 一、逐项修订

### 1. 文件头 docstring（A12 L4–38 → A13 L4–59）

- 标题改为 “S23 A13 修订版纯模拟测试：互斥锁短写检测、recover() 互斥锁安全门”。
- 修订依据段：GT 第十轮 → GT 第十一轮 A12 独立审查（2026-12-02 20:02 用户贴回全文；A12 六份交付物全部核实，SHA-256 独立复算 6/6 一致，153/153 模拟结果接受；P1-1 残留清理主体通过、P1-2 统一释放封装主体通过、renew_lease 与 _takeover_lock 通过；但发现两个新问题，整体暂缓签署，增加 A13 两项 P1 补充；A13 交 GT 第十二轮独立审查）。
- “相对 A11 的修订点（GT 第十轮，共 2 项 P1 补充）”整段替换为“相对 A12 的修订点（GT 第十一轮，共 2 项 P1 补充）”：P1-1 os.write() 短写检测、P1-2 recover() 互斥锁安全门、其余保留项（T01–T152）；原 A12 修订点段保留为“A12 修订点回顾（GT 第十轮，历史记录，本轮未改）”，不删历史说明。

### 2. 运行命令（A12 L155 → A13 L177）

- `python3 -B s23_stageA11_simulation.py` → `python3 -B s23_stageA13_simulation.py`（A12 遗留的旧文件名已纠正为本轮文件名）。

### 3. `DiskClaimStore.__init__` 注入档说明（A12 L2212 → A13 L2234–2236）

- `fail_mutex_write_mode` 注释追加 `"write-short"`（A13）档说明：只写前 10 字节且不抛异常，模拟静默短写，靠随后长度检查捕获。

### 4. `_mutex_acquire()` docstring（A12 L2333 → A13 L2357–2361）

- 追加 A13 P1-1 说明：`os.write()` 后立即检查 `written == len(payload)`；短写一律按写入失败处理，抛 `OSError` 走同一 `except → _cleanup_residual_mutex()` 流程；截断内容无法解析、身份无法确认时保留现场、报告人工恢复；绝不返回 token。

### 5. `_mutex_acquire()` 写块：短写注入与长度检查（A12 L2382 → A13 L2410–2423）

改前：

```python
written = os.write(fd, payload)
if self.fail_mutex_write_mode == "fsync":
```

改后：

```python
if self.fail_mutex_write_mode == "write-short":
    written = os.write(fd, payload[:10])
else:
    written = os.write(fd, payload)
if written != len(payload):
    raise OSError(
        "互斥锁文件短写：实际写入 %d 字节，请求 %d 字节"
        % (written, len(payload)))
if self.fail_mutex_write_mode == "fsync":
```

- 检查点在 `fsync` 注入分支之前：短写不走到 `fsync`，更不返回 token。短写抛出的 `OSError` 走现有 `except OSError → _cleanup_residual_mutex(fd, token, written)`（A13 L2431–2449，未改）。`_cleanup_residual_mutex()` 本身未改。

### 6. `DiskClaimStore.recover()` docstring（A12 L3142 起 → A13 L3183–3188 插入）

- 追加 A13 P1-2 安全门说明：只有 `_cleanup_stale_intent()` 返回 `acquired=True` 且 `mutex_release_failed=False` 才允许继续后续恢复；任一不满足即立即停止恢复，不得创建接管意向、不得删除 `claim.lock`、不得清理 `.tmp`，动作清单记拒绝标记并明确人工恢复；原有恢复动作不得被错误标记为成功。

### 7. `DiskClaimStore.recover()` 安全门（A12 L3146–3151 → A13 L3193–3208）

改前：只检查 `mutex_release_failed` 并记入动作清单，随后无阻断地继续创建意向并删除 `claim.lock`。

改后：

```python
cleanup_result = self._cleanup_stale_intent()
if not cleanup_result.get("acquired"):
    actions.append("recover-refused-mutex-not-acquired")
    return actions
if cleanup_result.get("mutex_release_failed"):
    actions.append("intent-cleanup-mutex-release-failed")
    actions.append("recover-refused-mutex-release-failed")
    return actions
```

- 两条拒绝路径均立即 `return actions`：不得创建接管意向、不得删除 `claim.lock`、不得清理 `.tmp`。安全门之后的主路径（意向创建、二次确认、`os.unlink(self.lock_path)` 记 `"broke-expired-lock"`、`.tmp` 清理）逐行未变；唯一 `os.unlink(self.lock_path)` 在安全门之后（A13 L3218）。

### 8. T153 修订（A12 L8485–8537 → A13 L8543–8652，GT 明令修改原有断言）

- (a) 直接清理子情形：断言未变（返回值 `{"acquired": True, "mutex_release_failed": True}`、台账 `== ["intent-cleanup"]`）。
- (b) `recover()` 释放失败路径：旧断言 `"intent-cleanup-mutex-release-failed" in actions153b and "broke-expired-lock" in actions153b` 改为新断言——动作清单须同时含 `"intent-cleanup-mutex-release-failed"` 与 `"recover-refused-mutex-release-failed"`，不得含 `"broke-expired-lock"`；`claim.lock` 前后逐字节相同（新增 `before153b`/`after153b` 比对）、文件仍在。旧断言/新断言/改动理由见调查报告第一节（三）。
- (c) `recover()` 获取失败路径（新增子情形）：伪造存活持有者的互斥锁（`owner_pid` 为本进程、`at` 为当前），`_cleanup_stale_intent()` 获取超时拒绝返回 `acquired=False`；断言动作清单含 `"recover-refused-mutex-not-acquired"`、不含 `"broke-expired-lock"`，`claim.lock` 与互斥锁文件前后逐字节相同、均仍在。
- 测试通过消息改为“意向清理释放/获取失败：直接清理返回值明确；recover 两路均拒绝删除 claim.lock、原锁与互斥锁文件逐字节保留”。

### 9. 新增 T154（A13 L8655–8717，插入）

- P1-1 静默短写：(a) `"write-short"` 注入——拒绝消息含“短写”与“人工恢复”，互斥锁文件仍在，残留恰 10 字节且无法解析，无 token 返回；(b) 无注入正常写全对照——返回 token，锁文件内容可解析且 `owner_pid`/`nonce` 与 token 一致，释放后无残留。

### 10. 新增 T155（A13 L8719–8779，插入）

- P1-2 独立进程持互斥锁期间 `recover()`：真实子进程（fork，复用 `_a9_mutex_holder_worker`）持互斥锁，父进程对 expired-dead 锁调 `recover()`；断言动作清单含 `"recover-refused-mutex-not-acquired"`、不含 `"broke-expired-lock"`，原始 `claim.lock` 与互斥锁文件前后逐字节相同，互斥锁内容为持有者身份，持有者放行后释放消息为 `("released", pid, True)`。

### 11. `main()` 输出头标题与范围声明（A12 L8761 → A13 L9003；A12 L8773 → A13 L9015；A12 L8776 → A13 L9018）

- 标题改为 “S23 A13 修订版纯模拟：互斥锁短写检测、recover() 互斥锁安全门”。
- 范围声明追加“互斥锁短写检测与 recover() 互斥锁安全门”。
- 汇总声明由 “153/153 不能升级为真实脚本安全验收通过” 改为 “155/155 不能升级为真实脚本安全验收通过”。

### 12. 未改动的区域（difflib 证实）

- T01–T152 测试本体、`_cleanup_residual_mutex()`、`_mutex_release_checked()`、`_cleanup_stale_intent()`、`_takeover_lock()`、`renew_lease()`、`acquire_lock()`、`_restore_config()`、`WatermarkHistory.recover()`、`WatermarkStore.recover_temp()`、`SQLiteClaimStore`、全部 A2–A11 遗留测试逻辑均未改动（除行号因前方插入整体后移外，内容逐行一致）。
- T102/T113 测试本体逐行未变（A12 L6480–6550 与 A13 L6538–6608、A12 L6850–6920 与 A13 L6908–6978 逐行一致，仅行号后移 58 行）。

## 二、difflib 操作码总表

| 操作 | A12 行区间 | A13 行区间 | 内容 |
|---|---|---|---|
| replace | L4 | L4 | 文件头标题 |
| replace | L6–10 | L6–11 | 修订依据段（GT 第十轮 → 第十一轮） |
| replace | L15 | L16–37 | “相对 A12 的修订点”新段（含 A12 修订点回顾标题行） |
| replace | L155 | L177 | 运行命令文件名 |
| replace | L2212 | L2234–2236 | 注入档 `"write-short"` 注释 |
| replace | L2333 | L2357–2361 | `_mutex_acquire` docstring 追加 A13 说明 |
| replace | L2382 | L2410–2423 | 短写注入与长度检查 |
| insert | L3142 后 | L3183–3188 | `recover()` docstring 安全门说明 |
| insert | L3147 后 | L3194–3200 | 安全门 `acquired=False` 分支 |
| replace | L3148–3149 | L3202–3205 | 安全门 `mutex_release_failed` 分支 |
| insert | L3151 后 | L3207–3208 | 安全门分支结束（`return actions` 后续） |
| replace | L8485–8490 | L8543–8556 | T153 注释与 (a)/(b) 改写开头 |
| insert | L8521 后 | L8587–8588 | T153(b) 锁内容取证（`before153b`） |
| insert | L8523 后 | L8591–8592 | T153(b) 锁内容取证（`after153b`） |
| replace | L8524 | L8594–8597 | T153(b) 新断言 |
| replace | L8529 | L8602–8603 | T153(b) 失败详情文案 |
| insert | L8532 后 | L8606–8645 | T153(c) 获取失败子情形（新增） |
| replace | L8533 | L8647 | T153 通过消息（`check("T153", ok153,` 行） |
| replace | L8535 | L8649–8650 | T153 通过消息文案 |
| insert | L8538 后 | L8653–8779 | 新增 T154、T155 |
| replace | L8761 | L9003 | `main()` 输出头标题 |
| replace | L8773 | L9015 | `main()` 范围声明追加 A13 两项 |
| replace | L8776 | L9018 | 汇总声明 153/153 → 155/155 |

## 三、T153 断言修订对照（GT 明令，交第十二轮裁定）

| 项 | A12 旧断言 | A13 新断言 |
|---|---|---|
| (b) 释放失败 | `"intent-cleanup-mutex-release-failed" in actions153b and "broke-expired-lock" in actions153b and store153b.last_intent_cleanup_release_failed` | `"intent-cleanup-mutex-release-failed" in actions153b and "recover-refused-mutex-release-failed" in actions153b and "broke-expired-lock" not in actions153b and before153b == after153b and os.path.exists(store153b.lock_path) and store153b.last_intent_cleanup_release_failed` |
| (c) 获取失败 | 无（A12 无此子情形） | `"recover-refused-mutex-not-acquired" in actions153c and "broke-expired-lock" not in actions153c and before153c == after153c and mutex_before153c == mutex_after153c and os.path.exists(store153c.lock_path) and os.path.exists(store153c.mutex_path)` |

改动理由：GT 第十一轮裁定旧断言把“互斥保护释放失败后仍然删除过期锁”当成正确结果，是测试本身的错误预期，须纠正；A12 原始证据（旧断言原文）仍在 `S23-stageA12/` 内冻结保留。
