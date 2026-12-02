# S23 A11 最小修正方案（修订版）

- 针对：GT 第九轮 A10 独立审查的四项 P1 补充（A10 核心 P0 修复通过核心审查、整体暂缓签署，不批准 B/C/D/E）。
- 性质：只改模拟代码（`MockScriptRun`）与模拟测试；不改真实项目文件、不启动服务、不连正式数据库、不执行 WAL/备份/恢复。真实脚本的对应修改须另行出方案、另行审批（B 阶段）。
- 原则：最小改动——只修四项 P1 指出的异常覆盖、释放检查、测试范围与资源获取边界；T01–T142 全部保留；T102/T113 断言保留；不扩大范围，不重构无关代码。

## 第一节 目标

1. 初始化失败的异常覆盖完整：取得锁后读 fencing / 启动续租任一步抛普通异常，都进 S1 受限收尾、保留原始异常，不再只捕 `StageRefused`。
2. 互斥锁释放结果有检查：`_restore_config()` 的 finally 检查 `_mutex_release()` 返回值，释放失败即记录、拒绝、转人工恢复，不得报告正常收尾成功。
3. 配置恢复临界区的竞争证据来自真实独立子进程，不再只用同一进程内的协作调用。
4. 锁文件创建失败不留隐患：`acquire_lock()` 写/fsync 失败时，只允许身份核实后清理本进程创建的残留锁；无法确认身份时保留现场并报告人工恢复；绝不误删他人锁。
5. 新增测试只针对上述真实问题（T143–T146），不凑数。

## 第二节 P1-1 修法：初始化异常覆盖所有普通 Exception

### 2.1 改前（A10）

- `run_stage_e()` 初始化段（A10 L1603–1610）：第二个 try/except 只捕 `except StageRefused as exc:`。
- `DiskClaimStore.start_renewal()`（A10 L2713–2723）：`renewer = LeaseRenewer(...)` 后直接 `renewer.start()`，无 try；`Thread.start()` 还可能抛 `RuntimeError`（如无法创建新线程），不一定是 `StageRefused`。
- 后果（已核实，见调查报告第一节（一））：锁已取得、状态已是 `"acquired"`，续租初始化失败时 S1 受限收尾不会执行，finally 仍会尝试释放锁，状态记录不能准确反映初始化失败。

### 2.2 改后（A11 L1651–1663）

- 初始化段的第二个 except 改为 `except Exception as exc:`（`# noqa: BLE001`）。`BaseException`（`KeyboardInterrupt` / `SystemExit`）不捕获、不改写。
- 其余处理不变：记 `teardown_state="acquired-init-failed"`，先写 `_teardown_run_id/_teardown_fencing`，调 `_safe_teardown(allow_config_restore=False)` 受限收尾，再 `raise` 原异常（类型与消息均不变）。
- 影响面：仅初始化失败路径。执行阶段的 try/except（`StageRefused` 与普通异常分捕）不变；S0 取锁段仍只捕 `StageRefused`——`acquire_lock()` 所有失败路径均已转为 `StageRefused`（含本次新增的写/fsync 失败，见第五节），不需扩大。
- `run_stage_e()` docstring 追加 A11 P1-1 说明（A11 L1595 起）。

### 2.3 测试注入

- `DiskClaimStore` 新增 `fail_start_renewal_runtime = False`（A11 L2205）：为真时 `start_renewal()` 在构造 `LeaseRenewer` 后、调 `start()` 前抛 `RuntimeError("模拟续租线程启动失败：can't start new thread")`，线程未启动，与真实启动失败的观测一致（A11 L2850）。
- 新增 T143（见第七节）。

## 第三节 P1-2 修法：检查 `_mutex_release()` 返回值

### 3.1 改前（A10 L1249–1251）

```python
finally:
    if mutex_token is not None:
        self.claim_store._mutex_release(mutex_token)
```

`_mutex_release()` 返回布尔值（`False` 表示身份不符或删除失败，见 A10 L2300 起），但这里没有检查返回值。释放失败时 `config_restored` 已为真，`_safe_teardown()` 会把“恢复配置”记入 `teardown_log`，运行仍可能报告成功；互斥保护的完整释放状态没有被确认。

### 3.2 改后（A11 L1269–1287）

```python
finally:
    if mutex_token is not None:
        if self.fail_restore_mutex_release:
            released = False          # 仅测试注入，见 3.3
        else:
            released = self.claim_store._mutex_release(mutex_token)
        if not released:
            self.config_mutex_release_failed = True
if self.config_mutex_release_failed:
    raise StageRefused("恢复配置互斥锁释放失败：互斥保护未干净结束，"
                       "须人工恢复（失败即停止）")
```

- 释放失败的判定与上报：`config_mutex_release_failed`（`__init__` 新增，A11 L1135）为真即拒绝；`_safe_teardown()` 的通用 `except Exception` 分支把它记入 `teardown_errors`（`"恢复配置失败：…"`），`run_stage_e()` 据此以 `StageRefused("E 安全收尾失败：…须人工恢复")` 拒绝，即使 E 五步已成功。**不得报告正常收尾成功。**
- 人工恢复要求：释放失败意味着互斥锁文件仍在、互斥保护未干净结束，调用方不得继续用该互斥锁做新的临界区操作，须人工确认互斥锁文件状态后再恢复（真实脚本的对应处置由 B 阶段方案定）。
- 写操作本身已失败时：写中途抛错的异常已穿出，`if` 行走不到，主异常仍为写失败；释放失败只记 `config_mutex_release_failed` 标志供审计，运行结果同样为拒绝（不掩盖主异常、不重复上报）。
- `_restore_config()` 开头复位标志（A11 L1226），单次调用独立断言。
- 影响面：仅 `_restore_config()` 的 finally。`_mutex_release()` 本身不变；`renew_lease()` / `_takeover_lock()` 内的释放调用不在本次改动范围（见第十一节第 4 项）。

### 3.3 测试注入

- `MockScriptRun` 新增 `fail_restore_mutex_release = False`（A11 L1136）：为真时模拟释放失败——不实际调 `_mutex_release`，互斥锁文件仍在，与真实释放失败一致。
- 新增 T145（见第七节）。

## 第四节 P1-3 修法：T144 真实独立子进程竞争

### 4.1 改前（A10 T142，L7711–7753）

- 竞争方是同一进程内的钩子 `hook142`：在 `_restore_config_after_check_hook` 里直接调 `store142._mutex_acquire(timeout=0.5)`。它能证明第二次获取无法进入当前互斥区，但不能单独作为跨进程临界区验收证据（已核实，见调查报告第一节（三））。

### 4.2 改后（A11 T144，L7929–7980）

- 新增模块级工作函数 `_a11_mutex_contender_worker(store_dir, go_event, queue)`（A11 L8298–8316）：真实独立子进程（`multiprocessing`，fork），等父进程信号后在父进程持有互斥锁的临界区内尝试 `_mutex_acquire(timeout=0.5)`，必须超时拒绝；结果经 `Queue` 回报父进程。`go_event` 15 秒未到即报 `("no-go", ...)` 返回，不留僵尸进程。
- 父进程钩子确定性同步：`hook144` 置 `go144` 事件后阻塞等子进程的队列回执（10 秒超时即记 `("timeout", None)`），子进程完成一次获取尝试后父进程才继续写临时文件；不用 sleep/随机竞争。子进程用 `_a9_join(worker144, timeout=10)` 等待退出，超时即 terminate 兜底。
- T142 本体保留（同一进程协作竞争仍是有效证据，与 T144 互补，不互相替代）。

## 第五节 资源获取边界修法：`acquire_lock()` 残留锁清理

### 5.1 改前（A10 L2383–2393）

```python
try:
    now = datetime.now(CST)
    owner = {...}
    os.write(fd, json.dumps(owner, sort_keys=True).encode("utf-8"))
    os.fsync(fd)
finally:
    os.close(fd)
return True
```

`os.open(O_CREAT | O_EXCL)` 成功后，`os.write()` 或 `os.fsync()` 可能抛 `OSError`；旧代码只有 `finally` 关 fd，没有 `except`，失败会留下空锁文件或部分写入的锁文件（已核实，见调查报告第一节（四））。下一次 `acquire_lock()` 读到该残留：空文件在宽限期内判 `"live"`（创建中）、过期后判 `"empty-stale"` 可接管；部分写入内容无法解析，判 `"unparseable"`、须人工恢复——即一次写失败可能把后续认领也堵住。

### 5.2 改后（A11 L2440–2477）

- 写/fsync 包进 `try/except OSError`：失败时调新增 `_cleanup_residual_lock(fd, run_id, written)`（A11 L2479–2523），按清理结果分别拒绝：
  - 已清理：`StageRefused("认领锁写入失败：…；本进程创建的残留锁已清理（失败即停止）")`；
  - 未清理：`StageRefused("认领锁写入失败：…；残留锁身份无法确认，已保留现场，须人工恢复（失败即停止）")`。
- 不重试：写失败立即拒绝，不进 3 次重试循环（重试只针对“锁被占用”的 `FileExistsError` 路径）。

### 5.3 `_cleanup_residual_lock()` 的身份核实规则

只允许同时满足两项时删除：

1. **路径仍指向我们刚创建的同一个文件**：`os.fstat(fd)` 与 `os.stat(lock_path)` 的 `(st_ino, st_dev)` 一致。创建后若有人换掉该路径（unlink 后重建），inode 已变，一律不动。
2. **内容身份可确认是本进程本次运行**：内容为空且 `written == 0`（创建后从未写入，文件即我们创建的空文件），或内容可解析且 `owner_pid == 本进程`、`run_id == 本次运行`（内容已写全，仅 fsync 失败）。

任一不满足即保留现场、返回 `False`（调用方报告人工恢复）。部分写入的截断内容无法解析、身份无法确认，一律保留。删除本身是普通 `os.unlink`（创建后、清理前若路径已被他人换掉，第 1 项已挡住）。

### 5.4 测试注入与钩子

- `DiskClaimStore` 新增 `fail_lock_write_mode = None`（A11 L2210）：`"write-empty"`（写之前即失败，未写入任何字节）、`"write-partial"`（只写前 10 字节即失败，残留截断内容）、`"fsync"`（内容已写全，fsync 失败）。
- `DiskClaimStore` 新增 `_acquire_residual_hook = None`（A11 L2211）：在身份核对前调用，供 T146(d) 模拟另一进程在失败与清理之间替换残留锁。
- 新增 T146（见第七节）。

## 第六节 逐项代码改动清单（A10 → A11）

| # | 位置 | 改动 | 依据 |
|---|---|---|---|
| 1 | 文件头 docstring（A11 L4–44） | 标题、运行命令、修订依据改为 GT 第九轮；修订点改为相对 A10 的 4 项 P1 补充 | GT 第九轮 |
| 2 | `__init__`（A11 L1130–1136） | 新增 `config_mutex_release_failed = False`、`fail_restore_mutex_release = False` | P1-2 |
| 3 | `_restore_config` 开头（A11 L1226） | 每次调用前复位 `config_mutex_release_failed` | P1-2 单次断言 |
| 4 | `_restore_config` finally（A11 L1269–1287） | 检查 `_mutex_release()` 返回值；False 即记标志，写成功后以 `StageRefused` 拒绝、转人工恢复 | P1-2 |
| 5 | `run_stage_e` docstring（A11 L1595 起） | 追加 A11 P1-1 / P1-2 说明 | 文档一致性 |
| 6 | `run_stage_e` 初始化段（A11 L1651–1663） | S1 except 由 `StageRefused` 扩大为 `Exception`；`BaseException` 不捕；原异常保留并穿出 | P1-1 |
| 7 | `DiskClaimStore.__init__`（A11 L2205–2211） | 新增 `fail_start_renewal_runtime`、`fail_lock_write_mode`、`_acquire_residual_hook` | P1-1 / 资源获取边界 |
| 8 | `acquire_lock` 写/fsync（A11 L2440–2477） | 包进 `try/except OSError`；失败调残留清理，按结果分别拒绝；不重试 | 资源获取边界 |
| 9 | 新增 `_cleanup_residual_lock()`（A11 L2479–2523） | inode 一致 + 内容身份确认才删；否则保留现场 | 资源获取边界 |
| 10 | `start_renewal`（A11 L2850） | `fail_start_renewal_runtime` 为真时抛 `RuntimeError`（线程未启动） | P1-1 测试注入 |
| 11 | 新增测试 T143–T146（A11 L7885–8097）与 `_a11_mutex_contender_worker`（A11 L8298–8316） | 见第七节 | P1-1 / P1-2 / P1-3 / 资源获取边界 |
| 12 | `main()`（A11 L8318 起） | 输出头标题改为 A11；范围声明 142/142 改为 146/146，并加四项补充内容 | 与模拟一致 |

## 第七节 新增测试（T143–T146）

- **T143（P1-1）：** `store.fail_start_renewal_runtime = True`，`start_renewal()` 抛 `RuntimeError`。断言：异常类型与消息原样保留（`"can't start new thread"`）；状态 `acquired-init-failed`；写操作 0 次、skipped 为真；teardown_log `["停实例", "正式库对账"]`；锁已释放。另设分支：若捕获到的不是 `RuntimeError`，记“原始异常被改写”失败。
- **T144（P1-3）：** 真实独立子进程竞争方（`_a11_mutex_contender_worker`，fork）；父进程钩子阻塞等子进程完成一次获取尝试。断言：子进程回执为 `("refused", …)`；父进程写操作正常完成 1 次、配置为 ORIGINAL、结果 `"e-executed"`、锁已释放。
- **T145（P1-2）：** `run.fail_restore_mutex_release = True`，`_mutex_release()` 模拟返回 False。断言：拒绝消息含“互斥锁释放失败”与“人工恢复”；`config_mutex_release_failed` 为真；写操作本身已完成 1 次、配置为 ORIGINAL（写成功、仅释放失败）；互斥锁文件仍在；认领锁已释放。
- **T146（资源获取边界）：** 四子情形：(a) `write-empty`——空残留已清理、锁文件不存在、消息含“已清理”；(b) `write-partial`——截断内容无法解析、残留保留、锁文件仍在、消息含“人工恢复”；(c) `fsync`——内容完整且归属本进程、已清理、锁文件不存在、消息含“已清理”；(d) 清理前钩子 unlink 并重建他人锁（`owner_pid` 999999 / `S23-RUN-OTHER` / fencing 999）——inode 已变，不删、他人锁完好、消息含“人工恢复”。

## 第八节 保留项与不改动项

- T01–T142 全部保留；T102/T113 新断言保留（GT 第八轮已正式裁定接受、第九轮再次确认保留）；T137 三重回滚边界继续如实披露；Windows 五项待定事项全部保留。
- 不改动：信任根验证、D 标记验证、E 审批验证、认领原子写、水位历史链、续租/接管互斥协议本身、`_mutex_release()` 本身、`_mutex_acquire()` 写互斥锁文件的形状（见第十一节第 5 项）、日志脱敏、首次 S23 FAIL 记录、A9/A10 原始证据。
- S0 取锁段仍只捕 `StageRefused`（见第二节 2.2），不是遗漏：`acquire_lock()` 的全部失败路径均已转为 `StageRefused`。

## 第九节 验收标准（模拟层面）

- 模拟跑两遍：146/146 通过、退出码 0；两跑除时间行与非确定性标识（时间戳、进程号、`renew_nonce`、竞争胜者身份）外逐行一致。
- 假 token 0 命中；T13（输出全文不含凭据原文与测试私钥）通过。
- difflib 比对：T01–T142 的 `check()` 调用行逐行未变（T13 在 `main()` 里核对输出）；改动只落在第六节清单区域与新增测试；新增 11 处 `check()` 调用行（T143–T146）。
- A10 六份原始证据 SHA 复算未变。

## 第十节 证据边界

- 模拟证明的是模拟逻辑，不能升级为真实脚本安全验收通过；146/146 不能升级为真实脚本安全验收通过。
- 模拟密钥均由固定测试种子派生，不是真实批准密钥。
- PROTECTED_DIR 与 EXPECTED_DIGEST 仍是待部署确认的参数。
- `/api/overview` 真实响应字段仍待确认（D 阶段实测时以真实字段核对）。
- Windows 五项待定事项仍待实施验收（命名互斥锁真实验收、164 对象 ACL/Owner 现场核对、Event Log 来源注册、服务账户交互式创建、`.bak` 回滚边界锚点 ACL 现场核实）。
- flock 只在 Linux 模拟环境可用；身份核验删除只约束协作进程。
- 替换前复核与 `os.replace` 之间仍只隔一个系统调用，写后复核能检出但只能报人工恢复（A10 已披露，本轮不变）。

## 第十一节 残余风险（须 GT 第十轮裁定）

1. 残留锁清理的“内容为空且 written==0 即删”一条，依赖的是 inode 一致（文件对象即我们创建的那个）+ 从未写入；若非协作进程在该窗口内就地改写内容且恰好仍为空（无实际内容可写），清理仍会删——该情形无可观测的身份信息可核对，已按“inode 一致 + 空内容”处理；目录 ACL 是最终防护，须 C 阶段现场核实。
2. `_mutex_acquire()` 写互斥锁文件处是与 `acquire_lock()` 同一形状（try/finally 关 fd、无 except）：写失败同样留残留互斥锁文件；下一次 `_mutex_acquire()` 读到无法解析的互斥锁文件时，`stale` 与 `dead` 均为 False，会自旋至超时拒绝，残留须人工清理。本轮按任务范围只修 `acquire_lock()`，该处未动；是否纳入下一轮，请 GT 裁定。
3. `renew_lease()` / `_takeover_lock()` 内的 `_mutex_release()` 调用返回值同样未检查（与 P1-2 同类问题，但不在 GT 第九轮任务范围内）。本轮只修 `_restore_config()` 一处；是否扩大到全部释放点，请 GT 裁定。
4. 互斥锁获取超时取 5.0 秒（与 `_mutex_acquire` 默认一致）；T144 竞争方超时取 0.5 秒。超时取值本身未在真实负载下验证。
5. S1 捕获扩大为 `Exception` 后，`_read_lock_fencing()` 抛非 `StageRefused` 的普通异常（如 `OSError` 未被其内部转掉的情形）同样进 S1 受限收尾——这是有意为之（取得锁后初始化失败一律受限收尾），不是误捕；`BaseException` 仍不捕获。
