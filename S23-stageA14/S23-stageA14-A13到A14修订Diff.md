# S23 A13 → A14 修订 Diff

- 基线：A13 固定提交 `48b8ee5a2d83cc5baddbecf4f974760a1df25faf`，`S23-stageA13/s23_stageA13_simulation.py`（9,046 行，SHA `f808b14e980df281ac1d9d9fe3c834e70924190c5874d5c91e26fe99f093a07d`）。
- 修订后：`S23-stageA14/s23_stageA14_simulation.py`（9,588 行，+542 行，SHA 见 SHA-256 清单）。
- 比对方法：`difflib.SequenceMatcher` 逐行比对；`check()` 调用行逐项比对；两遍模拟运行核对。
- 本文件只记改动本身；改动理由与核实证据见技术调查报告，修法条文见最小修正方案。

## 一、改动总览

`difflib` 改动块共 44 处，全部落在以下 9 个区域；其余行逐行一致。

| 区域 | A13 行 | A14 行 | 改动 |
|---|---|---|---|
| 文件头（标题、修订依据、A14 修订点） | L3–L16 | L3–L42 | 改标题与依据；新增 A14 修订点（2 项 P1 + 1 项 P2）；原 A12 节改列为 A13 回顾 |
| `__init__`（新路径、新注入档、新钩子） | L2207、L2240 | L2233–L2236、L2270–L2279 | 新增 `tmp_mutex_path`；新增 `fail_claim_lock_write_mode` / `fail_intent_write_mode` / `_tmp_sweep_hook` |
| 互斥锁机制参数化（5 个函数） | L2296–L2531 | L2336–L2581 | 各加 `mutex_path=None` 参数；函数内 `self.mutex_path` 改为局部 `path`；不传参行为不变 |
| `acquire_lock()`（docstring + 写块） | L2581、L2630 | L2631–L2633、L2682–L2696 | docstring 加 A14 说明；写后加长度检查（短写抛 `OSError`） |
| `_takeover_lock()`（docstring + 意向写块 + finally） | L2814、L2855、L2858 | L2880–L2881、L2923–L2957、L2960–L2963 | docstring 加 A14 说明；意向写后加长度检查（短写按 inode 删残留并返回 `False`）；finally 的 `os.close(fd)` 加 `OSError` 容错 |
| `claim_approval()`（docstring + 本体） | L3124、L3135、L3142、L3144 | L3229–L3232、L3244–L3252、L3260、L3263–L3274 | docstring 加 A14 说明；`.tmp` 写 + fsync + replace 改走专用锁；`replaced` 标志区分两种释放失败拒绝 |
| `recover()`（docstring + 本体）与新方法 `_cleanup_stale_tmp_files()` | L3180、L3189、L3235–L3242 | L3311–L3314、L3323–L3326、L3373–L3439 | docstring 加 A14 说明与 `.tmp` 清理说明；删除分支外 `.tmp` 循环；新增安全清扫方法 |
| 新增测试 T156–T161 与工作函数 | L8781、L8821 | L8978–L9262、L9303–L9361 | T156–T161（各 2 处 `check()`）；`_a14_claim_tmp_holder_worker`、`_a14_claim_racer_worker` |
| `main()`（标题与范围声明） | L9003、L9015、L9018 | L9544、L9556–L9557、L9560 | 标题改为 A14；范围声明加两项；“155/155”改为“161/161” |

## 二、逐项 Diff

### 1. 文件头（A13 L3–L16 → A14 L3–L42）

- 标题：`S23 A13 修订版纯模拟测试：互斥锁短写检测、recover() 互斥锁安全门` → `S23 A14 修订版纯模拟测试：recover() .tmp 并发安全、认领锁与接管意向短写检测`。
- 修订依据：GT 第十一轮 A12 → GT 第十二轮 A13（2026-12-03 00:50 用户贴回全文；155/155 接受；两项指定 P1 修订通过、T153 修订通过、T154/T155 通过；差距 A 有条件接受；新增 P1 与两处短写待修；A14 交 GT 第十三轮独立审查）。
- 新增“相对 A13 的修订点（GT 第十二轮独立审查，2 项 P1 + 1 项 P2）”一节（P1 .tmp 并发安全、P1 认领锁短写、P2 接管意向短写、保留声明）；原“相对 A12 的修订点”一节改列为“A13 修订点回顾（GT 第十一轮，历史记录，本轮未改）”，其下三条（P1-1、P1-2、T153）原文未动。

### 2. `__init__`（A13 L2207、L2240 → A14 L2233–L2236、L2270–L2279）

- 新增 `self.tmp_mutex_path = os.path.join(directory, "claim-tmp.lock")`（A14 L2236）及注释：专用 `.tmp` 互斥锁，与续租/接管互斥锁是两个独立文件，只串行化认领写 `.tmp` 与清扫。
- 新增 `self.fail_claim_lock_write_mode = None`、`self.fail_intent_write_mode = None`（A14 L2245–L2252 注释：`"write-short"` 时只写前 10 字节且不抛异常）。
- 新增 `self._tmp_sweep_hook = None`（A14 L2253–L2256 注释：仅测试用，供 T160 精确制造竞争）。

### 3. 互斥锁机制参数化（A13 L2296–L2531 → A14 L2336–L2581）

5 个函数各加 `mutex_path=None` 参数，函数内原 `self.mutex_path` 引用改为局部 `path = mutex_path or self.mutex_path`，内部互调透传 `path`：

| 函数 | A13 定义行 | A14 定义行 | 改动 |
|---|---|---|---|
| `_mutex_unlink_if_identity` | L2295 | L2335 | 签名加参；3 处 `self.mutex_path` → `path` |
| `_mutex_acquire` | L2347 | L2388 | 签名加参；2 处 `self.mutex_path` → `path`；`_mutex_unlink_if_identity` 与 `_cleanup_residual_mutex` 调用透传 `path`；docstring 加 A14 参数说明 |
| `_mutex_release` | L2445 | L2491 | 签名加参；1 处 `self.mutex_path` → `path`；`_mutex_unlink_if_identity` 调用透传 `path` |
| `_cleanup_residual_mutex` | L2463 | L2510 | 签名加参；3 处 `self.mutex_path` → `path` |
| `_mutex_release_checked` | L2518 | L2567 | 签名加参；`_mutex_release(token)` → `_mutex_release(token, path)` |

不传参的调用点（续租/接管/意向清理/恢复配置、全部旧测试）走默认路径，行为不变；`fail_mutex_write_mode` 与 `fail_mutex_release_contexts` 注入对两把锁同样生效。

### 4. `acquire_lock()`（A13 L2581、L2630 → A14 L2631–L2633、L2682–L2696）

- docstring 追加：“A14 改（GT 第十二轮 P1）：写后检查 written == len(payload)，静默短写一律按写入失败处理（抛 OSError 走身份核验清理，不返回 True）。”
- 写块：`fail_claim_lock_write_mode == "write-short"` 时只写前 10 字节；随后 `if written != len(payload): raise OSError("认领锁文件短写：实际写入 %d 字节，请求 %d 字节")`；检查点在 `fsync` 注入分支之前。`except OSError` 分支与 `_cleanup_residual_lock()` 未改。

### 5. `_takeover_lock()`（A13 L2814、L2855、L2858 → A14 L2880–L2881、L2923–L2957、L2960–L2963）

- docstring 追加：“A14 改（GT 第十二轮 P2）：意向写后检查写入长度，短写按失败处理并按 inode 核对删除自建意向残留，不走到二次确认 / 换锁。”
- 意向写块：先拼 `intent_payload`；`fail_intent_write_mode == "write-short"` 时只写前 10 字节；随后 `if intent_written != len(intent_payload):` 分支——`fstat(fd)` 取 inode → `close(fd)` → `os.stat(intent_path)` 比对 inode/dev 一致才 `unlink` → `return False`。
- inner `finally` 的 `os.close(fd)` 加 `try/except OSError` 容错（短写分支已关过一次 fd，再关会抛 `OSError`）。

### 6. `claim_approval()`（A13 L3124、L3135、L3142、L3144 → A14 L3229–L3232、L3244–L3252、L3260、L3263–L3274）

- docstring 追加 A14 说明（专用锁串行化；释放失败时已落盘即已用、不可撤销）。
- 本体：新增 `replaced = False`；`.tmp` 写 + fsync + `os.replace` 移入 `_mutex_acquire(mutex_path=self.tmp_mutex_path)` / `finally: _mutex_release_checked(mutex_token, "claim-approval", mutex_path=self.tmp_mutex_path)` 之间；`replaced` 为真且释放失败 → “认领记录已落盘但互斥锁释放失败…已认领、不可撤销，须人工恢复”；为假且释放失败 → “认领记录写入失败且互斥锁释放失败…未认领，互斥锁现场须人工恢复”。`_update_consumed_mirror()` 位置未变（在 `finally` 之后）。

### 7. `recover()` 与 `_cleanup_stale_tmp_files()`（A13 L3180、L3189、L3235–L3242 → A14 L3311–L3314、L3323–L3326、L3373–L3439）

- docstring：`.tmp` 清理条目改为收进 `_cleanup_stale_tmp_files()` 的说明；追加 A14 P1 条目（live/expired-live 不得清理；absent 须持锁重读；与 `claim_approval()` 由同一专用锁串行化）。
- 本体：`elif status == "expired-live"` 后追加 `"tmp-cleanup-skipped-live-lock"` 并 `return`；新增 `else` 分支（`absent` 调清扫，其余记跳过标记并 `return`）；打破成功路径末尾调清扫；**删除 A13 L3235–L3242 的分支外 `.tmp` 循环**。
- 新增 `_cleanup_stale_tmp_files()`（A14 L3387–L3440）：取专用锁（失败记 `"tmp-cleanup-skipped-mutex-busy"`）→ 重读状态（live/expired-live/unparseable 记 `"tmp-cleanup-skipped-live-lock"` 并返回）→ 钩子 → 逐文件 `os.replace` 到 `.sweep-junk-<pid>-<name>` 再 `unlink`（改名失败记 `"remove-tmp-skipped:*"`，删失败记 `"remove-tmp-failed:*"`）→ finally 释放（失败记 `"tmp-cleanup-mutex-release-failed"`）。

### 8. 新增测试与工作函数（A13 L8781、L8821 → A14 L8978–L9262、L9303–L9361）

- T156（A14 L8979–L9021）、T157（L9022–L9066）、T158（L9067–L9115）、T159（L9116–L9162）、T160（L9163–L9225）、T161（L9226–L9262），各 2 处 `check()` 调用，共 +12 处。
- `_a14_claim_tmp_holder_worker`（A14 L9303–L9340）：取认领锁后写认领 `.tmp` 并保持 fd 打开，等指令后释放。
- `_a14_claim_racer_worker`（A14 L9341–L9361）：等钩子信号后取认领锁并调 `claim_approval()`，报告认领完成时间（monotonic）。

### 9. `main()`（A13 L9003、L9015、L9018 → A14 L9544、L9556–L9557、L9560）

- 标题改为 `S23 A14 修订版纯模拟：recover() .tmp 并发安全、认领锁与接管意向短写检测`；范围声明加“recover() .tmp 并发安全清扫、认领锁与接管意向短写检测”；“155/155 不能升级为真实脚本安全验收通过”改为“161/161 …”。

## 三、本轮设计修正记录（首轮模拟跑出，已落地，非 GT 原文）

1. **共用锁 → 专用锁（附带发现一）**：第一版 `claim_approval()` 与清扫共用续租/接管互斥锁，首轮 159/161，T112 FAIL——`renew_lease()` 持锁期间卡在 `_renew_write_hook()`，认领的 `_mutex_acquire()` 5 秒超时先于 `"续租线程未退出"` 抛出。改为专用 `.tmp` 互斥锁（`claim-tmp.lock`）后 T112 通过。互斥锁机制参数化（第 5 节）即为此所做，默认路径行为不变。
2. **指纹删意向 → inode 删意向（附带发现二）**：第一版短写分支调新增 helper `_cleanup_own_intent()`（指纹核对），首轮 T159 FAIL——截断意向内容不可解析，`_read_intent()` 返回 `None`，helper 是空操作，残留堵住后续接管。改为 O_EXCL 创建时的 inode 核对后直接删除；`_cleanup_own_intent()` 已删除（全文件 0 命中）。
3. **T161 断言笔误（附带发现三）**：第二轮 160/161，仅 T161 FAIL——行为正确，断言查错互斥锁文件（`mutex_path` 而非 `tmp_mutex_path`）。只改测试断言一行，代码未动；最终代码两遍 161/161。

## 四、未改动

- T01–T155 的 339 处 `check()` 调用行：逐行未变、顺序未变（T153 修订过的 2 处与 A13 一致）；T102（95 行）、T113（47 行）本体逐行一致，仅行号后移。
- A13 六份原始证据、A9–A12 原始证据：SHA 复算未改动（见 SHA-256 清单）。
- `WatermarkHistory.recover()`、`WatermarkStore.recover_temp()`、`_cleanup_residual_lock()`、`_cleanup_residual_mutex()` 本体（除参数化一行外）、`_cleanup_stale_intent()`、`renew_lease()`、`release_lock()`、`_update_consumed_mirror()`：未改。
