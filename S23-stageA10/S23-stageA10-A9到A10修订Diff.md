# S23 A9 → A10 修订 Diff

- 基线：A9 固定提交 `84bd3b7b293cfde9a48620f111fb3a187a323c42`，`S23-stageA9/s23_stageA9_simulation.py`（7,622 行，SHA `79abc135bdd0c145ce8a7e8ef39c755e003cf03bb1202dd345c77b2b1b2e1f4d`）。
- 修订后：`S23-stageA10/s23_stageA10_simulation.py`（7,996 行，+374 行）。
- 比对方法：`difflib.SequenceMatcher` 逐行比对；`check()` 调用行逐项比对；两遍模拟运行核对。
- 结论：全部改动只落在下表 13 项补丁区域与新增测试；T01–T138 的 137 处 `check()` 调用行逐行未变（T13 在 `main()` 里核对输出，两遍均 `T13 PASS`）；新增 4 处 `check()`（T139–T142）。

## 一、逐项修订

### 1. 文件头 docstring（A9 L4–32 → A10 L4–37）

- 标题改为 “S23 A10 修订版纯模拟测试：锁获取失败四态收尾、fencing 缺失 fail-closed、配置恢复互斥原子写入、真实子进程竞争”。
- 运行命令改为 `python3 -B s23_stageA10_simulation.py`。
- 修订依据段：GT 第七轮 → GT 第八轮 A9 独立审查（2026-12-02 16:01，A9 暂缓签署，不批准 B）。
- “相对 A8 的修订点（GT 第七轮，共 5 项）”整段替换为“相对 A9 的修订点（GT 第八轮，共 2 项 P0）”：P0-1 四态收尾 + fail-closed（含 GT 路径描述纠正的说明）、P0-2 互斥原子写入、其余保留项。

### 2. `__init__` 新增 `teardown_state`（A9 L1128 → A10 L1133–1140）

```python
# A10 P0-1：teardown_state 记录四态之一（never-acquired /
# acquired / acquired-init-failed / lost-during-execution /
# no-lock-memory），供测试与上报断言；初始 None，run_stage_e()
# 入口即置为 never-acquired（或 no-lock-memory）。
self.teardown_state = None
```

### 3. `__init__` 新增测试钩子（A9 L1131–1138 → A10 L1140–1151）

新增 `_restore_config_after_check_hook = None`（仅测试用）：恢复配置首次 fencing 复核通过后、写临时文件前调用，供 T141/T142 确定性制造竞争窗口。原 `_teardown_step_hook` / `_restore_config_hook` 注释不变，追加新钩子说明。

### 4. `_restore_config()` 互斥原子写（A9 L1174–1200 → A10 L1188–1251）

改前顺序：钩子 → `fail_config_restore` 检查 → fencing 复核（L1188）→ 写临时文件 + fsync → `os.replace`（L1197）→ 计数。复核与替换之间无原子保护、不持有互斥锁。

改后顺序：钩子 → `fail_config_restore` 检查 →（收尾路径且 claim_store 与 config_path 均有时）`_mutex_acquire(timeout=5.0)`，超时即抛 `_TeardownLockLost` 拒绝写操作 → 首次 fencing 复核 → `_restore_config_after_check_hook()` → 写临时文件 + fsync → **替换前再复核**（失败则删临时文件、抛 `_TeardownLockLost`）→ `os.replace` → 计数 → **写后复核**（失败则报人工恢复、不再碰文件）→ finally 里 `_mutex_release`。

互斥锁与续租（`renew_lease`）、接管（`_takeover_lock`）共用同一把（`claim.lock.mutex`）。非收尾路径（`_in_teardown` 为 False）走旧逻辑。

### 5. `_check_teardown_fencing()` 改 fail-closed（A9 L1328–1344 → A10 L1380–1400）

```python
# 改前（A9 L1335–1341）：
if self.claim_store is None:
    return True
if self._teardown_run_id is None or self._teardown_fencing is None:
    return True          # 注释：“未写入时复核跳过（无锁可失）”

# 改后（A10）：
if self.claim_store is None:
    # 内存模式：根本没有锁文件，无锁可失（T01–T86 回归路径）。
    return True
if self._teardown_run_id is None or self._teardown_fencing is None:
    # A10 P0-1 fail-closed：身份缺失绝不能默认通过。
    return False
```

docstring 同步改写：fencing=None 是“无法证明持有锁”，必须按失锁处理。

### 6. `_safe_teardown()` 签名与 docstring（A9 L1365、L1384–1386 → A10 L1422、L1441–1445）

- 签名：`def _safe_teardown(self):` → `def _safe_teardown(self, allow_config_restore=True):`。
- docstring：“本函数保持无参签名”改为说明可选参数；T104/T113 的无参猴子补丁仍可直接调用原函数。

### 7. `_safe_teardown()` 失锁分支记 S2 状态（A9 L1404、L1413 → A10 L1463–1465、L1480–1482）

两处失锁分支（复核失败分支与 `except _TeardownLockLost` 分支）各追加：

```python
if self.teardown_state == "acquired":
    # A10 P0-1 S2：执行中/收尾中失锁。
    self.teardown_state = "lost-during-execution"
```

仅 state 为 `"acquired"` 时才置 S2；S1 状态（`"acquired-init-failed"`）不被覆盖。

### 8. `_safe_teardown()` S1 跳过恢复配置（A9 L1407 → A10 L1469–1473）

复核通过后、执行步骤前追加：

```python
if step == "恢复配置" and not allow_config_restore:
    # A10 P0-1 S1（取锁后初始化失败）：本 run 未改过配置，
    # 无物可恢复；跳过写操作并记 skipped，不记入 teardown_log。
    self.config_restore_skipped = True
    continue
```

### 9. `run_stage_e()` docstring 追加 A10 四态说明（A9 L1472 → A10 L1542–1550）

追加段落：S0 跳过（并注明 GT 第八轮所述路径与 A9 代码实际走向不符，见调查报告第一节）、S1 受限收尾、S2 沿用 A9、S3 释放失败不得报告成功、`_check_teardown_fencing()` 改 fail-closed。

### 10. `run_stage_e()` 资源获取重构（A9 L1507–1516 → A10 L1588–1623）

改前：外层 try 内直接 `acquire_lock()` → 读 fencing → 启动续租；任一步失败都穿出外层 try（只有 finally），收尾未走到、无已定义行为。

改后：

```python
self.teardown_state = ("never-acquired"
                       if self.claim_store is not None
                       else "no-lock-memory")
if self.claim_store is not None:
    try:
        self.claim_store.acquire_lock(expected.run_id)
    except StageRefused as exc:
        # S0：收尾按设计跳过；error 即原始获取失败。
        self.teardown_state = "never-acquired"
        error = exc
        raise
    lock_acquired = True
    self.teardown_state = "acquired"
    try:
        fencing = self._read_lock_fencing(expected.run_id)
        renewer = self.claim_store.start_renewal(expected.run_id)
        renewer_started = True
        self.last_renewer = renewer
    except StageRefused as exc:
        # S1：受限收尾后 raise 原异常。
        self.teardown_state = "acquired-init-failed"
        self._teardown_run_id = expected.run_id
        self._teardown_fencing = fencing
        teardown_errors = self._safe_teardown(
            allow_config_restore=False)
        error = exc
        raise
```

执行阶段与收尾调用本身不变；T109/T110 断言的消息（“读 fencing 失败”“续租线程启动失败”）因此保留。

### 11. `run_stage_e()` finally：S3 释放失败不得报告成功（A9 L1594–1600 → A10 L1703–1710）

改前注释：“只记录，不把已定的执行结果改写——安全不变量（不删他人锁）本身已成立。”

改后追加（**行为变更**）：

```python
self.lock_release_failed = True
if error is None:
    error = StageRefused(
        "锁释放失败：锁状态不可信，须人工恢复"
        "（失败即停止）")
```

已有原异常时保留原异常、只记 flag。T102/T113 不受影响：两处在 finally 前 error 已非空（T102 为 E 阶段 fencing 拒绝；T113 为收尾失锁），模拟结果两处均为 PASS。

### 12. 新增测试 T139–T142（A9 L7416 后插入 → A10 L7529–7753）

- T139（P0-1）：两真实子进程；P1 完整执行一次 E，P2 获取失败 0 写操作、不干扰 P1。
- T140（P0-1）：取锁后初始化失败两子情形，复用 T109/T110 注入手法，补写操作断言。
- T141（P0-2）：确定性钩子在复核通过后偷锁并写 NEW-HOLDER；替换前再复核必须发现、丢弃临时文件、拒绝替换。
- T142（P0-2）：同一钩子内竞争方 `_mutex_acquire(timeout=0.5)` 必须超时拒绝；本进程写操作正常完成 1 次。

### 13. `_a10_p1_worker` 与 `main()`（A9 L7581–7594 → A10 L7919–7968）

- 新增模块级工作函数 `_a10_p1_worker(store_dir, config_path, queue)`（A10 L7920–7953）：T139 第一进程，fork 内自建审批/期望/信任，慢操作 0.6 秒×5 约 3 秒。
- `main()` 输出头标题改为 A10；范围声明 138/138 改为 142/142，并加“锁获取失败四态收尾与配置恢复互斥原子写入”。

## 二、未改动项

- T01–T138 测试本体：`check()` 调用行逐行未变（137 处；T13 在 `main()` 里核对输出）。
- T102/T113 断言：未变（GT 第八轮已正式裁定接受）。
- 信任根验证、D 标记验证、E 审批验证、认领原子写、水位历史链、续租/接管互斥协议本身、日志脱敏、首次 S23 FAIL 记录。
- A9 六份原始证据：未动（SHA 见调查报告第八节）。

## 三、difflib 改动位置总览（A9 行号 → A10 行号）

| 改动 | A9 行 | A10 行 |
|---|---|---|
| 文件头标题 | L4 | L4 |
| 运行命令 | L149 | L154 |
| 修订依据段 | L6–12 | L6–12 |
| 修订点列表 | L16–32 | L16–37 |
| `__init__` teardown_state | L1128 | L1133–1140 |
| `__init__` after-check 钩子 | L1131–1138 | L1140–1151 |
| `_restore_config` | L1174–1200 | L1188–1251 |
| `_check_teardown_fencing` | L1328–1344 | L1380–1400 |
| `_safe_teardown` 签名/docstring | L1365、L1384–1386 | L1422、L1441–1445 |
| `_safe_teardown` 失锁记 S2 | L1404、L1413 | L1463–1465、L1480–1482 |
| `_safe_teardown` S1 跳过 | L1407 | L1469–1473 |
| `run_stage_e` docstring | L1472 | L1542–1550 |
| `run_stage_e` 资源获取 | L1507–1516 | L1588–1623 |
| `run_stage_e` finally S3 | L1594–1600 | L1703–1710 |
| 新增测试 T139–T142 | （L7416 后插入） | L7529–7753 |
| `_a10_p1_worker` | （L7581 前插入） | L7920–7953 |
| `main()` 标题/范围 | L7582、L7591、L7594 | L7955、L7964–7965、L7968 |
