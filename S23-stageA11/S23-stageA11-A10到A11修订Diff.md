# S23 A10 → A11 修订 Diff

- 基线：A10 固定提交 `51f8b773a3c825a881b79388325f1adc7a5f10c9`，`S23-stageA10/s23_stageA10_simulation.py`（7,996 行，SHA `cbff4b1e4bd8b56712ba6af6c9927a3bb91f85c70a870810e76cc99c301ae405`）。
- 修订后：`S23-stageA11/s23_stageA11_simulation.py`（8,361 行，+365 行）。
- 比对方法：`difflib.SequenceMatcher` 逐行比对；`check()` 调用行逐项比对；两遍模拟运行核对。
- 结论：全部改动只落在下表 12 项补丁区域与新增测试；T01–T142 的 305 处 `check()` 调用行逐行未变、顺序未变（T13 在 `main()` 里核对输出，两遍均 `T13 PASS`）；新增 11 处 `check()` 调用行（T143–T146）。

## 一、逐项修订

### 1. 文件头 docstring（A10 L4–37 → A11 L4–44）

- 标题改为 “S23 A11 修订版纯模拟测试：初始化异常全覆盖、互斥锁释放结果检查、独立子进程临界区竞争、锁文件创建残留清理”。
- 运行命令改为 `python3 -B s23_stageA11_simulation.py`（A11 L166）。
- 修订依据段：GT 第八轮 → GT 第九轮 A10 独立审查（2026-12-02 16:39，思考 9m 32s；A10 核心 P0 修复通过、整体暂缓签署）。
- “相对 A9 的修订点（GT 第八轮，共 2 项 P0）”整段替换为“相对 A10 的修订点（GT 第九轮，共 4 项 P1 补充）”：P1-1 初始化异常全覆盖、P1-2 释放结果检查、P1-3 独立子进程竞争、资源获取边界（含 `_mutex_acquire()` 同形残留的附带发现，只记录、不改代码）、其余保留项。

### 2. `__init__` 新增 P1-2 属性（A10 L1117 → A11 L1129–1136）

```python
# A11 P1-2：互斥锁释放结果记录——config_mutex_release_failed 为真
# 表示 _restore_config 的 finally 里 _mutex_release() 返回 False
# （互斥保护未干净结束）；fail_restore_mutex_release 为测试注入
# （仅测试用）：为真时模拟释放失败（不实际调 _mutex_release，
# 互斥锁文件仍在，与真实释放失败一致）。
self.config_mutex_release_failed = False
self.fail_restore_mutex_release = False
```

### 3. `_restore_config()` 检查释放返回值（A10 L1188–1251 → A11 L1207–1287）

- 开头复位标志（A11 L1226）：每次调用前 `self.config_mutex_release_failed = False`，单次调用独立断言。
- finally（A11 L1269–1280）：`released = self.claim_store._mutex_release(mutex_token)`（注入时 `released = False`，不实际调）；`if not released: self.config_mutex_release_failed = True`。
- finally 之后（A11 L1281–1287）：若标志为真，以 `StageRefused("恢复配置互斥锁释放失败：互斥保护未干净结束，须人工恢复（失败即停止）")` 拒绝。写操作中途已抛错时该行走不到，主异常仍为写失败，释放失败只记标志供审计。
- 其余顺序不变：钩子 → `fail_config_restore` 检查 → 互斥锁获取 → 首次复核 → after-check 钩子 → 写临时文件 + fsync → 替换前再复核 → `os.replace` → 写后复核 → `config_restored = True`。

### 4. `run_stage_e()` docstring 追加 A11 说明（A10 L1542–1550 → A11 L1591 起）

追加段落：P1-1 初始化捕获覆盖所有普通 Exception（Thread.start() 可能抛 RuntimeError）、P1-2 finally 检查 `_mutex_release()` 返回值。

### 5. `run_stage_e()` 初始化段 S1 捕获扩大（A10 L1610 → A11 L1651–1663）

改前：

```python
except StageRefused as exc:
    # S1 已取得锁但初始化失败：锁在我们手里，实例未启动、
```

改后：

```python
except Exception as exc:  # noqa: BLE001
    # A11 P1-1（GT 第九轮）：初始化失败捕获覆盖所有普通
    # Exception，不只 StageRefused——start_renewal() 内部
    # 的 Thread.start() 还可能抛 RuntimeError（如无法创建新
    # 线程）；任一普通异常都按 S1 处理：记 acquired-init-failed、
    # 受限收尾、保留原始异常并原样穿出。BaseException
    # （KeyboardInterrupt/SystemExit）不捕获、不改写。
    # S1 已取得锁但初始化失败：锁在我们手里，实例未启动、
```

其余处理不变：记 `acquired-init-failed`、写 `_teardown_run_id/_teardown_fencing`、调 `_safe_teardown(allow_config_restore=False)`、再 `raise` 原异常。S0 取锁段仍只捕 `StageRefused`（`acquire_lock()` 全部失败路径均已转为 `StageRefused`）。

### 6. `DiskClaimStore.__init__` 新增注入属性（A10 L2152–2156 → A11 L2205–2211）

```python
# A11 P1-1 测试注入（仅测试用）：为真时 start_renewal() 在构造
# LeaseRenewer 后、调 start() 前抛 RuntimeError，模拟
# Thread.start() 启动失败（线程未启动）。
self.fail_start_renewal_runtime = False
# A11 资源获取边界测试注入（仅测试用）：fail_lock_write_mode 为
# "write-empty" / "write-partial" / "fsync" 时，acquire_lock()
# 在相应位置注入 OSError；_acquire_residual_hook 在残留锁清理前
# 调用，供 T146(d) 模拟他进程替换残留锁。
self.fail_lock_write_mode = None
self._acquire_residual_hook = None
```

### 7. `acquire_lock()` 写/fsync 失败处理（A10 L2383–2394 → A11 L2440–2477）

改前：`os.write()` → `os.fsync()` 只有 `finally` 关 fd，没有 `except`；失败留残留锁文件。

改后：写/fsync 包进 `try/except OSError`；注入分三档（`"write-empty"` 写前即失败、`"write-partial"` 只写前 10 字节即失败、`"fsync"` 内容写全后 fsync 失败）；失败调 `_cleanup_residual_lock(fd, run_id, written)`，按结果分别拒绝（已清理 / 保留现场须人工恢复）；不重试。

### 8. 新增 `_cleanup_residual_lock()`（A11 L2479–2523）

身份核实规则（两项同时满足才删）：(1) `os.fstat(fd)` 与 `os.stat(lock_path)` 的 `(st_ino, st_dev)` 一致；(2) 内容为空且 `written == 0`，或内容可解析且 `owner_pid/run_id` 均为本进程本次运行。任一不满足返回 `False`（保留现场）。测试钩子 `_acquire_residual_hook` 在身份核对前调用。

### 9. `start_renewal()` RuntimeError 注入（A10 L2721–2722 → A11 L2850）

```python
renewer = LeaseRenewer(self, run_id, interval=interval)
if self.fail_start_renewal_runtime:
    raise RuntimeError("模拟续租线程启动失败：can't start new thread")
renewer.start()
return renewer
```

线程未启动，与真实启动失败的观测一致。

### 10. 新增测试 T143–T146（A10 L7754 后插入 → A11 L7885–8097）

- T143（P1-1）：`fail_start_renewal_runtime = True`，断言原始 `RuntimeError` 类型与消息原样保留、状态 `acquired-init-failed`、写操作 0 次、teardown_log `["停实例", "正式库对账"]`、锁已释放；另设分支：捕获到的不是 `RuntimeError` 即记“原始异常被改写”失败。
- T144（P1-3）：真实独立子进程竞争方（`_a11_mutex_contender_worker`）；父进程钩子阻塞等子进程完成一次获取尝试。断言子进程回执为 `("refused", …)`；父进程写操作 1 次、配置 ORIGINAL、结果 `"e-executed"`、锁已释放。
- T145（P1-2）：`fail_restore_mutex_release = True`。断言拒绝消息含“互斥锁释放失败”与“人工恢复”；`config_mutex_release_failed` 为真；写操作本身已完成 1 次、配置 ORIGINAL；互斥锁文件仍在；认领锁已释放。
- T146（资源获取边界）：四子情形（写前失败 / 部分写入 / fsync 失败 / 清理前他进程替换），分别断言已清理或保留现场、他人锁完好、消息含“已清理”或“人工恢复”。

### 11. `_a11_mutex_contender_worker` 与 `main()`（A11 L8298–8316、L8318 起）

- 新增模块级工作函数 `_a11_mutex_contender_worker(store_dir, go_event, queue)`（A11 L8298–8316）：T144 子进程竞争方；`go_event` 15 秒未到即报 `("no-go", …)` 返回。
- `main()` 输出头标题改为 A11；范围声明 142/142 改为 146/146，并加四项补充内容。

### 12. 未改动但需说明的一处：`_mutex_acquire()` 写互斥锁文件

`_mutex_acquire()`（A10 L2247–2299，写/fsync L2290–2295 → A11 L2304–2356，写/fsync L2348–2353）写互斥锁文件处与 `acquire_lock()` 同一形状（try/finally 关 fd、无 except），写失败同样留残留互斥锁文件。本轮按任务范围只修 `acquire_lock()`，该处未动；已在文件头、调查报告第一节（五）与修正方案第十一节第 2 项如实记录，留待 GT 另行任务或 B 阶段处理。

## 二、未改动项

- T01–T142 测试本体：`check()` 调用行逐行未变、顺序未变（305 处；T13 在 `main()` 里核对输出）。
- T102/T113 断言：未变（GT 第八轮已正式裁定接受，第九轮再次确认保留）。
- 信任根验证、D 标记验证、E 审批验证、认领原子写、水位历史链、续租/接管互斥协议本身、`_mutex_release()` 本身、日志脱敏、首次 S23 FAIL 记录。
- A10 六份原始证据：未动（SHA 见调查报告第八节）。
- `_safe_teardown()`：未改（P1-2 的拒绝经其通用 `except Exception` 分支记入 `teardown_errors`，无需改签名或分支）。

## 三、difflib 改动位置总览（A10 行号 → A11 行号）

| 改动 | A10 行 | A11 行 |
|---|---|---|
| 文件头标题 | L4 | L4 |
| 运行命令 | L154 | L166 |
| 修订依据段 | L6–12 | L6–14 |
| 修订点列表 | L16–37 | L17–44 |
| `__init__` P1-2 属性 | L1117 | L1129–1136 |
| `_restore_config` | L1188–1251 | L1207–1287 |
| `run_stage_e` docstring | L1542–1550 | L1591 起 |
| `run_stage_e` S1 捕获 | L1610 | L1651–1663 |
| `DiskClaimStore.__init__` 注入属性 | L2152–2156 | L2205–2211 |
| `acquire_lock` 写/fsync | L2383–2394 | L2440–2477 |
| 新增 `_cleanup_residual_lock` | — | L2479–2523 |
| `start_renewal` 注入 | L2721–2722 | L2850 |
| 新增测试 T143–T146 | （L7754 后插入） | L7885–8097 |
| `_a11_mutex_contender_worker` | — | L8298–8316 |
| `main()` 标题/范围 | L7955、L7964–7965、L7968 | L8318 起 |
