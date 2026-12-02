# S23 A10 最小修正方案（修订版）

- 针对：GT 第八轮 A9 独立审查的两项新 P0（A9 暂缓签署，不批准 B）。
- 性质：只改模拟代码（`MockScriptRun`）与模拟测试；不改真实项目文件、不启动服务、不连正式数据库、不执行 WAL/备份/恢复。真实脚本的对应修改须另行出方案、另行审批（B 阶段）。
- 原则：最小改动——只修两项 P0 指出的控制流与竞争窗口；T01–T138 全部保留；T102/T113 断言保留；不扩大范围，不重构无关代码。

## 第一节 目标

1. 消除 `_check_teardown_fencing()` 的 fencing=None 默认放行（fail-open）。
2. 锁获取失败、取锁后初始化失败两种路径有显式定义、可断言的收尾行为，不再依赖隐式跳过。
3. fencing 检查与配置写入之间不再有可被接管利用的窗口：检查与写入在同一互斥锁内原子完成；一旦失锁，写操作拒绝、转人工恢复。
4. 新增测试只针对上述真实控制流与竞争窗口（T139–T142），不凑数。

## 第二节 P0-1 修法：fencing 缺失 fail-closed + 四态收尾

### 2.1 `_check_teardown_fencing()` 改 fail-closed

- 改前（A9 L1328–1344）：`claim_store is None` 返回 True；`_teardown_run_id is None or _teardown_fencing is None` 返回 True（注释“未写入时复核跳过（无锁可失）”）。
- 改后（A10 L1380–1400）：`claim_store is None`（内存模式，根本没有锁文件）才返回 True；claim_store 存在而 run_id 或 fencing 缺失返回 False。fencing=None 是“无法证明持有锁”，不是“无锁可失”。
- 影响面：仅收尾复核路径。内存模式（T01–T86 回归）不受影响——claim_store 为 None 时仍返回 True。

### 2.2 `run_stage_e()` 四态收尾（`teardown_state` 全程记录）

| 状态 | 进入条件 | 允许的收尾动作 | 拒绝/报告 |
|---|---|---|---|
| S0 never-acquired（尚未取得锁） | `acquire_lock()` 抛错 | 收尾按设计跳过（teardown_log 为空、写操作 0 次）；error 即原始获取失败 | 原始 `StageRefused("认领锁被占用")` 穿出 |
| S1 acquired-init-failed（已取得锁但初始化失败） | 取锁成功后 `_read_lock_fencing()` 或 `start_renewal()` 抛错 | 受限收尾：停实例（无操作、安全）可执行；恢复配置跳过（无物可恢复，`config_restore_skipped=True`）；正式库只读对账可执行、结论仅作记录；fencing 未知时 fail-closed 复核自动走失锁分支（同样跳过配置写操作） | 原始异常穿出（消息含“读 fencing 失败”或“续租线程启动失败”） |
| S2 lost-during-execution（执行中失锁） | A9 规则不变（E 操作每步前 `_assert_fencing()` 复核即停；收尾失锁分支） | 停实例（按 PID）、恢复配置跳过、正式库只读对账记不可信 | 拒绝并报人工恢复 |
| S3 release-failed（正常完成但释放锁失败） | 执行与收尾均成功，finally 里 `release_lock()` 返回 False | 无（收尾已在锁内完成） | **不得报告成功**：error 为 None 时置 `StageRefused("锁释放失败：锁状态不可信，须人工恢复")`；已有原异常时保留原异常、只记 `lock_release_failed` 标志。**行为变更**（A9 只记 flag） |
| 内存模式 no-lock-memory | claim_store 为 None | 收尾正常走（无锁文件、无锁可失） | — |

### 2.3 `_safe_teardown(allow_config_restore=True)`

- 新增可选参数（默认 True）。S1 调用时传 False：恢复配置步跳过并记 skipped，不记入 teardown_log。
- 参数可选：T104/T113 的无参猴子补丁仍可直接调用原函数。
- 失锁首次出现时，若当前状态为 `"acquired"` 则置为 `"lost-during-execution"`；S1 状态（`"acquired-init-failed"`）不被覆盖。
- 其余逻辑不变：`_teardown_lost_step()`（停实例可执行、恢复配置跳过、只读对账记不可信）沿用 A9。

### 2.4 `__init__` 新增属性

- `teardown_state`（初值 None）：供测试与上报断言。
- `_restore_config_after_check_hook`（初值 None）：仅测试用，见第四节。

## 第三节 P0-2 修法：配置恢复互斥原子写入

### 3.1 原子保护边界

`_restore_config()`（A10 L1188–1251）改后顺序（仅收尾路径且 claim_store 与 config_path 均有时走互斥分支；非收尾路径如 auth-only 的 `_cleanup_after_auth`，`_in_teardown` 为 False，走旧逻辑）：

1. `_restore_config_hook()`（旧钩子，T125 用）；
2. `fail_config_restore` 检查；
3. `_mutex_acquire(timeout=5.0)`——与续租（`renew_lease`）、接管（`_takeover_lock`）共用的同一互斥锁（`claim.lock.mutex`）；**获取超时即拒绝写操作、转人工恢复**（抛 `_TeardownLockLost`）；
4. 首次 fencing 复核（失败即抛 `_TeardownLockLost`）；
5. `_restore_config_after_check_hook()`（仅测试用，T141/T142）；
6. 写临时文件 + `os.fsync()`；
7. **替换前再复核**（失败则删临时文件、抛 `_TeardownLockLost`，不覆盖新持有者配置）；
8. `os.replace(tmp_path, config_path)`；`config_restore_writes += 1`；
9. **写后复核**（失败则报人工恢复，不再碰文件）；
10. `finally` 里 `_mutex_release`。

### 3.2 一致的互斥机制

续租、接管、配置恢复三方共用同一互斥锁，临界区边界一致：临界区内只含读锁→核对→写临时文件→`os.replace`→重读核对等文件操作。任何一方持有互斥锁期间，另两方不得进入临界区（T142 以协作竞争方超时拒绝证明）。

### 3.3 无法证明安全时停止写操作

互斥锁获取超时、首次复核失败、替换前再复核失败、写后复核失败——任一成立即拒绝写操作、转人工恢复，不写、不覆盖。**残余窗口如实披露：** 替换前再复核与 `os.replace` 之间仍只隔一个系统调用；写后复核能检出该窗口内的接管，但只能报人工恢复，不能把已覆盖的值找回来。非协作进程直接改目录仍须 ACL 防护（A9 已披露，本轮不变）。

## 第四节 逐项代码改动清单（A9 → A10）

| # | 位置 | 改动 | 依据 |
|---|---|---|---|
| 1 | 文件头 docstring（A10 L4–37） | 标题、运行命令、修订依据改为 GT 第八轮；修订点改为相对 A9 的 2 项 P0 | GT 第八轮 |
| 2 | `__init__`（A10 L1140） | 新增 `self.teardown_state = None` | P0-1 四态记录 |
| 3 | `__init__`（A10 L1146–1151） | 新增 `_restore_config_after_check_hook = None`（仅测试用） | P0-2 确定性测试 |
| 4 | `_restore_config`（A10 L1188–1251） | 互斥原子写：临界区内复核→写临时文件→替换前再复核→`os.replace`→写后复核；超时拒绝 | P0-2 |
| 5 | `_check_teardown_fencing`（A10 L1380–1400） | fail-closed：claim_store 存在而身份缺失返回 False | P0-1 |
| 6 | `_safe_teardown` 签名（A10 L1422） | 新增可选参数 `allow_config_restore=True` | P0-1 S1 |
| 7 | `_safe_teardown` 失锁分支（A10 L1463–1465、L1480–1482） | state 为 `"acquired"` 时置 S2 | P0-1 状态记录 |
| 8 | `_safe_teardown`（A10 L1470–1473） | `allow_config_restore=False` 时恢复配置跳过并记 skipped | P0-1 S1 |
| 9 | `run_stage_e` docstring（A10 L1542–1550） | 追加 A10 四态说明 | 文档一致性 |
| 10 | `run_stage_e` 资源获取（A10 L1588–1623） | 取锁包显式 try/except（S0）；读 fencing/启动续租包第二个 try/except（S1 受限收尾后 `raise` 原异常） | P0-1 |
| 11 | `run_stage_e` finally（A10 L1703–1710） | 释放失败且 error 为 None 时置 StageRefused（S3，行为变更） | P0-1 |
| 12 | `main()`（A10 L7954 起） | 输出头标题改为 A10；范围声明 138/138 改为 142/142，并加四态收尾与互斥原子写入 | 与模拟一致 |
| 13 | 新增测试 T139–T142（A10 L7529–7753）与 `_a10_p1_worker`（A10 L7920–7953） | 见第五节 | P0-1/P0-2 |

## 第五节 新增测试（T139–T142）

- **T139（P0-1）：** 两真实子进程。P1（`_a10_p1_worker`，fork 内自建审批/期望/信任，慢操作 0.6 秒×5 约 3 秒）完整执行一次 E；父进程轮询锁文件出现后以第二进程身份并发执行。断言 P2 0 写操作、不干扰 P1（报告第四节）。
- **T140（P0-1）：** 取锁后初始化失败两子情形，复用 T109/T110 注入手法，补上写操作断言。(a) 读 fencing 失败（fencing 未知，失锁分支）；(b) 续租启动失败（fencing 已知，受限收尾）。
- **T141（P0-2）：** 确定性钩子在复核通过后偷锁并写 NEW-HOLDER；替换前再复核必须发现、丢弃临时文件、拒绝替换。同步屏障/钩子精确制造竞争时刻，不用 sleep 或随机多进程竞争。
- **T142（P0-2）：** 同一钩子内竞争方 `_mutex_acquire(timeout=0.5)` 必须超时拒绝；本进程写操作正常完成 1 次。

## 第六节 保留项与不改动项

- T01–T138 全部保留；T102/T113 新断言保留（GT 第八轮已正式裁定接受）；T137 三重回滚边界继续如实披露；Windows 五项待定事项全部保留。
- 不改动：信任根验证、D 标记验证、E 审批验证、认领原子写、水位历史链、续租/接管互斥协议本身、日志脱敏、首次 S23 FAIL 记录、A2–A9 原始证据。
- S3 行为变更（释放失败不得报告成功）不影响 T102/T113：两处在 finally 前 error 已非空（T102 为 E 阶段 fencing 拒绝；T113 为收尾失锁），模拟结果两处均为 PASS。

## 第七节 验收标准（模拟层面）

- 模拟跑两遍：142/142 通过、退出码 0；两跑除时间行与非确定性标识（时间戳、进程号、`renew_nonce`、竞争胜者身份）外逐行一致。
- 假 token 0 命中；T13（输出全文不含凭据原文与测试私钥）通过。
- difflib 比对：T01–T138 的 `check()` 调用行逐行未变（T13 在 `main()` 里核对输出）；改动只落在第四节清单区域与新增测试。
- A9 六份原始证据 SHA 复算未变。

## 第八节 证据边界

- 模拟证明的是模拟逻辑，不能升级为真实脚本安全验收通过；142/142 不能升级为真实脚本安全验收通过。
- 模拟密钥均由固定测试种子派生，不是真实批准密钥。
- PROTECTED_DIR 与 EXPECTED_DIGEST 仍是待部署确认的参数。
- `/api/overview` 真实响应字段仍待确认（D 阶段实测时以真实字段核对）。
- Windows 五项待定事项仍待实施验收（命名互斥锁真实验收、164 对象 ACL/Owner 现场核对、Event Log 来源注册、服务账户交互式创建、`.bak` 回滚边界锚点 ACL 现场核实）。
- flock 只在 Linux 模拟环境可用；身份核验删除只约束协作进程。

## 第九节 残余风险（须 GT 第九轮裁定）

1. 替换前再复核与 `os.replace` 之间仍只隔一个系统调用；写后复核能检出、但只能报人工恢复，不能恢复被覆盖的值。是否接受该残余窗口，请 GT 裁定。
2. S3（释放失败不得报告成功）是行为变更：执行与收尾均成功、仅最后释放失败时，运行结果由“成功”改为“拒绝、须人工恢复”。是否接受，请 GT 裁定。
3. S0 的“跳过收尾”是显式设计分支：锁获取失败的进程不执行任何收尾动作，依赖的是“未取得锁即未改任何状态”的前提；若将来有代码在取锁前改了共享状态，该前提失效，须重审。
4. 互斥锁获取超时取 5.0 秒（与 `_mutex_acquire` 默认一致）；竞争方测试超时取 0.5 秒。超时取值本身未在真实负载下验证。
