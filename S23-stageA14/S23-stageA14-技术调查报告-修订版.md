# S23 A14 技术调查报告（修订版）

- 针对：GT 第十二轮 A13 独立审查（2026-12-03 00:50 用户贴回全文；A13 六份交付物全部核实，SHA-256 独立复算 6/6 一致，155/155 模拟结果接受；两项指定 P1 修订通过、T153 修订通过、T154/T155 通过；差距 A 有条件接受（模拟层接受，真实部署时须有明确人工恢复告警映射）；但新增 P1（recover() .tmp 并发安全不通过）与两处短写待修，整体暂缓签署，增加 A14 两项 P1 与一项 P2 补充，不批准 B/C/D/E）。
- 性质：只改模拟代码（`MockScriptRun`）与模拟测试；不改真实项目文件、不启动服务、不连正式数据库、不执行 WAL/备份/恢复。真实脚本的对应修改须另行出方案、另行审批（B 阶段）。
- 原则：最小改动——只修 GT 第十二轮指出的三项问题；T01–T155 全部保留；T102/T113 断言不得修改；不扩大范围，不重构无关代码。互斥锁机制参数化一处（`mutex_path`，默认原路径）只为新增专用 .tmp 互斥锁，其余调用点不传参、行为不变（见第一节附带发现一）。
- 结论先行：GT 三项主张逐项核实，**全部属实**（第一节）；修法已落地模拟代码，161/161 通过、退出码 0、两遍一致（第七节）；A13 六份原始证据与 A9–A12 原始证据 SHA 复算未改动（第六节）；A14 交 GT 第十三轮独立审查。

## 第一节 GT 三项主张逐项核实（先核实、再落方案）

核实方法：对照 A13 模拟代码原文（`S23-stageA13/s23_stageA13_simulation.py`，SHA-256 `f808b14e980df281ac1d9d9fe3c834e70924190c5874d5c91e26fe99f093a07d`）逐项核对，不照抄 GT 的说法。核实结论：**三项主张全部属实**，无不属实、无部分属实。

### （一）P1：recover() 的 .tmp 清理存在绕过安全门的路径——属实

GT 原文（第十二轮审查，P1 节）：“A13 的 recover() 结构是 if status in ("expired-dead", "empty-stale") 时调 _cleanup_stale_intent()（两项安全门）…elif status == "expired-live" 时记 live-expired-lock-kept，随后在状态分支之外执行 .tmp 清理（遍历 claims_dir 中 .tmp 后缀文件并 os.unlink）。因此 live、expired-live、absent 状态下，recover() 在没有取得互斥锁时仍会清理 .tmp。”

核实（A13 代码原文）：

- `DiskClaimStore.recover()` 定义 A13 L3172；状态分支 A13 L3174–L3234：`if status in ("expired-dead", "empty-stale")` 内调 `_cleanup_stale_intent()` 并设两项安全门（A13 L3193–L3208）；`elif status == "expired-live"` 只记 `"live-expired-lock-kept"`（A13 L3233–L3234）。
- `.tmp` 清理循环 A13 L3235–L3242，与 `if/elif` 平级、位于函数末尾、无条件执行：

```python
for name in sorted(os.listdir(self.claims_dir)):
    if name.endswith(".tmp"):
        try:
            os.unlink(os.path.join(self.claims_dir, name))
            actions.append("removed-tmp:%s" % name)
        except OSError:
            actions.append("remove-tmp-failed:%s" % name)
```

- 状态覆盖核对：`live`——`if/elif` 均不命中，直接落到循环；`expired-live`——`elif` 只记标记，随后落到循环；`absent`——`if/elif` 均不命中，直接落到循环。三路均未取得互斥锁：`recover()` 内唯一取互斥锁的调用是 `_cleanup_stale_intent()`，只在 `expired-dead`/`empty-stale` 路径执行，且安全门拒绝时直接 `return`，根本到不了循环；其余三路从未取锁。**属实。**
- 危害链核实（GT 原文第二段）：“claim_approval() 的流程是：要求调用方已经持有认领锁，创建 claims/approval_id.tmp，写入认领记录，fsync，最后通过 os.replace() 原子替换正式认领文件——.tmp 不只是历史垃圾文件，也可能是正在执行的认领操作所使用的临时文件。”核实（A13 `claim_approval()` L3119–L3150）：L3133 `tmp_path = os.path.join(self.claims_dir, approval_id + ".tmp")`；L3138–L3144 写认领记录 + `flush()` + `os.fsync(f.fileno())`；L3145 `os.replace(tmp_path, target)`。与 GT 描述逐字相符。**属实。** 因此另一进程的 `recover()` 确可在认领写一半时删掉正在使用的 `.tmp`，造成认领写入失败、认领流程异常中断、产生不必要的人工恢复。
- T155 未覆盖此场景——属实：T155（A13 L8719 起）测试的是 expired-dead 锁 + 另一进程持有互斥锁时 `recover()` 的拒绝；它不构造“活动锁 + 正在写入的 .tmp”的场景，`recover()` 在该场景下的删 `.tmp` 行为无测试覆盖。新增 T156/T157/T160 正对此缺口。

### （二）P1：认领锁短写（acquire_lock() L2630）——属实

GT 原文：“acquire_lock() 约 L2630，os.write(fd, payload) 后未检查长度，静默短写可能导致无效认领锁，但函数仍返回 True。”

核实（A13 代码原文）：`acquire_lock()` 定义 A13 L2570；写块 A13 L2630–L2634：

```python
written = os.write(fd, payload)
if self.fail_lock_write_mode == "fsync":
    raise OSError("模拟锁文件 fsync 失败")
os.fsync(fd)
```

`written` 被赋值后，除 `fail_lock_write_mode == "fsync"` 的注入分支外无任何使用；全文件 `grep "written == len(payload)"` 在 A13 中只命中 `_mutex_acquire()` 一处（A13 P1-1 新增的检查），`acquire_lock()` 内 0 命中。短写时函数照常 `fsync`、关 `fd`、`return True`（A13 L2650），锁文件实为截断 JSON（与 A12 `_mutex_acquire()` 短写问题同一机理，见 A13 报告第一节（一）附带发现）。**属实。** 行号核对：GT 称“约 L2630”，实测恰为 L2630。

### （三）P2：接管意向短写（_takeover_lock() L2855）——属实

GT 原文：“_takeover_lock() 约 L2855，os.write() 返回值直接丢弃，意向文件可能截断，造成接管意向残留。”

核实（A13 代码原文）：`_takeover_lock()` 定义 A13 L2805；意向写块 A13 L2855–L2857：

```python
os.write(fd, json.dumps(intent, sort_keys=True).encode("utf-8"))
os.fsync(fd)
```

`os.write()` 以表达式语句调用，返回值未赋值、未检查；随后直接 `fsync`、关 `fd`、进入二次确认与换锁。短写时意向文件实为截断 JSON，`_takeover_lock()` 仍可能走到换锁；截断意向残留后，`_cleanup_stale_intent_locked()` 对其按“解析失败的残留须超过 5 秒未变才删”处理（A13 `_intent_is_stale()`），5 秒内即堵住后续接管（`os.open(intent_path, O_EXCL)` 报 `FileExistsError` 即返回 `False`）。**属实。** 行号核对：GT 称“约 L2855”，实测恰为 L2855。

### 附带发现（首轮模拟跑出，非 GT 原文，修法时一并处理）

#### 附带发现一：共用续租/接管互斥锁会使卡住的续租线程堵住认领——T112 回归失败

- 经过：A14 第一版按直觉设计——`claim_approval()` 与 `_cleanup_stale_tmp_files()` 共用续租/接管互斥锁（`_mutex_acquire()` 默认路径）。首轮模拟 159/161，T112 FAIL（另 T159 FAIL 见附带发现二）。
- 根因（已核实）：`renew_lease()` 在持互斥锁期间调 `_renew_write_hook()`（A14 L3100–L3101，A13 同位置），临界区含“写临时文件→钩子→os.replace”。T112（A8 P0-3，L7031 起）让续租线程卡在钩子 30 秒、持互斥锁不放；`run_stage_e` 主流程随后调 `claim_approval()`，`_mutex_acquire()` 5 秒超时即抛 `StageRefused("互斥锁获取超时…")`，先于 `stop_renewal()` 的 `"续租线程未退出"` 抛出，`phase112["msg"]` 不含该字面，断言失败。锁确实未释放、线程确实存活——只错消息，不错安全姿态；但 T112 断言必须保留，不得改测试迁就代码。
- 结论：**认领与清扫不得共用续租/接管互斥锁。** 修法改为专用 `.tmp` 互斥锁（`claim-tmp.lock`，见第二节），续租/接管永不触碰；T112 在修正后通过（第七节）。

#### 附带发现二：指纹 helper 删不掉截断的接管意向——T159 失败

- 经过：A14 第一版短写分支调新增 helper `_cleanup_own_intent()`（指纹核对后删除）。首轮模拟 T159 FAIL：`acquire_lock()` 三次重试后仍以 `StageRefused("认领锁获取失败：重试后仍被占用")` 拒绝。
- 根因（已核实）：短写意向只写了前 10 字节，内容不可解析；`_read_intent()` 对截断内容返回 `None`，指纹核对无从谈起，helper 是空操作；截断意向残留后，后续 `_takeover_lock()` 在 `os.open(intent_path, O_EXCL)` 即报 `FileExistsError` 返回 `False`，且 `_intent_is_stale()` 对解析失败残留要求“超过 5 秒未变才删”，5 秒内堵死。
- 结论：**截断意向不能用指纹删。** 修法改为 O_EXCL 创建时的 inode 核对后直接删除（见第四节）；`_cleanup_own_intent()` 已删除（全文件 0 命中）。

#### 附带发现三：T161 断言笔误（测试错、代码对）

- 经过：修正补丁后第二轮模拟 160/161，仅 T161 FAIL。核查：行为正确——认领记录已落盘、拒绝消息含“已落盘”“人工恢复”、专用锁文件仍在；断言错——它查的是共用互斥锁文件 `store161.mutex_path` 是否存在，而本轮认领只建专用锁 `store161.tmp_mutex_path`，共用锁文件根本不存在。
- 处理：只改测试断言一行（查 `tmp_mutex_path`），代码未动。第三轮（最终代码第一遍）161/161。

## 第二节 P1 修法：recover() .tmp 并发安全

### 2.1 设计：专用 .tmp 互斥锁 + 持锁重读状态 + 改名再删

新增 `_cleanup_stale_tmp_files()`（A14 L3387 起），`recover()` 本函数体不再直接删任何 `.tmp`。删除只允许同时满足两项：

1. **本进程已取得专用 .tmp 互斥锁**（`claim-tmp.lock`，A14 L2236，`__init__` 中与 `claim.lock` 同目录）。这把锁只串行化两件事：`claim_approval()` 的 `.tmp` 写 + fsync + replace，以及其他恢复进程的清扫。续租（`renew_lease()`）、接管（`_takeover_lock()`）、意向清理（`_cleanup_stale_intent()`）永不触碰这把锁——附带发现一的教训。
2. **持锁后立即重读认领锁状态**，状态为 `absent`，或打破成功后的 `expired-dead` / `empty-stale`，才进入删除循环；`live`、`expired-live`、`unparseable` 一律跳过（动作清单记 `"tmp-cleanup-skipped-live-lock"`，不删）。

其余规则：

- **年龄（mtime 新旧）不作安全条件**：崩溃残留 `.tmp` 本身就是秒级新文件（T75 的残留即新写），旧文件也可能是正在写入的 `.tmp`；GT 明令“不能只依据一次旧的锁状态读取”，年龄连一次状态读取都不是。
- **逐文件改名到唯一垃圾名再删**（`.sweep-junk-<pid>-<name>`）：`os.replace(src, junk)` 是原子改名，改名瞬间其他进程新建的同名 `.tmp` 不会被误删；改名失败（文件已被他人删/改）即跳过该文件，记 `"remove-tmp-skipped:<name>"`。
- **获取锁失败即跳过**：`_mutex_acquire()` 超时抛 `StageRefused` 时记 `"tmp-cleanup-skipped-mutex-busy"` 并返回，不删、不等、不重试。
- **释放失败只记标记**：清扫已完成，释放失败不撤销已删文件，动作清单追加 `"tmp-cleanup-mutex-release-failed"`，供调用方转人工恢复（与 A12 P1-2 统一释放结果处理同一口径）。

### 2.2 recover() 改后结构（A14 L3303 起）

```python
status, _owner = self._lock_status()
if status in ("expired-dead", "empty-stale"):
    cleanup_result = self._cleanup_stale_intent()
    if not cleanup_result.get("acquired"):
        actions.append("recover-refused-mutex-not-acquired")
        return actions
    if cleanup_result.get("mutex_release_failed"):
        actions.append("intent-cleanup-mutex-release-failed")
        actions.append("recover-refused-mutex-release-failed")
        return actions
    # …意向串行化打破（A13 原样保留）…
elif status == "expired-live":
    actions.append("live-expired-lock-kept")
    actions.append("tmp-cleanup-skipped-live-lock")
    return actions
else:
    # live / unparseable：一律不碰 .tmp；absent：由安全清扫处理。
    if status == "absent":
        actions.extend(self._cleanup_stale_tmp_files())
    else:
        actions.append("tmp-cleanup-skipped-live-lock")
    return actions
actions.extend(self._cleanup_stale_tmp_files())
return actions
```

- A13 安全门（`acquired` / `mutex_release_failed` 两项）原样保留，位置、断言、拒绝标记均未变（T153 逐行一致，第六节）。
- 打破成功后的 `expired-dead` / `empty-stale` 路径：删锁后仍走 `_cleanup_stale_tmp_files()`；清扫内持锁重读状态——若期间锁被他人新建为 `live`，重读即跳过；若仍为 `expired-dead`，继续清扫。打破被跳过（`break-skipped-intent-busy` / `break-skipped-lock-changed` / `break-expired-lock-failed`）时同样走清扫，重读状态决定删不删，不凭打破前的旧读数删。
- A13 的分支外 `.tmp` 循环（A13 L3235–L3242）已删除，全文件无第二处直接删 `claims/*.tmp` 的路径（`grep "os.unlink(os.path.join(self.claims_dir" ` 在 A14 中 0 命中；`WatermarkStore.recover_temp()` 只删水位 `.tmp`，不碰 `claims/`，不是绕过路径；`WatermarkHistory.recover()` 不碰 `.tmp`）。

### 2.3 claim_approval() 改走同一专用锁（A14 L3224 起）

`.tmp` 写 + fsync + `os.replace` 全程在专用 `.tmp` 互斥锁内串行化（`_mutex_acquire(mutex_path=self.tmp_mutex_path)`，释放走 `_mutex_release_checked(..., "claim-approval", mutex_path=...)`）：

- 清扫进行时，认领写不到一半被删——因为清扫持锁，认领的 `_mutex_acquire()` 会等到清扫释放后才写。
- 认领写进行时，清扫看不到半成品 `.tmp`——因为认领持锁，清扫的 `_mutex_acquire()` 会等到认领释放后才重读状态、删文件；此时 `.tmp` 已被 `os.replace` 换成正式认领文件，不在删除范围。
- 释放失败不掩盖已落盘事实：`replaced` 标志区分两种情形——已落盘时报“认领记录已落盘但互斥锁释放失败：审批 … 已认领、不可撤销，须人工恢复”；未落盘时报“认领记录写入失败且互斥锁释放失败：审批 … 未认领，互斥锁现场须人工恢复”。两种情形一律抛 `StageRefused`，不得静默返回记录假装正常成功。
- 互斥锁机制参数化（A14 L2388 `_mutex_acquire(timeout=5.0, mutex_path=None)`、L2567 `_mutex_release_checked(token, context, mutex_path=None)`，及 `_mutex_unlink_if_identity` / `_mutex_release` / `_cleanup_residual_mutex` 同样加参，默认原路径）：不传参的调用点（续租/接管/意向清理/恢复配置）走原路径、行为不变；`fail_mutex_write_mode` 注入与 `fail_mutex_release_contexts` 注入对两把锁同样生效（同一机制、不同文件）。参数化改动只落在互斥锁机制内部 5 个函数，`difflib` 比对落点见第六节。

### 2.4 为什么不是“把 .tmp 清理挪到另一个 if 分支”

GT 明令禁止的正是这种做法。本轮修法不挪分支，而改并发条件本身：删除的充分条件从“一次旧的锁状态读取”改为“持专用锁 + 持锁后立即重读状态 + 状态允许 + 原子改名再删”四项合取；认领侧同样持同一把锁写 `.tmp`。两边不持锁就都不动 `.tmp`，竞争窗口由锁关闭，不由分支位置关闭。

## 第三节 P1 修法：认领锁短写检测（acquire_lock()）

### 3.1 改前（A13 L2630–L2634）

```python
written = os.write(fd, payload)
if self.fail_lock_write_mode == "fsync":
    raise OSError("模拟锁文件 fsync 失败")
os.fsync(fd)
```

`os.write()` 返回实际写入字节数，不保证等于请求长度；静默短写时函数照常 fsync、关 fd、返回 `True`，锁文件实为截断 JSON（见第一节（二））。

### 3.2 改后（A14 L2680–L2700，检查 L2689–L2696）

```python
if self.fail_claim_lock_write_mode == "write-short":
    # A14 测试注入（仅测试用）：只写前 10 字节且不抛异常，
    # 模拟 os.write() 静默短写；随后长度检查须捕获，不得
    # 走到 fsync / 返回 True。
    written = os.write(fd, payload[:10])
else:
    written = os.write(fd, payload)
if written != len(payload):
    # A14 P1 认领锁短写（GT 第十二轮）：短写一律按写入失败
    # 处理——抛 OSError，走现有 except OSError →
    # _cleanup_residual_lock() 身份核验清理流程；不 fsync、
    # 不返回 True。
    raise OSError(
        "认领锁文件短写：实际写入 %d 字节，请求 %d 字节"
        % (written, len(payload)))
if self.fail_lock_write_mode == "fsync":
    raise OSError("模拟锁文件 fsync 失败")
os.fsync(fd)
```

- 检查点在 `fsync` 注入分支之前：短写不走到 `fsync`，更不返回 `True`。
- 短写抛出的 `OSError` 走现有 `except OSError` 分支（A14 L2701 起）：调 `_cleanup_residual_lock(fd, run_id, written)` 身份核验清理；截断内容无法解析时清理返回 `False`，拒绝消息为“认领锁写入失败：…；残留锁身份无法确认，已保留现场，须人工恢复（失败即停止）”；内容完整且归属本进程本次创建时清理返回 `True`，拒绝消息为“已清理”。不重试。`_cleanup_residual_lock()` 本身未改（A11 身份核实规则继续适用：空且 `written==0`、或内容可解析且 `owner_pid`/`run_id` 为本进程本次运行，才删；截断内容一律保留）。
- 与 A13 P1-1（`_mutex_acquire()` 短写）同一修法口径：检查位置、失败路径、拒绝消息结构一致；两处写点各有自己的注入档（互斥锁用既有 `fail_mutex_write_mode`，认领锁用新增 `fail_claim_lock_write_mode`），互不干扰。
- `acquire_lock()` docstring 追加 A14 说明（A14 L2629–L2630）。

### 3.3 测试注入

- `DiskClaimStore` 的 `fail_claim_lock_write_mode` 新增一档 `"write-short"`（A14 L2245–L2248）：只写前 10 字节且不抛异常。原有三档（`"write-empty"` / `"write-partial"` / `"fsync"`，走 `fail_lock_write_mode`）行为未变。
- 新增 T158（见第五节）。

## 第四节 P2 修法：接管意向短写检测（_takeover_lock()）

### 4.1 改前（A13 L2855–L2857）

```python
os.write(fd, json.dumps(intent, sort_keys=True).encode("utf-8"))
os.fsync(fd)
```

返回值直接丢弃；短写时意向文件截断，后续流程仍可能走到二次确认与换锁（见第一节（三））。

### 4.2 改后（A14 L2923–L2963，检查 L2931–L2953）

```python
intent_payload = json.dumps(intent, sort_keys=True).encode("utf-8")
if self.fail_intent_write_mode == "write-short":
    # A14 测试注入（仅测试用）：只写前 10 字节且不抛异常，
    # 模拟 os.write() 静默短写；随后长度检查须捕获，不得
    # 走到 fsync / 二次确认。
    intent_written = os.write(fd, intent_payload[:10])
else:
    intent_written = os.write(fd, intent_payload)
if intent_written != len(intent_payload):
    # A14 P2 接管意向短写（GT 第十二轮）：短写按失败处理——
    # 关 fd 后按 inode 核对删除自建意向残留并返回 False，不走到
    # 二次确认 / 换锁；意向文件截断不得留作接管意向残留。
    try:
        st_fd = os.fstat(fd)
    except OSError:
        st_fd = None
    try:
        os.close(fd)
    except OSError:
        pass
    if st_fd is not None:
        try:
            st_path = os.stat(intent_path)
        except OSError:
            st_path = None
        if (st_path is not None
                and st_fd.st_ino == st_path.st_ino
                and st_fd.st_dev == st_path.st_dev):
            try:
                os.unlink(intent_path)
            except OSError:
                pass
    return False
os.fsync(fd)
```

- 短写按失败处理：返回 `False`，`acquire_lock()` 的重试循环随后继续（3 次均失败后以 `StageRefused("认领锁获取失败：重试后仍被占用")` 拒绝）；不走到二次确认、换锁、写后核对。
- 残留删除用 **O_EXCL 创建时的 inode 核对**：`fstat(fd)` 取刚创建文件的 inode/dev，与 `os.stat(intent_path)` 比对一致才 `unlink`。不用指纹核对——截断内容无法解析，指纹无从谈起（附带发现二）。`_takeover_lock()` 的 `finally` 仍走统一释放（`_mutex_release_checked(mutex_token, "takeover")`）与意向身份清理（此时意向已删，`_read_intent` 返回 `None`，空操作）。
- `fail_intent_write_mode` 新增一档 `"write-short"`（A14 L2249–L2252）。`_takeover_lock()` docstring 追加 A14 说明。
- 与 P1 认领锁短写的区别只在失败形态：认领锁写失败抛 `OSError` 走残留清理（创建锁是 `acquire_lock()` 的主路径）；意向写失败返回 `False`（接管是 `acquire_lock()` 重试循环内的一步，返回 `False` 即本轮接管放弃，由循环决定是否重试）。两者都不返回成功、不留残留。

## 第五节 新增测试 T156–T161

| 测试 | 手法 | 关键断言 |
|---|---|---|
| T156 | 真实子进程（fork，`_a14_claim_tmp_holder_worker`，租约 120 秒）取认领锁后写认领 `.tmp` 并保持 fd 打开；父进程调 `recover()` | 动作清单含 `"tmp-cleanup-skipped-live-lock"`、不含任何 `removed-tmp:*`；`.tmp` 内容逐字节不变、文件仍在 |
| T157 | 同上，租约 2 秒、3 秒后再写 `.tmp`（锁已过期但持有进程仍存活 → expired-live） | 动作清单含 `"live-expired-lock-kept"` 与 `"tmp-cleanup-skipped-live-lock"`、不含任何 `removed-tmp:*`；`.tmp` 内容逐字节不变、文件仍在 |
| T158 | (a) `"write-short"` 注入；(b) 无注入正常写全对照 | (a) 拒绝消息含“短写”与“人工恢复”，锁文件仍在，残留恰 10 字节且无法解析，无 `True` 返回；(b) 返回 `True`，锁文件内容可解析且 `owner_pid`/`run_id` 与本进程一致，释放后无残留 |
| T159 | expired-dead 锁 + `fail_intent_write_mode = "write-short"` 注入；无注入对照同一 setup 接管 | (a) `acquire_lock()` 经 3 次重试后仍以 `StageRefused` 拒绝（不接管、不换锁），原始 `claim.lock` 内容逐字节不变、文件仍在，意向文件无残留；(b) 接管成功，锁换成本进程、`fencing` +1（3→4） |
| T160 | absent 状态 + 一个崩溃残留 `.tmp`；`_tmp_sweep_hook` 在清扫删除前放行真实子进程（`_a14_claim_racer_worker`），子进程立即取认领锁并调 `claim_approval()` | 动作清单含 `"removed-tmp:S23-APPROVAL-OLD.tmp"`（旧残留被删），不含 `"removed-tmp:<E_APPROVAL_ID>.tmp"`（新认领 `.tmp` 不被删）；认领记录文件完整、`approval_id`/`run_id` 一致；子进程认领完成时间（monotonic）晚于 `recover()` 返回时间（串行化证明）；新认领 `.tmp` 已不存在（已被 `os.replace` 换成正式文件） |
| T161 | 正常取锁后调 `claim_approval()`，`fail_mutex_release_contexts` 含 `"claim-approval"` 注入释放失败 | 认领记录已落盘（文件完整、`approval_id`/`run_id` 一致），`claim_approval()` 以 `StageRefused` 拒绝并报“已落盘”“人工恢复”，不得静默返回记录；专用 `.tmp` 互斥锁文件仍在（释放失败现场保留） |

- 新增测试只针对上述真实问题，不凑数；跨进程测试一律用真实子进程（fork），不用线程代替进程；子进程测试一律设 join 超时 + terminate 兜底（`_a9_join`），不留僵尸子进程。
- T156/T157 工作函数 `_a14_claim_tmp_holder_worker`（A14 L9303 起）、T160 工作函数 `_a14_claim_racer_worker`（A14 L9341 起）。
- T160 的钩子 `_tmp_sweep_hook`（A14 L2253–L2256，仅测试用）在 `_cleanup_stale_tmp_files()` 持锁、重读状态通过后、逐文件删除前调用；生产代码不依赖它。

## 第六节 保留项与核对

### 6.1 T01–T155 全部保留

- `difflib` 比对 A13 模拟（9,046 行）与 A14 模拟（9,588 行，+542 行）：T01–T155 的 339 处 `check()` 调用行全部存在、逐行未变、顺序未变；T153 修订过的 2 处 `check()` 调用行与 A13 一致（本轮未再动）；新增 12 处 `check()`（T156–T161 各 2 行）。
- T102（95 行）、T113（47 行）测试本体逐行一致，仅行号因前方补丁整体后移 197 行（T102：A13 L6512 → A14 L6709；T113：A13 L6907 → A14 L7104）。
- 全部改动只落在补丁区域（文件头、`__init__`、互斥锁机制 5 个函数、`acquire_lock()` 写块与 docstring、`_takeover_lock()` 意向写块与 docstring、`claim_approval()` docstring 与本体、`recover()` docstring 与本体、新方法 `_cleanup_stale_tmp_files()`、新工作函数、新增/修正测试、`main()` 标题与范围声明）。`difflib` 改动块共 44 处，逐块核对见修订 Diff。
- T137 三重回滚边界继续如实披露；Windows 五项待定事项全部保留；Linux flock 不得冒充 Windows 命名互斥锁验收；首次 S23 FAIL 永久保留；A9/A10/A11/A12/A13 原始证据未动。

### 6.2 A13/A12/A11/A10/A9 原始证据复算（未改动）

MUSE 已复算 A13 六份原始证据 SHA-256，与 A13 清单逐项一致（报告 `e198b8bc…`、模拟 `f808b14e…`、输出 `cac0dc99…`、修正方案 `3c0c2dc7…`、Diff `561233d4…`；清单本身不自含哈希）；A12 六份（报告 `31f4a84d…`、模拟 `978d869a…`、输出 `645e1951…`、修正方案 `6092add2…`、Diff `eff43e3a…`）、A11 六份、A10 六份、A9 六份亦逐项一致（完整值见 SHA-256 清单）。`S23-stageA9/`、`S23-stageA10/`、`S23-stageA11/`、`S23-stageA12/`、`S23-stageA13/` 内无任何文件被改动。

### 6.3 代码与注释一致性核对表（逐项核对代码和注释一致性）

| 位置 | 代码行为 | 注释/docstring 说法 | 一致？ |
|---|---|---|---|
| A14 L3303 `recover()` docstring | live/expired-live/unparseable 不碰 `.tmp`；absent 走安全清扫；A13 安全门保留 | “live/expired-live 锁下 recover() 不得执行 .tmp 清理；absent 状态的 .tmp 清扫须持互斥锁且持锁后重读状态；清扫与 claim_approval() 的 .tmp 写由同一专用 .tmp 互斥锁串行化” | 是 |
| A14 L3303 `recover()` 本体 | expired-live 记两标记后 `return`；live/unparseable 记跳过标记后 `return`；absent 调 `_cleanup_stale_tmp_files()`；expired-dead 打破后调之 | 注释“live / unparseable：一律不碰 .tmp；absent：…由 _cleanup_stale_tmp_files() 处理，不在本函数体直接删” | 是 |
| A14 L3387 `_cleanup_stale_tmp_files()` docstring | 取专用锁 → 重读状态 → live/expired-live/unparseable 跳过 → 钩子 → 改名再删 → finally 释放并记失败标记 | “只允许在同时满足两项时删除…年龄不作安全条件…逐文件改名到唯一垃圾名再删” | 是 |
| A14 L3387 本体 | `status in ("live", "expired-live", "unparseable")` 时记跳过标记并 `return`（finally 仍释放） | 与 docstring 第二项一致；early return 不跳过 finally | 是 |
| A14 L3224 `claim_approval()` docstring | `.tmp` 写 + fsync + replace 在专用锁内；释放失败按 `replaced` 分两种拒绝 | “全程在专用 .tmp 互斥锁内串行化…释放失败时认领记录已落盘即视为已用、不可撤销，报人工恢复” | 是 |
| A14 L3224 本体 | `replaced` 为真且释放失败 → “已落盘…”；为假且释放失败 → “写入失败且…”；两种都抛 `StageRefused` | 与 docstring 一致；`_update_consumed_mirror()` 在 finally 之后，释放失败时不执行（镜像滞后，认领文件为准，见第八节） | 是 |
| A14 L2388 `_mutex_acquire()` docstring | `mutex_path` 不传即默认锁；传 tmp 路径即服务于认领 `.tmp` 串行化 | “mutex_path 参数——不传即默认互斥锁；传 tmp 互斥锁路径时同一机制服务于认领 .tmp 串行化（与续租/接管互斥锁是两个独立文件，互不阻塞）” | 是 |
| A14 L2620 `acquire_lock()` docstring | 写后检查 `written == len(payload)`，短写抛 `OSError` 走身份核验清理，不返回 `True` | “写后检查 written == len(payload)，静默短写一律按写入失败处理（抛 OSError 走身份核验清理，不返回 True）” | 是 |
| A14 L2871 `_takeover_lock()` docstring | 意向写后检查长度，短写按 inode 核对删残留并返回 `False` | “意向写后检查写入长度，短写按失败处理并按 inode 核对删除自建意向残留，不走到二次确认 / 换锁” | 是 |
| A14 L2689 检查点 | `written != len(payload)` 在 `fsync` 注入分支之前 | 注释“检查点在 fsync 注入分支之前：短写不走到 fsync，更不返回 True”——代码：检查在 L2689，`fail_lock_write_mode == "fsync"` 在 L2697 之后 | 是 |
| A14 L2931 检查点 | `intent_written != len(intent_payload)` 在 `os.fsync(fd)` 之前；短写分支内先 `fstat` 再 `close` | 注释“关 fd 后按 inode 核对删除”——代码先 `fstat`（L2937）再 `close`（L2941），inode 取自未关闭的 fd，顺序正确 | 是 |
| A14 `main()` 范围声明 | “161/161 不能升级为真实脚本安全验收通过” | 输出头与范围声明一致；模拟只建模 MockScriptRun | 是 |

### 6.4 全部 recover() 分支排查（无绕过路径，A13 第三节 3.3 的延续）

| 定义 | 位置 | 是否受约束 / 是否绕过 |
|---|---|---|
| `DiskClaimStore.recover()` | A14 L3303 | 受约束；唯一调用 `_cleanup_stale_tmp_files()` 并删除 `claim.lock` 的恢复入口；门前无删锁路径；本体无直接删 `.tmp` 路径 |
| `DiskClaimStore._cleanup_stale_tmp_files()` | A14 L3387 | 唯一删 `claims/*.tmp` 的路径；持专用锁 + 持锁重读状态 + 改名再删 |
| `WatermarkHistory.recover()` | A14 L4095 | 不调用清扫、不碰 `claim.lock`、不碰互斥锁（水位历史链 `.bak` 恢复）；不是绕过路径 |
| `WatermarkStore.recover_temp()` | A14 L3849 | 只删水位 `.tmp`；不碰 `claim.lock` 与互斥锁、不碰 `claims/`；不是绕过路径 |

## 第七节 模拟运行记录

模拟代码 `s23_stageA14_simulation.py`（9,588 行，SHA-256 `d7e7d848582bcc62f13ceae5da455d0c30012ecf78579f7640bd137d35c4eac0`，503,577 字节）。

- 第一遍：161/161，退出码 0，输出头时间 2026-12-03 01:15:26 CST，Python 3.12.3；该遍输出即目录内模拟运行输出文件（37,532 字节，SHA-256 `936cdd5e477a984a27710c6d68f9678797556884bca679d3a73e812bd40e61b8`）。
- 第二遍：161/161，退出码 0，输出头时间 2026-12-03 01:19:54 CST。
- 两遍一致性：除时间行与非确定性标识外逐行一致；归一化后（时间戳、进程号、renew_nonce、竞争胜者身份、T114/T132 的墙钟时间戳与获胜子进程 PID）两份输出完全相同（归一化 diff 0 行）。原始逐行 diff 仅 2 处时变内容（T114、T132），均为时间戳、进程 PID、哪一个子进程恰好获胜，不变量（恰 1 获胜、锁一致、无残留）两遍均成立，不是测试结果差异。
- 假 token 字面量在两遍输出中均为 0 命中（程序化计数；输出全文仅两处出现 "token" 字样，均为测试描述：T01“无顶层 token”、T09 复现 `login["token"]` KeyError 与已打码 Cookie，无凭据原文；T13 在运行内逐项核对输出文本，PASS）。
- 验证跑后 ps 复核无残留 python 模拟进程（`ps -eo args | grep "^python3 -B s23_stageA14"` 无命中）。
- 作废跑说明：本轮曾先跑两遍中间代码——第一版（共用互斥锁 + 指纹删意向）159/161（T112、T159 FAIL，见第一节附带发现一、二），该两遍随即作废、未作交付依据；修正补丁（专用锁 + inode 删除）后跑一遍 160/161（仅 T161 FAIL，断言笔误，见附带发现三），该遍亦作废；最终代码（仅 T161 断言改一行）重新跑两遍（即本节第一、二遍），交付的模拟运行输出为最终代码的第一遍。

## 第八节 证据边界

- 模拟证明的是模拟逻辑，不能升级为真实脚本安全验收；模拟密钥均由固定测试种子派生，不是真实批准密钥；PROTECTED_DIR 与 EXPECTED_DIGEST 仍是待部署确认的参数；`/api/overview` 真实响应字段仍待确认；Windows 五项待定事项仍待实施验收；flock 只在 Linux 模拟环境可用；身份核验删除只约束协作进程；替换前复核与 `os.replace` 之间仍只隔一个系统调用，写后复核能检出但只能报人工恢复。
- 短写检查只约束 `acquire_lock()` 与 `_takeover_lock()` 这两处写点（及 A13 已约束的 `_mutex_acquire()`）；安全清扫只约束 `DiskClaimStore.recover()` 这一入口与 `_cleanup_stale_tmp_files()` 这一方法；真实脚本落地时须以静态检查强制执行这些约定，模拟本身不能保证真实代码不绕开它们。
- 新增注入档 `"write-short"`（`fail_claim_lock_write_mode` / `fail_intent_write_mode`）、拒绝标记 `"tmp-cleanup-skipped-live-lock"` / `"tmp-cleanup-skipped-mutex-busy"` / `"tmp-cleanup-mutex-release-failed"`、测试钩子 `_tmp_sweep_hook` 仅模拟/方案用，真实脚本里不存在同名注入与钩子；真实脚本的拒绝报告形式须另行定。
- 专用 `.tmp` 互斥锁（`claim-tmp.lock`）是模拟内的新增文件：真实脚本落地时须明确该文件的部署位置、权限与崩溃残留处理（沿用 `_mutex_acquire()` 的过期回收机制：持有者已死且超 `MUTEX_STALE_SECONDS` 未变时经身份核验删除重建）；两把锁的释放失败记入同一台账 `mutex_release_failures`，按调用点 context（`claim-approval` / `tmp-cleanup` / `renew` / `takeover` / `intent-cleanup` / `restore-config`）区分。
- `claim_approval()` 释放失败时，`consumed.json` 镜像未更新（`_update_consumed_mirror()` 在 `finally` 之后，异常即跳过）：认领记录文件为准，镜像滞后须由人工恢复时补记；授权判断不读镜像（A5），不影响单次使用语义。
- `_cleanup_stale_tmp_files()` 释放失败时，已删 `.tmp` 不恢复：清扫动作本身已完成，失败标记只说明互斥保护未干净结束；调用方（`recover()`）须凭标记转人工恢复，不得把该次恢复报告为干净成功。
- `recover()` 的 `expired-dead` / `empty-stale` 路径上，清扫在打破之后执行：打破与清扫之间仍隔一次状态重读（清扫内持锁重读），不是凭打破前的旧读数删；但打破本身与清扫不是同一个原子操作，期间新建的锁由重读状态拦截（读到 `live` 即跳过），拦截不到“重读之后、新建锁的认领写一半”的情形——该情形由专用锁关闭：新建锁的 `claim_approval()` 须先取专用锁，与清扫串行。
- 垃圾改名 `.sweep-junk-<pid>-<name>` 仍在 `claims/` 目录内：若清扫进程在改名后、删除前崩溃，会留下一个垃圾文件；下次清扫时它不以 `.tmp` 结尾，不会被再次清理，须由人工恢复或后续清理规则处理（本轮未定，当作已知残留披露）。

## 第九节 未做的事与待 GT 裁定

- 未修项：真实脚本落地、Windows 命名互斥锁验收、现场 ACL 核对、Windows 五项待定事项均不在本轮范围内（B/C/D/E 冻结）；`_mutex_acquire()` 自身的短写检查已是 A13 项，本轮未再动。
- 待 GT 第十三轮裁定：
  1. 专用 `.tmp` 互斥锁（与续租/接管锁分离）是否接受——分离的理由是附带发现一（共用锁堵认领、T112 回归失败），代价是多一个互斥锁文件与一次参数化；
  2. 截断意向按 inode 核对删除（不用指纹）是否接受——指纹对不可解析内容无从核对，inode 核对以 O_EXCL 创建身份为准；
  3. 拒绝标记 `"tmp-cleanup-skipped-live-lock"` / `"tmp-cleanup-skipped-mutex-busy"` / `"tmp-cleanup-mutex-release-failed"` 是否须在动作清单之外另加字面“人工恢复”标记（A13 第三节 3.4 的同类问题：`recover()` 本身不直接打印“人工恢复”字面文本，调用方凭拒绝标记转人工恢复；本轮三处新标记同样只记标记）；
  4. 差距 A 的人工恢复告警映射（A13 有条件接受项）在真实部署时的具体形式，本轮模拟层未展开；
  5. `.sweep-junk-*` 崩溃残留是否须后续清理规则，还是只作人工恢复事项。
- 本轮未改动 A13 固定提交 `48b8ee5a` 的任何内容；A14 固定提交待传 GitHub 后由父代理通知 GT，进入第十三轮独立审查。
