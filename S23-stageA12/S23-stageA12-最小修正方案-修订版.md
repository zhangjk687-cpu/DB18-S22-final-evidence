# S23 A12 最小修正方案（修订版）

- 针对：GT 第十轮 A11 独立审查的两项 P1 补充（A11 四项补充修复全部通过、146/146 模拟结果接受，GT 独立复算 A11 五份文件 SHA-256 5/5 一致；但整体暂缓签署，GT 决定扩大范围，把同一把互斥锁的创建、使用、释放三个环节一次闭环，不批准 B/C/D/E）。
- 性质：只改模拟代码（`MockScriptRun`）与模拟测试；不改真实项目文件、不启动服务、不连正式数据库、不执行 WAL/备份/恢复。真实脚本的对应修改须另行出方案、另行审批（B 阶段）。
- 原则：最小改动——只修两项 P1 指出的互斥锁创建写入残留与全部释放点检查；T01–T146 全部保留；T102/T113 断言保留；不扩大范围，不重构无关代码。

## 第一节 目标

1. 互斥锁创建写入不留隐患：`_mutex_acquire()` 写/fsync 失败时，只允许身份核实后清理本进程本次创建的残留互斥锁；无法确认身份时保留现场并报告人工恢复；绝不误删他人锁；不重试。
2. 互斥锁释放结果处处有检查：建立统一释放结果处理机制，四个生产调用点（`_restore_config`、`_cleanup_stale_intent`、`_takeover_lock`、`renew_lease`）全部走统一机制，不再留遗漏的释放位置、不留两套规则。
3. 释放失败不得报告正常成功：续租/接管原操作已完成时，保留实际操作结果，同时报告互斥保护未正常释放；原始异常不被掩盖；释放失败明确人工恢复条件。
4. 续租线程的释放失败有明确报告路径：经 `LeaseRenewer.error` / `stop_renewal()` 让主流程感知，不得只记一个局部标志就完事。
5. 新增测试只针对上述真实问题（T147–T153），不凑数。

## 第二节 P1-1 修法：`_mutex_acquire()` 残留互斥锁清理

### 2.1 改前（A11 L2304 起，写/fsync L2348–2353）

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

`os.open(O_CREAT | O_EXCL)` 成功后，`os.write()` 或 `os.fsync()` 可能抛 `OSError`；旧代码只有 `finally` 关 fd，没有 `except`，失败会留下空互斥锁文件或部分写入的互斥锁文件（已核实，见调查报告第一节（一））。下一次 `_mutex_acquire()` 读到该残留：解析失败即置 `stale=False, dead=False`，自旋至超时拒绝——即一次写失败可能把互斥锁置于持续不可用状态，阻断续租、接管和配置恢复。本处正是 A11 报告第一节（五）的附带发现，本轮正式修。

### 2.2 改后（A12 L2323–2402，写块 L2368–2402）

- 写/fsync 包进 `try/except OSError`：失败时调新增 `_cleanup_residual_mutex(fd, token, written)`（A12 L2422–2469），按清理结果分别拒绝：
  - 已清理：`StageRefused("互斥锁写入失败：…；本进程创建的残留互斥锁已清理（失败即停止）")`；
  - 未清理：`StageRefused("互斥锁写入失败：…；残留互斥锁身份无法确认，已保留现场，须人工恢复（失败即停止）")`。
- 不重试：写失败立即拒绝，不进 `_mutex_acquire` 的自旋等待循环（自旋只针对“互斥锁已被他人持有”的 `FileExistsError` 路径）。
- `_mutex_acquire()` docstring 追加 A12 P1-1 说明（A12 L2335–2336）。

### 2.3 `_cleanup_residual_mutex()` 的身份核实规则

复用 A11 `_cleanup_residual_lock()` 的设计思路，但按互斥锁文件内容结构重写核对逻辑。只允许同时满足两项时删除：

1. **路径仍指向我们刚创建的同一个文件**：`os.fstat(fd)` 与 `os.stat(mutex_path)` 的 `(st_ino, st_dev)` 一致。创建后若有人换掉该路径（unlink 后重建），inode 已变，一律不动。
2. **内容身份可确认是本进程本次创建**：内容为空且 `written == 0`（创建后从未写入，文件即我们创建的空文件），或内容可解析且 `owner_pid == 本进程`、`nonce == 本次创建的 token`（内容已写全，仅 fsync 失败）。

互斥锁文件内容结构是 `{owner_pid, nonce, at}`，没有 claim.lock 的 `run_id/fencing` 字段，核对逻辑须按互斥锁身份重写，不得生搬 claim.lock 的字段——本轮核对用 `owner_pid + nonce`（`at` 不参与核对：`at` 是创建时刻墙钟，不是身份；核对 `nonce` 已足以区分本次创建）。

任一不满足即保留现场、返回 `False`（调用方报告人工恢复）。部分写入的截断内容无法解析、身份无法确认，一律保留。删除本身是普通 `os.unlink`（创建后、清理前若路径已被他人换掉，第 1 项已挡住）。

### 2.4 测试注入与钩子

- `DiskClaimStore` 新增 `fail_mutex_write_mode = None`（A12 L2214）：`"write-empty"`（写之前即失败，未写入任何字节）、`"write-partial"`（只写前 10 字节即失败，残留截断内容）、`"fsync"`（内容已写全，fsync 失败）。
- `DiskClaimStore` 新增 `_mutex_cleanup_hook = None`（A12 L2215）：在身份核对前调用，供 T150 模拟另一进程在失败与清理之间替换残留互斥锁（钩子在清理核对与删除之间精确制造替换，不靠随机竞争）。
- 新增 T147–T150（见第五节）。

## 第三节 P1-2 修法：统一互斥锁释放结果处理

### 3.1 改前（A11 三处，均未检查返回值）

```python
# _cleanup_stale_intent()，A11 L2616–2621：
try:
    self._cleanup_stale_intent_locked()
finally:
    self._mutex_release(token)          # 返回值丢弃；函数返回 None

# _takeover_lock()，A11 L2705：
finally:
    self._mutex_release(mutex_token)    # 返回值丢弃；函数已 return True

# renew_lease()，A11 L2837–2839：
            return fencing
        finally:
            self._mutex_release(mutex_token)  # 返回值丢弃；已返回正常 fencing
```

`_mutex_release()` 返回布尔值（`False` 表示身份不符或删除失败，见 A11 L2357 起），但三处都没有检查返回值。释放失败时：意向清理无任何结果可供调用方读取；接管已报告成功而共享互斥锁仍遗留；续租已返回正常 fencing 而互斥锁实际未释放（已核实，见调查报告第一节（二））。`_restore_config()` 是唯一已修的调用点（A11 P1-2），其余三处是同类遗漏。

### 3.2 改后：统一机制 `_mutex_release_checked(token, context)`（A12 L2477–2496）

```python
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

- **统一封装，不留两套规则：** 所有生产调用点只走本函数，不得直接调 `_mutex_release()` 后丢弃返回值（模拟内已 grep 全文件核对：生产调用点恰 4 处，无第五处；直接调 `_mutex_release()` 的生产代码只剩本函数内部一处）。
- **统一台账：** 释放失败记入 `mutex_release_failures`（`[{context, at}]`，按调用点 context 记，A12 L2221；记账入口 `_note_mutex_release_failure()`，A12 L2471–2475），供调用方与审计读取。
- **本函数本身不抛错、不删锁、不重试：** 释放失败的处置（拒绝/转人工恢复）由各调用方按自身语义决定，不得掩盖调用方原始异常。
- **`_mutex_release()` 本身不变：** 身份核验删除路径（flock 内重读核对 nonce/pid/at）原样保留；统一机制只解决“返回值无人检查”，不改释放本身的语义。

### 3.3 各调用点的处置（按自身语义）

| 调用点 | A12 改动 | 释放失败时的处置 |
|---|---|---|
| `_restore_config()` | finally 改走统一机制（L1274，context `"restore-config"`）；注入分支同样记入台账（L1268）；开头复位标志旁追加 A12 注释（L1227–1228） | 行为与 A11 一致：False 即记 `config_mutex_release_failed`；写操作本身已成功时以 `StageRefused` 拒绝、转人工恢复；写操作本身已失败时释放失败只记标志供审计，主异常仍为写失败 |
| `renew_lease()` | 函数体重构为结果捕获式（L2928–3011）：`fencing_result` / `renew_exc` 两个局部变量；finally 走统一机制（L2998，context `"renew"`）；标志 `renew_mutex_release_failed`（L2930 复位、L2999 置值）；docstring 追加 A12 说明 | 原始续租异常优先穿出（释放失败只记台账，不掩盖）；续租成功但释放失败时，以 `StageRefused("续租成功但互斥锁释放失败：续租数据已写入（fencing=…），互斥保护未正常释放，须人工恢复")` 拒绝，消息写明 fencing；**不得返回 fencing 报告续租正常成功**；`renew_count` 不计（`LeaseRenewer` 只在成功返回后才 +1） |
| `_takeover_lock()` | 开头复位标志（L2767）；finally 走统一机制（L2852，context `"takeover"`），失败置 `takeover_mutex_release_failed` | 本函数返回值仍只表达接管本身的结果（True/False 不变）；释放失败由标志与台账表达，**接管成功与释放失败分开表达** |
| `acquire_lock()`（接管调用方） | 接管后核对标志（L2545–2559） | 释放失败即以 `StageRefused("接管互斥锁释放失败：接管成功/失败，但互斥保护未正常释放，须人工恢复")` 拒绝，不得返回 True 报告正常成功；消息中的“接管成功/失败”按 `_takeover_lock()` 的实际返回值填写 |
| `_cleanup_stale_intent()` | 返回 `{"acquired": bool, "mutex_release_failed": bool}`（L2743–2762）；finally 走统一机制（L2759，context `"intent-cleanup"`）；标志 `last_intent_cleanup_release_failed` | 释放失败记入台账与标志，调用方 `recover()` 把 `"intent-cleanup-mutex-release-failed"` 记入动作清单（L3146–3151）；恢复本身的结果保留（`broke-expired-lock` 不受影响） |
| 续租线程 | `LeaseRenewer.run()` 未改（已有机制） | `renew_lease()` 抛出的 `StageRefused` 由线程记入 `error` 并停表；主流程经 `stop_renewal()` 返回的 `(alive, error)` 感知。释放失败不得只记一个局部标志就完事——T151(b) 覆盖该路径 |

### 3.4 测试注入

- `DiskClaimStore` 新增 `fail_mutex_release_contexts = set()`（A12 L2230）：集合内的调用点 context 在 `_mutex_release_checked()` 内模拟释放失败（不实际调 `_mutex_release`，互斥锁文件仍在，与真实释放失败一致）。context 取值：`renew` / `takeover` / `intent-cleanup` / `restore-config`。
- `_restore_config()` 的既有注入 `fail_restore_mutex_release` 保留（T145 用）；A12 起注入分支同样记入统一台账（L1268），台账口径一致。
- 新增 T151–T153（见第五节）。

## 第四节 逐项代码改动清单（A11 → A12）

| # | 位置 | 改动 | 依据 |
|---|---|---|---|
| 1 | 文件头 docstring（A11 L4–49 → A12 L4–38） | 标题、修订依据改为 GT 第十轮；修订点改为相对 A11 的 2 项 P1 补充（P1-1 互斥锁自身写入失败、P1-2 全部释放点检查）；其余保留项改为 T01–T146 | GT 第十轮 |
| 2 | `DiskClaimStore.__init__`（A11 L2205–2211 → A12 L2210–2230） | 新增 `fail_mutex_write_mode`、`_mutex_cleanup_hook`、`mutex_release_failures`、`renew_mutex_release_failed`、`takeover_mutex_release_failed`、`last_intent_cleanup_release_failed`、`fail_mutex_release_contexts` | P1-1 / P1-2 |
| 3 | `_restore_config` finally（A11 L1269–1287 → A12 L1266–1290） | 释放改走 `_mutex_release_checked(…, "restore-config")`；注入分支同样记入统一台账；其余行为不变（标志、拒绝、主异常优先） | P1-2（纳入统一机制） |
| 4 | `_mutex_acquire` 写/fsync（A11 L2348–2353 → A12 L2368–2402） | 包进 `try/except OSError`；注入分三档；失败调残留互斥锁清理，按结果分别拒绝；不重试；docstring 追加 A12 说明 | P1-1 |
| 5 | 新增 `_cleanup_residual_mutex()`（A12 L2422–2469） | inode/dev 一致 + 内容身份（空且未写入、或可解析且 `owner_pid`/nonce 为本进程本次创建）才删；否则保留现场；钩子 `_mutex_cleanup_hook` 在身份核对前调用 | P1-1 |
| 6 | 新增 `_note_mutex_release_failure()` 与 `_mutex_release_checked()`（A12 L2471–2496） | 统一释放结果处理：失败按 context 记入统一台账；本函数不抛错、不删锁、不重试 | P1-2 |
| 7 | `acquire_lock` 接管后核对（A11 L2426 → A12 L2545–2559） | `_takeover_lock()` 返回值存入 `took_over`；`takeover_mutex_release_failed` 为真即拒绝并报人工恢复，接管成功/失败与释放失败分开表达 | P1-2 |
| 8 | `_cleanup_stale_intent` 返回结果字典（A11 L2611–2622 → A12 L2743–2762） | 返回 `{"acquired", "mutex_release_failed"}`；finally 走统一机制；标志 `last_intent_cleanup_release_failed` | P1-2 |
| 9 | `_takeover_lock` finally（A11 L2705 → A12 L2852） | 释放改走统一机制（context `"takeover"`）；开头复位 `takeover_mutex_release_failed`（L2767）；返回值仍只表达接管本身 | P1-2 |
| 10 | `renew_lease` 重构为结果捕获式（A11 L2780–2897 → A12 L2928–3011） | `fencing_result` / `renew_exc` 捕获；finally 走统一机制（context `"renew"`）；原始异常优先；续租成功但释放失败时拒绝并写明 fencing；docstring 追加 A12 说明 | P1-2 |
| 11 | `recover()`（A11 L2974 → A12 L3146–3151） | `_cleanup_stale_intent()` 返回值存入 `cleanup_result`；释放失败记入动作清单 `"intent-cleanup-mutex-release-failed"`；docstring 追加说明 | P1-2 |
| 12 | 新增测试 T147–T153（A12 L8274–8539） | 见第五节 | P1-1 / P1-2 |
| 13 | `main()`（A11 L8318 起 → A12 L8760 起） | 输出头标题改为 A12；范围声明 146/146 改为 153/153，并加两项补充内容 | 与模拟一致 |

## 第五节 新增测试（T147–T153）

- **T147（P1-1）：** `store.fail_mutex_write_mode = "write-empty"`，`_mutex_acquire()` 写前即失败。断言：拒绝消息含“已清理”；互斥锁文件不存在。
- **T148（P1-1）：** `store.fail_mutex_write_mode = "write-partial"`，只写前 10 字节即失败。断言：拒绝消息含“人工恢复”；互斥锁文件仍在；残留内容实测无法解析（`json.loads` 抛错），身份确实无法确认。
- **T149（P1-1）：** `store.fail_mutex_write_mode = "fsync"`，内容已写全、fsync 失败。断言：拒绝消息含“已清理”；互斥锁文件不存在。
- **T150（P1-1）：** `store.fail_mutex_write_mode = "write-empty"` + `_mutex_cleanup_hook`：钩子在清理核对前 unlink 并重建他人互斥锁（`owner_pid` 999999 / nonce `OTHER-NONCE`），inode 已变。断言：拒绝消息含“人工恢复”；互斥锁文件仍在；内容仍是他人锁（`owner_pid` 999999、`nonce` `OTHER-NONCE`），未被删除。钩子精确制造替换，不靠随机竞争。
- **T151（P1-2）：** `store.fail_mutex_release_contexts = {"renew"}`。(a) 直接调 `renew_lease()`：断言拒绝消息含“续租成功但互斥锁释放失败”“人工恢复”与 `"fencing=1"`；锁文件含 `renew_nonce`（续租数据确实已写入）；互斥锁文件仍在；`renew_mutex_release_failed` 为真；台账 `== ["renew"]`。(b) `LeaseRenewer` 线程路径（interval 0.05 秒，`join(timeout=10)`）：断言线程已退出、`stop_renewal()` 返回的 error 为 `StageRefused` 且含“互斥锁释放失败”；`renew_count == 0`；互斥锁文件仍在；台账 `== ["renew"]`。
- **T152（P1-2）：** `store.fail_mutex_release_contexts = {"takeover"}`；对 expired-dead 锁（持有者 pid 999999、租约过期、fencing 3）调 `acquire_lock()`。断言：拒绝消息含“接管互斥锁释放失败”“接管成功”与“人工恢复”；锁已是本运行（`run_id` 一致、fencing 3→4，接管本身成功的结果保留）；互斥锁文件仍在；`takeover_mutex_release_failed` 为真；台账 `== ["takeover"]`。
- **T153（P1-2）：** `store.fail_mutex_release_contexts = {"intent-cleanup"}`。(a) 直接调 `_cleanup_stale_intent()`：断言返回值恰为 `{"acquired": True, "mutex_release_failed": True}`；`last_intent_cleanup_release_failed` 为真；互斥锁文件仍在；台账 `== ["intent-cleanup"]`。(b) 对 expired-dead 锁调 `recover()`：断言动作清单同时含 `"intent-cleanup-mutex-release-failed"` 与 `"broke-expired-lock"`（释放失败已报告、恢复本身的结果保留）。

## 第六节 保留项与不改动项

- T01–T146 全部保留；T102/T113 断言保留（GT 第八轮已正式裁定接受，第九轮、第十轮再次确认保留）；T137 三重回滚边界继续如实披露；Windows 五项待定事项全部保留。
- 不改动：信任根验证、D 标记验证、E 审批验证、认领原子写、水位历史链、续租/接管互斥协议本身、`_mutex_release()` 本身、`_mutex_unlink_if_identity()` 本身、`LeaseRenewer.run()` 的错误记录与停表机制、日志脱敏、首次 S23 FAIL 记录、A9/A10/A11 原始证据。
- `acquire_lock()` 的 3 次重试循环仍只针对“锁被占用”的 `FileExistsError` 路径（见第二节 2.2），写失败与接管释放失败均立即拒绝，不是遗漏。
- `_cleanup_stale_intent()` 的互斥锁获取失败（`StageRefused`）仍返回 `{"acquired": False, "mutex_release_failed": False}`——清理未执行，不报告释放失败；不是把获取失败与释放失败混为一谈。

## 第七节 验收标准（模拟层面）

- 模拟跑两遍：153/153 通过、退出码 0；两跑除时间行与非确定性标识（时间戳、进程号、`renew_nonce`、竞争胜者身份、T89 拒绝理由）外逐行一致。
- 假 token 0 命中；T13（输出全文不含凭据原文与测试私钥）通过。
- difflib 比对：T01–T146 的 `check()` 调用行逐行未变（T13 在 `main()` 里核对输出）；改动只落在第四节清单区域与新增测试；新增 19 处 `check()` 调用行（T147–T153）。
- grep 核对：生产代码中直接调 `_mutex_release()` 的只剩 `_mutex_release_checked()` 内部一处；生产调用点恰 4 处（`_restore_config` / `_cleanup_stale_intent` / `_takeover_lock` / `renew_lease`），无第五处。
- A11 六份原始证据 SHA 复算未变；A10/A9 六份原始证据 SHA 复算未变。

## 第八节 证据边界

- 模拟证明的是模拟逻辑，不能升级为真实脚本安全验收通过；153/153 不能升级为真实脚本安全验收通过。
- 模拟密钥均由固定测试种子派生，不是真实批准密钥。
- PROTECTED_DIR 与 EXPECTED_DIGEST 仍是待部署确认的参数。
- `/api/overview` 真实响应字段仍待确认（D 阶段实测时以真实字段核对）。
- Windows 五项待定事项仍待实施验收（命名互斥锁真实验收、164 对象 ACL/Owner 现场核对、Event Log 来源注册、服务账户交互式创建、`.bak` 回滚边界锚点 ACL 现场核实）。
- flock 只在 Linux 模拟环境可用；身份核验删除只约束协作进程。
- 统一机制只约束“生产调用点走 `_mutex_release_checked`”这一约定；真实脚本落地时须以静态检查强制执行该约定，模拟本身不能保证真实代码不绕开它。
- 替换前复核与 `os.replace` 之间仍只隔一个系统调用，写后复核能检出但只能报人工恢复（A10 已披露，本轮不变）。

## 第九节 残余风险（须 GT 第十一轮裁定）

1. 残留互斥锁清理的“内容为空且 written==0 即删”一条，依赖的是 inode 一致（文件对象即我们创建的那个）+ 从未写入；若非协作进程在该窗口内就地改写内容且恰好仍为空（无实际内容可写），清理仍会删——该情形无可观测的身份信息可核对，已按“inode 一致 + 空内容”处理；目录 ACL 是最终防护，须 C 阶段现场核实（与 A11 第十一节第 1 项同类，互斥锁版）。
2. 互斥锁获取超时取 5.0 秒（与 `_mutex_acquire` 默认一致）；T144 竞争方超时取 0.5 秒；T151(b) 续租线程 interval 取 0.05 秒。超时取值本身未在真实负载下验证。
3. `_mutex_release_checked()` 的注入只覆盖 context 集合内的调用点；注入模拟的是“释放返回 False”这一观测，与真实释放失败的观测一致，但注入本身不验证 `_mutex_release()` 内部的身份核验删除逻辑（该逻辑由 T129–T135 等旧测试覆盖）。
4. 接管成功但释放失败时，认领锁已归本运行、互斥锁文件遗留，人工恢复须先确认互斥锁文件状态再清锁——恢复顺序（先清互斥锁还是先清认领锁）由 B 阶段方案定，本轮模拟只保证“拒绝并报人工恢复、现场保留”。
5. T89 失败方的拒绝理由是非确定性的（两跑理由不同，见调查报告第五节）：两条合法拒绝路径由竞争时序决定，不变量“恰 1 执行、1 拒绝”两遍均成立；不是回归，但 GT 可裁定是否须把 T89 的断言收紧为只断言不变量（现已是）。
6. 统一机制依赖“所有生产调用点只走 `_mutex_release_checked`”这一约定；真实脚本落地时须静态检查 enforcement（grep 全文件），模拟内已全量核对（生产调用点恰 4 处）。
