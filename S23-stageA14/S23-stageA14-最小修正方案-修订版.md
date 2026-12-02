# S23 A14 最小修正方案（修订版）

- 针对：GT 第十二轮 A13 独立审查的三项补充（A13 六份交付物全部核实，SHA-256 独立复算 6/6 一致，155/155 模拟结果接受；两项指定 P1 修订通过、T153 修订通过、T154/T155 通过；差距 A 有条件接受；但新增 P1（recover() .tmp 并发安全不通过）与两处短写待修，整体暂缓签署，增加 A14 两项 P1 与一项 P2 补充，不批准 B/C/D/E）。
- 性质：只改模拟代码（`MockScriptRun`）与模拟测试；不改真实项目文件、不启动服务、不连正式数据库、不执行 WAL/备份/恢复。真实脚本的对应修改须另行出方案、另行审批（B 阶段）。
- 原则：最小改动——只修三项问题指出的 .tmp 并发安全与两处短写；T01–T155 全部保留；T102/T113 断言保留；不扩大范围，不重构无关代码。

## 第一节 目标

1. `recover()` 不得在未取得并发安全条件时清理 `.tmp`：live、expired-live、unparseable 锁下一律不碰 `.tmp`；absent 与打破成功后的 expired-dead/empty-stale 才清扫，且清扫须持专用锁、持锁后重读状态。
2. 清扫与认领写 `.tmp` 之间不得有竞争：两者由同一专用 `.tmp` 互斥锁串行化；认领写一半不得被删，清扫进行时认领写不得插队。
3. 静默短写不得宣称成功：`acquire_lock()` 与 `_takeover_lock()` 的 `os.write()` 后立即检查实际写入字节数，短写一律按失败处理（走现有身份核验清理或返回 `False`），不留截断残留、不返回成功。
4. 失败不得被错误标记为成功：释放失败、清扫跳过、短写拒绝须记入动作清单或拒绝消息，原始锁与互斥锁现场保留；原有恢复动作（`"broke-expired-lock"`）不得在未完成的恢复里出现。
5. 检查全部 `recover()` 分支，不能存在绕过安全清扫的删 `.tmp` 路径。
6. 新增测试只针对上述真实问题（T156–T161），不凑数；跨进程测试一律用真实子进程。

## 第二节 P1 修法：recover() .tmp 并发安全

### 2.1 改前（A13 L3172 起，.tmp 清理 L3235–L3242）

```python
elif status == "expired-live":
    actions.append("live-expired-lock-kept")
for name in sorted(os.listdir(self.claims_dir)):
    if name.endswith(".tmp"):
        try:
            os.unlink(os.path.join(self.claims_dir, name))
            actions.append("removed-tmp:%s" % name)
        except OSError:
            actions.append("remove-tmp-failed:%s" % name)
```

`.tmp` 清理循环与 `if/elif` 平级、无条件执行；live/expired-live/absent 三路均未取互斥锁（见调查报告第一节（一））。

### 2.2 改后（A14 L3303 起，recover() 本体；L3387 起，新方法 _cleanup_stale_tmp_files()）

`recover()` 本体不再直接删任何 `.tmp`；删除只在新方法内进行：

```python
# recover()：expired-dead / empty-stale 路径（A13 安全门原样保留）…
elif status == "expired-live":
    actions.append("live-expired-lock-kept")
    actions.append("tmp-cleanup-skipped-live-lock")
    return actions
else:
    if status == "absent":
        actions.extend(self._cleanup_stale_tmp_files())
    else:
        actions.append("tmp-cleanup-skipped-live-lock")
    return actions
actions.extend(self._cleanup_stale_tmp_files())
return actions
```

```python
def _cleanup_stale_tmp_files(self):
    actions = []
    try:
        mutex_token = self._mutex_acquire(
            mutex_path=self.tmp_mutex_path)
    except StageRefused:
        actions.append("tmp-cleanup-skipped-mutex-busy")
        return actions
    try:
        status, _owner = self._lock_status()
        if status in ("live", "expired-live", "unparseable"):
            actions.append("tmp-cleanup-skipped-live-lock")
            return actions
        if self._tmp_sweep_hook is not None:
            self._tmp_sweep_hook()
        for name in sorted(os.listdir(self.claims_dir)):
            if not name.endswith(".tmp"):
                continue
            src = os.path.join(self.claims_dir, name)
            junk = os.path.join(
                self.claims_dir,
                ".sweep-junk-%d-%s" % (os.getpid(), name))
            try:
                os.replace(src, junk)
            except OSError:
                actions.append("remove-tmp-skipped:%s" % name)
                continue
            try:
                os.unlink(junk)
                actions.append("removed-tmp:%s" % name)
            except OSError:
                actions.append("remove-tmp-failed:%s" % name)
        return actions
    finally:
        released = self._mutex_release_checked(
            mutex_token, "tmp-cleanup",
            mutex_path=self.tmp_mutex_path)
        if not released:
            actions.append("tmp-cleanup-mutex-release-failed")
```

- 专用锁：`claim-tmp.lock`（A14 L2236），只串行化认领写 `.tmp` 与清扫；续租/接管/意向清理不碰（首轮模拟证实共用锁会堵认领，T112 回归失败，见调查报告第一节附带发现一）。
- 持锁后立即重读状态：只认 `absent` 与打破成功后的 `expired-dead` / `empty-stale`；其余一律跳过。年龄不作安全条件。
- 逐文件改名到唯一垃圾名再删；改名失败跳过该文件。
- 取锁失败记 `"tmp-cleanup-skipped-mutex-busy"`；释放失败记 `"tmp-cleanup-mutex-release-failed"`（清扫已完成，不撤销）。
- `claim_approval()` 的 `.tmp` 写 + fsync + replace 改走同一专用锁（A14 L3224 起，见 2.3 节）；释放失败按 `replaced` 分两种拒绝（见 2.3 节）。

### 2.3 claim_approval() 串行化（A14 L3224 起）

```python
replaced = False
mutex_token = self._mutex_acquire(
    mutex_path=self.tmp_mutex_path)
try:
    with open(tmp_path, "w", encoding="utf-8") as f:
        f.write(json.dumps(record, sort_keys=True,
                           ensure_ascii=False))
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp_path, target)
    replaced = True
except OSError as exc:
    raise StageRefused("认领记录写入失败：%r（失败即停止）" % (exc,))
finally:
    released = self._mutex_release_checked(
        mutex_token, "claim-approval",
        mutex_path=self.tmp_mutex_path)
    if not released:
        if replaced:
            raise StageRefused(
                "认领记录已落盘但互斥锁释放失败：审批 %s 已认领、"
                "不可撤销，须人工恢复（失败即停止）" % approval_id)
        raise StageRefused(
            "认领记录写入失败且互斥锁释放失败：审批 %s 未认领，"
            "互斥锁现场须人工恢复（失败即停止）" % approval_id)
self._update_consumed_mirror(approval_id)
return record
```

- 互斥锁机制参数化：`_mutex_acquire(timeout=5.0, mutex_path=None)`（A14 L2388）、`_mutex_release_checked(token, context, mutex_path=None)`（A14 L2567）、`_mutex_unlink_if_identity` / `_mutex_release` / `_cleanup_residual_mutex` 同样加参，默认原路径；不传参的调用点行为不变。`fail_mutex_write_mode` 与 `fail_mutex_release_contexts` 注入对两把锁同样生效。
- 释放失败时 `consumed.json` 镜像未更新（在 `finally` 之后）：认领记录文件为准，镜像滞后须人工恢复时补记；授权判断不读镜像（A5）。

### 2.4 全部 recover() 分支排查（无绕过路径）

| 定义 | 位置 | 是否受约束 / 是否绕过 |
|---|---|---|
| `DiskClaimStore.recover()` | A14 L3303 | 受约束；唯一调用 `_cleanup_stale_tmp_files()` 并删除 `claim.lock` 的恢复入口；本体无直接删 `.tmp` 路径 |
| `DiskClaimStore._cleanup_stale_tmp_files()` | A14 L3387 | 唯一删 `claims/*.tmp` 的路径；持专用锁 + 持锁重读状态 + 改名再删 |
| `WatermarkHistory.recover()` | A14 L4095 | 不调用清扫、不碰 `claim.lock`、不碰互斥锁；不是绕过路径 |
| `WatermarkStore.recover_temp()` | A14 L3849 | 只删水位 `.tmp`；不碰 `claim.lock` 与互斥锁、不碰 `claims/`；不是绕过路径 |

## 第三节 P1 修法：acquire_lock() 短写检测

### 3.1 改前（A13 L2630 起，写块 L2630–L2634）

```python
written = os.write(fd, payload)
if self.fail_lock_write_mode == "fsync":
    raise OSError("模拟锁文件 fsync 失败")
os.fsync(fd)
```

全文件 `grep` 证实：A13 没有任何针对认领锁写的 `written == len(payload)` 检查（0 命中；唯一的一处在 `_mutex_acquire()`）。`os.write()` 返回实际写入字节数，不保证等于请求长度；静默短写时函数照常 fsync、关 fd、返回 `True`，锁文件实为截断 JSON（见调查报告第一节（二））。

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
- 短写抛出的 `OSError` 走现有 `except OSError` 分支（A14 L2701 起）：调 `_cleanup_residual_lock(fd, run_id, written)` 身份核验清理；截断内容无法解析时清理返回 `False`，拒绝消息为“认领锁写入失败：…；残留锁身份无法确认，已保留现场，须人工恢复（失败即停止）”；内容完整且归属本进程本次创建时清理返回 `True`，拒绝消息为“已清理”。不重试。
- `_cleanup_residual_lock()` 本身未改（A14 L2713 起，A11 身份核实规则继续适用）。
- `acquire_lock()` docstring 追加 A14 P1 说明（A14 L2629–L2630）。

### 3.3 测试注入

- `DiskClaimStore` 的 `fail_claim_lock_write_mode` 新增一档 `"write-short"`（A14 L2245–L2248）：只写前 10 字节且不抛异常。原有三档（`"write-empty"` / `"write-partial"` / `"fsync"`，走 `fail_lock_write_mode`）行为未变。
- 新增 T158（见第六节）。

## 第四节 P2 修法：_takeover_lock() 意向短写检测

### 4.1 改前（A13 L2855 起，意向写块 L2855–L2857）

```python
os.write(fd, json.dumps(intent, sort_keys=True).encode("utf-8"))
os.fsync(fd)
```

`os.write()` 返回值直接丢弃；短写时意向文件截断，后续仍可能走到二次确认与换锁（见调查报告第一节（三））。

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

- 短写按失败处理：返回 `False`，`acquire_lock()` 重试循环随后继续（3 次均失败后以 `StageRefused("认领锁获取失败：重试后仍被占用")` 拒绝）；不走到二次确认、换锁、写后核对。
- 残留删除用 O_EXCL 创建时的 inode 核对（`fstat(fd)` 与 `os.stat(intent_path)` 比对 inode/dev 一致才 `unlink`），不用指纹核对——截断内容无法解析，指纹无从谈起（首轮模拟证实，见调查报告第一节附带发现二）；原设计的指纹 helper `_cleanup_own_intent()` 已删除。
- `fail_intent_write_mode` 新增一档 `"write-short"`（A14 L2249–L2252）。`_takeover_lock()` docstring 追加 A14 P2 说明。

### 4.3 测试注入

- 新增 T159（见第六节）。

## 第五节 互斥锁机制参数化（为专用锁所做的唯一共用改动）

- 改动：`_mutex_acquire`、`_mutex_release`、`_mutex_unlink_if_identity`、`_cleanup_residual_mutex`、`_mutex_release_checked` 各加 `mutex_path=None` 参数；函数内原 `self.mutex_path` 引用改为局部 `path = mutex_path or self.mutex_path`；不传参即默认原路径。
- 范围：只落在互斥锁机制内部 5 个函数；其余调用点（续租/接管/意向清理/恢复配置、全部旧测试）不传参，行为不变。`difflib` 比对落点：A13 L2296–L2531 → A14 L2336–L2581（含 `__init__` 新增 `tmp_mutex_path` 一行）。
- 拒绝：不用“临时换 `self.mutex_path`”的做法——同一 store 对象被续租线程共享，换属性是线程不安全的。

## 第六节 新增测试 T156–T161

| 测试 | 手法 | 关键断言 |
|---|---|---|
| T156 | 真实子进程持活动锁 + 正在写入的认领 `.tmp`，父进程 `recover()` | 动作清单含 `"tmp-cleanup-skipped-live-lock"`、不含任何 `removed-tmp:*`；`.tmp` 内容逐字节不变、文件仍在 |
| T157 | 同上，expired-live（租约 2 秒、3 秒后写 `.tmp`） | 动作清单含 `"live-expired-lock-kept"` 与 `"tmp-cleanup-skipped-live-lock"`、不含任何 `removed-tmp:*`；`.tmp` 内容逐字节不变、文件仍在 |
| T158 | (a) `"write-short"` 注入；(b) 无注入正常写全对照 | (a) 拒绝消息含“短写”与“人工恢复”，锁文件仍在，残留恰 10 字节且无法解析，无 `True` 返回；(b) 返回 `True`，锁文件内容可解析且 `owner_pid`/`run_id` 与本进程一致，释放后无残留 |
| T159 | expired-dead 锁 + `"write-short"` 注入；无注入对照同一 setup 接管 | (a) `acquire_lock()` 经 3 次重试后仍以 `StageRefused` 拒绝，原始 `claim.lock` 内容逐字节不变、文件仍在，意向文件无残留；(b) 接管成功，锁换成本进程、`fencing` +1（3→4） |
| T160 | absent + 崩溃残留 `.tmp`；`_tmp_sweep_hook` 在清扫删除前放行真实子进程取锁并认领 | 旧残留 `.tmp` 被删（`"removed-tmp:S23-APPROVAL-OLD.tmp"`），新认领 `.tmp` 不被删；认领记录文件完整；认领完成时间晚于 `recover()` 返回时间 |
| T161 | 正常取锁后 `claim_approval()`，`fail_mutex_release_contexts` 含 `"claim-approval"` 注入释放失败 | 认领记录已落盘，`claim_approval()` 以 `StageRefused` 拒绝并报“已落盘”“人工恢复”；专用 `.tmp` 互斥锁文件仍在 |

## 第七节 保留项

- T01–T155 全部保留（339 处 `check()` 调用行逐行未变、顺序未变）；T102/T113 断言未变（本体逐行一致，仅行号后移）；T137 三重回滚边界继续如实披露；Windows 五项待定事项全部保留；Linux flock 不得冒充 Windows 命名互斥锁验收；首次 S23 FAIL 永久保留；A9/A10/A11/A12/A13 原始证据未动。
- 未修项：真实脚本落地、Windows 命名互斥锁验收、现场 ACL 核对均不在本轮范围内（B/C/D/E 冻结）。

## 第八节 证据边界

- 模拟证明的是模拟逻辑，不能升级为真实脚本安全验收；模拟密钥均由固定测试种子派生，不是真实批准密钥；PROTECTED_DIR 与 EXPECTED_DIGEST 仍是待部署确认的参数；`/api/overview` 真实响应字段仍待确认；Windows 五项待定事项仍待实施验收；flock 只在 Linux 模拟环境可用；身份核验删除只约束协作进程；替换前复核与 `os.replace` 之间仍只隔一个系统调用，写后复核能检出但只能报人工恢复。
- 短写检查只约束 `acquire_lock()`、`_takeover_lock()` 与 A13 已约束的 `_mutex_acquire()` 三处写点；安全清扫只约束 `DiskClaimStore.recover()` 这一入口与 `_cleanup_stale_tmp_files()` 这一方法；真实脚本落地时须以静态检查强制执行这些约定，模拟本身不能保证真实代码不绕开它们。
- 新增注入档 `"write-short"`（`fail_claim_lock_write_mode` / `fail_intent_write_mode`）、拒绝标记 `"tmp-cleanup-skipped-live-lock"` / `"tmp-cleanup-skipped-mutex-busy"` / `"tmp-cleanup-mutex-release-failed"`、测试钩子 `_tmp_sweep_hook` 仅模拟/方案用，真实脚本里不存在同名注入与钩子；真实脚本的拒绝报告形式须另行定。
- 专用 `.tmp` 互斥锁（`claim-tmp.lock`）是模拟内的新增文件：真实脚本落地时须明确该文件的部署位置、权限与崩溃残留处理（沿用 `_mutex_acquire()` 的过期回收机制）；两把锁的释放失败记入同一台账 `mutex_release_failures`，按调用点 context 区分。
- `.sweep-junk-*` 崩溃残留（改名后、删除前崩溃）下次清扫不自动清理（不以 `.tmp` 结尾），须人工恢复或后续清理规则处理，本轮未定，当作已知残留披露。
