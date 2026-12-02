# S23 A10 技术调查报告（修订版）

- 审查对象：A9 固定提交 `84bd3b7b293cfde9a48620f111fb3a187a323c42`，路径 `S23-stageA9/`；本次 A10 修订模拟代码 `s23_stageA10_simulation.py`，142 项测试。
- 修订依据：GT 第八轮 A9 独立审查（2026-12-02 16:01，浏览器逐字抄回，思考 3m 12s）。A9 暂缓签署，不批准进入 B。六份交付物齐全、字节数独立核对一致、138/138 模拟结果接受；T102/T113 断言改写正式裁定接受；互斥锁身份核验删除与独立进程竞争 Linux 模拟通过；但两项新 P0 未通过。
- 本次工作性质：只做技术方案、模拟代码和纯模拟测试。严禁改真实项目文件、启动服务、连正式数据库、执行 WAL/备份/恢复。A9 六份原始证据未动（SHA 已复算，见第八节）。
- 运行：`python3 -B s23_stageA10_simulation.py`，两遍均为 142/142 通过、退出码 0。

## 第一节 控制流检查结论（先核实、后落方案）

本节逐项核实 GT 第八轮两项 P0 主张对照 A9 模拟代码原文的结果。核实方法：直接读 A9 模拟代码（`S23-stageA9/s23_stageA9_simulation.py`，7,622 行）对应行，不依赖任务书转述。结论先行：**P0-1 的代码事实属实，但 GT 所述执行路径与代码不符（须纠正，不得照抄）；P0-2 的主张属实。**

### （一）P0-1：`_check_teardown_fencing()` 的 None 放行分支——属实

A9 代码 `MockScriptRun._check_teardown_fencing()`（L1328–1344）：

- L1335–1336：`if self.claim_store is None: return True`（内存模式，无锁文件——该分支合理，本轮保留）。
- L1340–1341：`if self._teardown_run_id is None or self._teardown_fencing is None: return True`，注释写“未写入时复核跳过（无锁可失）”。

核实结论：**属实。** fencing=None 不是“无锁可失”，而是“无法证明持有锁”，是 latent fail-open。claim_store 存在、身份未写入时默认返回 True，意味着任何在身份写入前调用复核的路径都会被放行。A10 已改 fail-closed：claim_store 存在而 run_id 或 fencing 缺失时返回 False（A10 代码 L1380–1400）。

### （二）P0-1：GT 所述“锁获取失败后仍执行安全收尾”路径——与 A9 代码不符，须纠正

GT 第八轮原文称：另一 E 进程正持锁时，本进程 `acquire_lock()` 获取失败，“异常进入内层 except，保存到 error，代码没有直接终止，而是继续调用 `_safe_teardown()`；此时 fencing 仍是 None，`_check_teardown_fencing()` 因 fencing 为 None 返回 True，接下来执行停实例、恢复配置、正式库对账”。

对照 A9 代码实际走向（`run_stage_e()`，L1427 起）：

- **外层 try（L1507）只有 finally、没有 except。** 资源获取段（L1509–1516）在此外层 try 内：`acquire_lock()`（L1511）抛 `StageRefused("认领锁被占用")` 时，异常直接穿出外层 try 到 finally（L1576 起：续租线程为 None、lock_acquired 为 False，什么都不做），再穿出 `run_stage_e()`。**`_safe_teardown()`（L1569）在该路径上根本没走到，配置写操作不可能发生。**
- **内层 try/except（L1517 起）只包执行阶段**（信任根、D 标记、E 审批、认领、E 操作五步），不包资源获取。GT 所述“异常进入内层 except”在代码里不存在——获取失败的异常进不了内层 except，因为内层 try 在获取成功之后才开始。
- 同理，取锁成功后 `_read_lock_fencing()`（L1513）或 `start_renewal()`（L1514）失败时，异常同样穿出外层 try 到 finally，只释放锁，收尾同样没走到。**A9 对“已取得锁但初始化失败”这一状态没有任何已定义的收尾行为**——锁被释放，但本 run 的状态、是否已改配置、是否需要对账，均无记录。

核实结论：**P0-1 的危险默认（fencing=None 返回 True）属实；但 GT 描述的执行路径不准确。** A9 代码里锁获取失败的真实走向是“异常穿出、收尾跳过”，而不是“进 except、继续收尾”。本轮修法采纳 GT 的修复要求（fail-closed + 四态显式收尾），但报告如实记录路径纠正：A9 的真实问题不是“获取失败后执行了写操作”，而是两点——(1) fail-open 默认本身存在，任何将来或别的调用点在身份未写入时调复核都会被放行；(2) 初始化失败路径无已定义的收尾行为，状态不可断言、不可审计。A10 把“跳过”写成显式分支（S0，见下表），并由 T139 断言写操作为零；把初始化失败写成受限收尾（S1），由 T140 断言。

### （三）A9 `run_stage_e()` 四种情况的实际执行路径（以代码行号为证）

| 情况 | A9 实际路径（行号为 A9 代码） | A9 结果 | A10 改后路径（行号为 A10 代码） |
|---|---|---|---|
| 锁获取失败（S0） | `acquire_lock()` L1511 抛错 → 穿出外层 try（L1507，只有 finally）→ finally（L1576）：lock_acquired 为 False，什么都不做 → 异常穿出 `run_stage_e()`；`_safe_teardown()`（L1569）未走到 | 收尾跳过（隐式，无状态记录、无断言） | 显式 try/except 包取锁（L1598–1603）：记 `teardown_state="never-acquired"`、error 即原始获取失败、`raise` 穿出；收尾按设计跳过，T139 断言写操作 0 次、teardown_log 为空 |
| 取锁后初始化失败（S1） | `_read_lock_fencing()` L1513 或 `start_renewal()` L1514 抛错 → 同样穿出外层 try → finally 只释放锁；收尾未走到，无已定义行为 | 锁已释放，但状态无记录、配置是否被改无断言 | 第二个 try/except（L1605–1623）：记 `acquired-init-failed`，先写 `_teardown_run_id/_teardown_fencing`，调 `_safe_teardown(allow_config_restore=False)` 受限收尾，再 `raise` 原异常；T140 断言两子情形 |
| 执行中失锁（S2） | E 操作每步前 `_assert_fencing()` 复核（L2514 起）→ 失锁即停 → 内层 except 记 error → `_safe_teardown()`（L1569）按失锁分支：停实例（按 PID）与只读对账执行、恢复配置跳过、对账结论记不可信（`_teardown_lost_step()` L1346–1363） | 拒绝并报人工恢复（T102/T113 断言） | 规则不变；失锁首次出现时 `teardown_state` 由 `"acquired"` 置为 `"lost-during-execution"`（A10 L1463–1465、L1480–1482），S1 状态不被覆盖 |
| 正常完成但释放锁失败（S3） | 执行成功 → 收尾成功 → finally 里 `release_lock()`（L1591）返回 False → **只记 `lock_release_failed=True`，不改执行结果**（L1594–1600 注释：“只记录，不把已定的执行结果改写”） | E 已成功仍报告成功（仅记 flag） | 释放失败且 error 为 None 时置 `StageRefused("锁释放失败：锁状态不可信，须人工恢复")`（A10 L1703–1710）；已有原异常时保留原异常、只记 flag。**行为变更**，见 Diff 第 5 项；T102/T113 不受影响（两处在 finally 前 error 已非空，见第三节） |

内存模式（claim_store 为 None）：A9 与 A10 均不取锁，`teardown_state="no-lock-memory"`，收尾正常走（无锁文件、无锁可失）。T01–T86 回归路径不变。

### （四）P0-2：`_restore_config()` 检查→写入的竞争窗口——属实

A9 代码 `MockScriptRun._restore_config()`（L1174–1200）实际顺序：

1. L1183–1184：`_restore_config_hook()`（测试钩子，T125 用它偷锁）；
2. L1185–1187：`fail_config_restore` 检查；
3. L1188：fencing 复核——`if self._in_teardown and not self._check_teardown_fencing(): raise _TeardownLockLost`；
4. L1193–1195：`open(tmp_path, "w")` → 写 `"ORIGINAL"` → `os.fsync()`；
5. L1197：`os.replace(tmp_path, self.config_path)`；
6. L1198：`config_restore_writes += 1`。

核实结论：**属实。** 复核（L1188）与 `os.replace`（L1197）之间无原子保护；该序列执行时不持有任何共用互斥锁——`_mutex_acquire`（L2134）只在续租（`renew_lease` L2539）与接管（`_takeover_lock` L2382）的临界区内使用，配置恢复不在其中。检查通过后、替换前发生接管时，旧进程的 `os.replace` 会覆盖新持有者的配置。

T125（L6867–6914）核实：钩子 `hook125` 在 `_restore_config` 开头（L1183–1184）就偷锁并写 NEW-HOLDER，发生在 fencing 复核（L1188）之前，故复核能发现；**T125 未覆盖“检查通过后、替换前发生接管”的情形。属实。**

A10 修法：复核、写临时文件、替换前再复核、`os.replace`、写后复核，全部纳入续租/接管共用的同一互斥锁（`claim.lock.mutex`）临界区（A10 `_restore_config` L1188–1251）；互斥锁获取超时、任一复核失败都拒绝写操作、转人工恢复。新增测试钩子 `_restore_config_after_check_hook`（A10 L1151），在首次复核通过后、写临时文件前调用，供 T141/T142 确定性制造竞争窗口（同步屏障/钩子，不用 sleep 或随机多进程竞争）。

**残余窗口如实披露：** 替换前再复核与 `os.replace` 之间仍只隔一个系统调用；写后复核能检出该窗口内的接管，但只能报人工恢复，不能把已覆盖的值找回来。非协作进程直接改目录仍须 ACL 防护（A9 已披露，本轮不变）。见修正方案第九节。

### （五）T109/T110 的实际断言范围——属实，缺口由 T140 补

- T109（L6304–6328）：读 fencing 注入失败时断言“拒绝 + 消息含‘读 fencing 失败’+ 锁文件不存在 + `lock_left_unreleased` 为假”。未断言收尾写操作（`config_restore_writes` / `config_restored` 均未查）。
- T110（L6330–6353）：续租启动注入失败时断言同上（消息含“续租线程启动失败”）。同样未断言写操作。

核实结论：**属实。** 两处测试只检查初始化失败后有没有遗留锁，没有验证初始化失败时是否错误执行了收尾写操作。T140 复用两处注入手法，补上写操作断言（两子情形均断言 `config_restore_writes == 0`、skipped 为真、锁已释放；并区分 fencing 未知时失锁分支与 fencing 已知时正常受限收尾）。

## 第二节 修法总览（A9 → A10，共 2 项 P0）

1. **P0-1（最严重）：锁获取失败后仍可能执行安全收尾。**
   - `_check_teardown_fencing()` 改 fail-closed（A10 L1380–1400）：claim_store 存在时 run_id 或 fencing 缺失返回 False；claim_store 为 None（内存模式）才返回 True。
   - `run_stage_e()` 按四态显式定义收尾动作（第一节（三）表）：S0 跳过、S1 受限收尾、S2 沿用 A9、S3 释放失败不得报告成功。
   - `_safe_teardown(allow_config_restore=True)`（A10 L1422）：新增可选参数，S1 传 False 时恢复配置跳过并记 `config_restore_skipped`；参数可选，T104/T113 的无参猴子补丁仍可直接调用。
   - `__init__` 新增 `teardown_state`（初值 None，A10 L1140）与 `_restore_config_after_check_hook`（初值 None，A10 L1151）。
   - 新增 T139（真实双进程：P1 正常执行、P2 获取失败 0 写操作）、T140（取锁后初始化失败两子情形）。
2. **P0-2：fencing 检查与配置写入之间仍有 TOCTOU。**
   - `_restore_config()` 原子写（A10 L1188–1251）：复核 → 写临时文件 → 替换前再复核（失败则删临时文件、抛 `_TeardownLockLost`）→ `os.replace` → 写后复核（失败则报人工恢复、不再碰文件），全程在同一互斥锁内；互斥锁获取超时（5.0 秒）即拒绝写操作、转人工恢复。非收尾路径（auth-only 的 `_cleanup_after_auth`，`_in_teardown` 为 False）走旧逻辑。
   - 续租、接管、配置恢复三方共用同一互斥锁（`claim.lock.mutex`），临界区边界一致。
   - 新增 T141（确定性：钩子在复核通过后偷锁并写 NEW-HOLDER，替换前再复核必须发现、丢弃临时文件、拒绝替换）、T142（互斥锁覆盖证明：竞争方 `_mutex_acquire(timeout=0.5)` 必须超时拒绝，本进程写操作正常完成 1 次）。

## 第三节 保留项（GT 第八轮已裁定 / 任务书要求）

- **T102/T113 新断言保留，不再回退。** GT 第八轮已正式裁定两处改写合理，不视为篡改历史测试。报告中明确标注：这是设计规则修正导致的断言调整（A9 第一节已述：GT 第七轮明确否决 A8 取舍“失锁后仍恢复配置 / E 已成功仍报告成功”），而不是测试通过率优化。原 A8 代码、A8 测试及 A8 首次失败记录必须保留（A8 证据未动，SHA 见第八节）。
  - A10 S3 行为变更（释放失败不得报告成功）不影响 T102/T113：T102 在 finally 前 error 已非空（E 阶段 fencing 拒绝）；T113 在 finally 前 error 已非空（收尾失锁，`teardown_errors` 非空 → `"E 安全收尾失败：…须人工恢复"`）。两处在 A10 下仍按原断言通过（模拟结果 T102/T113 均为 PASS）。
- **T123–T138 全部保留。** difflib 比对：A10 对 A9 的全部改动只落在第一节（四）所述补丁区域与新增测试；T01–T138 的 137 处 `check()` 调用行在 A10 中全部存在、逐行未变（第 138 项 T13 在 `main()` 里核对输出全文，不以 `check()` 调用行出现，两遍输出均含 `T13 PASS`）；新增 4 处（T139–T142）。T01–T122 除 T102/T113 两处断言外本体逐行未变（A9 已核实，本轮未再改动）。
- **T137 三重回滚边界继续如实披露**（水位 `.bak` 三重回滚：锚点不可写即拒绝、历史文件无半推进；T138 同场景锚点不可写断言保留）。
- **Windows 五项待定事项全部保留**（见第七节证据边界）。
- **Linux flock 不得冒充 Windows 命名互斥锁验收。** 本轮互斥锁模拟仍在 Linux flock 上；Windows 命名互斥锁须另行实测验收。
- **首次 S23 FAIL 永久保留**（2026-12-01 14:35，登录 HTTP 200 但 `run_s23_once.py` L162 `login["token"]` 报 KeyError: 'token'；GT 裁定不允许重跑；根因：token 在 HttpOnly session Cookie，脚本 Cookie 名写错且丢响应头）。A2–A9 原始证据不得覆盖、删除或修改。

## 第四节 新增测试 T139–T142（针对真实控制流/竞争窗口，不凑数）

| 测试 | 针对问题 | 手法 | 关键断言（均通过） |
|---|---|---|---|
| T139 | P0-1：第二进程获取锁失败 | 两真实子进程（fork）：P1（模块级工作函数 `_a10_p1_worker`，A10 L7920）完整执行一次 E（慢操作 0.6 秒×5，约 3 秒）；父进程轮询锁文件出现后以第二进程身份并发执行 | P2 `teardown_state=="never-acquired"`、teardown_log 为空、`config_restore_writes==0`、`config_restored` 为假、`instance_stopped` 为假、事后 `_check_teardown_fencing() is False`；P1 结果 `"e-executed"`、写操作 1 次、最终配置 ORIGINAL、锁已释放 |
| T140 | P0-1：取锁后初始化失败（补 T109/T110 写操作缺口） | 复用 T109/T110 注入手法，两子情形：(a) 读 fencing 注入失败（fencing 未知）；(b) 续租启动注入失败（fencing 已知） | 两情形均：状态 `acquired-init-failed`、写操作 0 次、skipped 为真、teardown_log `["停实例", "正式库对账"]`、锁已释放；(a) 另断言 `teardown_lost_lock` 为真、`baseline_untrusted` 为真、消息含“读 fencing 失败”；(b) 另断言 `teardown_lost_lock` 为假、消息含“续租线程启动失败” |
| T141 | P0-2：检查通过后、替换前接管 | 确定性钩子 `_restore_config_after_check_hook`：首次复核通过后偷锁（`_a9_steal_lock_file` 写 S23-RUN-OTHER/999）并写 NEW-HOLDER；不用 sleep/随机竞争 | 配置仍为 NEW-HOLDER、写操作 0 次、`teardown_lock_lost_at=="恢复配置（执行中）"`、拒绝含“人工恢复”、teardown_log `["停实例", "正式库对账"]`、`lock_release_failed` 为真、锁归属仍为 S23-RUN-OTHER/999、`.tmp` 不存在 |
| T142 | P0-2：互斥锁覆盖证明 | 同一钩子内，竞争方以协作方式 `_mutex_acquire(timeout=0.5)`，必须超时拒绝 | 竞争方超时拒绝；本进程写操作正常完成 1 次、配置为 ORIGINAL、结果 `"e-executed"`、锁已释放 |

## 第五节 模拟运行结果

- 第一遍：142/142 通过，退出码 0（输出头时间 2026-12-02 16:09:12 CST，Python 3.12.3，耗时约 3 分 11 秒）。
- 第二遍：142/142 通过，退出码 0（输出头时间 2026-12-02 16:12:26 CST，耗时约 3 分 12 秒）。
- 两跑一致性：逐行比对，除时间戳、进程号、`renew_nonce`、多进程竞争胜者身份（T133：第一遍 S23-RUN-RACE-3、第二遍 S23-RUN-RACE-0，均为“恰 1 获胜”的合法结果）四类非确定性标识外逐行一致；归一化后（时间戳/PID/nonce/胜者名替换为占位符）两份输出完全相同。142 项 PASS，0 项 FAIL。
- 假 token 命中：0。输出全文仅两处出现 "token" 字样，均为测试描述（T01“无顶层 token”、T09 复现 `login["token"]` KeyError 与已打码 Cookie），无凭据原文；T13（运行输出全文不含凭据原文与测试私钥）通过。
- T139–T142 全部通过（见第四节）。

## 第六节 代码与注释一致性核对表

逐项核对模拟代码与修正方案、报告三方表述一致（核对人：MUSE，2026-12-02）：

| 核对项 | 代码位置（A10） | 方案/报告表述 | 一致 |
|---|---|---|---|
| fencing 缺失 fail-closed，内存模式仍放行 | `_check_teardown_fencing` L1380–1400 | 报告第一节（一）、方案第二节 | 是 |
| 四态 `teardown_state` 全程记录，S1 不被 S2 覆盖 | `run_stage_e` L1590、L1600、L1604、L1617；`_safe_teardown` L1463–1465、L1480–1482（仅 state 为 `"acquired"` 时才置 S2） | 报告第一节（三）表、方案第三节 | 是 |
| S0 跳过收尾是显式设计分支，不是遗漏 | `run_stage_e` L1598–1603（注释写明“跳过本身就是本状态的定义”） | 报告第一节（二）纠正、方案第三节 | 是 |
| S1 受限收尾：停实例/只读对账可执行、恢复配置跳过 | `_safe_teardown(allow_config_restore=False)` L1422、L1470–1473；`_teardown_lost_step` L1346 起（A9 逻辑保留） | 报告第一节（三）表、方案第三节 | 是 |
| S3 释放失败不得报告成功（行为变更） | finally L1703–1710（仅 error 为 None 时置错） | 报告第一节（三）表、方案第三节、Diff 第 5 项 | 是 |
| 配置恢复全程在同一互斥锁内；超时 5.0 秒拒绝写操作 | `_restore_config` L1188–1251 | 报告第一节（四）、方案第四节 | 是 |
| 替换前再复核失败丢弃临时文件；写后复核失败只报人工恢复、不再碰文件 | `_restore_config` L1230–1245 | 报告第一节（四）、方案第四节 | 是 |
| `allow_config_restore` 可选，T104/T113 无参猴子补丁仍可直接调用 | `_safe_teardown` 签名 L1422、docstring L1441–1445 | 报告第二节、方案第三节 | 是 |
| T102/T113 断言未变；S3 变更不影响两处（finally 前 error 已非空） | T102 L6033 起、T113 L6428 起（check 行逐行未变） | 报告第三节、方案第六节 | 是 |
| 新增钩子仅测试用，真实脚本里不存在 | `_restore_config_after_check_hook` L1151、L1226–1227；`_a10_p1_worker` L7920 | 报告第四节、方案第五节 | 是 |
| 输出头标题与范围声明为 A10/142 | `main()` L7954 起、范围声明 L7964–7968 | 报告第五节 | 是 |

## 第七节 证据边界（模拟能证明什么、不能证明什么）

- **模拟证明的是模拟逻辑，不能升级为真实脚本安全验收通过。** 142/142 是 `MockScriptRun`（模拟）通过，不是真实修改后的 `run_s23_once.py` / `app.py` 通过。B/C/D/E 继续冻结，须另行批准。
- **模拟密钥均由固定测试种子派生，不是真实批准密钥。** 审批签名、信任根、D 标记、E 审批均为测试固件；真实批准密钥须另行登记核对。
- **PROTECTED_DIR 与 EXPECTED_DIGEST 仍是待部署确认的参数。** 模拟内为固定测试值；真实部署值须现场确认。
- **`/api/overview` 真实响应字段仍待确认。** D 阶段实测时以真实 overview 字段核对，不得用占位字段代核。
- **Windows 五项待定事项仍待实施验收：** (1) 命名互斥锁替代 Linux flock 的真实验收；(2) ACL/Owner 现场核对（164 对象清单）；(3) Event Log 来源注册；(4) 服务账户创建与权限（交互式设密）；(5) 正式库 `.bak` 回滚边界依赖锚点 ACL 的现场核实。
- **flock 只在 Linux 模拟环境可用。** Windows 下须用命名互斥锁重做验收，本模拟不冒充。
- **身份核验删除只约束协作进程。** 非协作进程直接改目录/锁文件仍须 ACL 防护；模拟内的“偷锁”夹具模拟的是有写权限的攻击者/另一进程，不是无权限者。
- **T133 多进程竞争胜者身份是非确定性的。** 两遍胜者不同（S23-RUN-RACE-3 / S23-RUN-RACE-0），断言只要求“恰 1 获胜”，不绑定胜者身份。
- **GT 第八轮所述 P0-1 执行路径已在本报告第一节（二）纠正。** 修法采纳 GT 的修复要求，路径记录以 A9 代码为准。

## 第八节 交付物与 SHA-256（本轮）

| # | 文件 | 字节数 | SHA-256 |
|---|---|---|---|
| 1 | `S23-stageA10-技术调查报告-修订版.md`（本文件） | 见 SHA-256 清单文件 | 见 SHA-256 清单文件 |
| 2 | `s23_stageA10_simulation.py` | 413692 | `cbff4b1e4bd8b56712ba6af6c9927a3bb91f85c70a870810e76cc99c301ae405` |
| 3 | `模拟运行输出-修订版-2026-12-02.txt` | 34481 | `7356c3a891388c9d67f6f52814219a31942126fa0bfb5a1e872b1247917739c0` |
| 4 | `S23-stageA10-最小修正方案-修订版.md` | 11675 | `b57548f082d61e48d01f71764bc1c10ec4c4ad7929a371b7ac26efee7944397f` |
| 5 | `SHA-256清单-A10-2026-12-02.txt` | 以清单文件自身为准（清单不自含） | 清单不记录自身哈希；定稿版 SHA-256 见交接记录，收到后可直接对本文件复算核对 |
| 6 | `S23-stageA10-A9到A10修订Diff.md` | 10062 | `94d5001bae09ef08485bb82573078ac9c8803b6ff896c13817387a09be0d3cad` |

说明：本报告自身的最终字节数与 SHA-256 见 SHA-256 清单文件——文件无法自含自身定稿哈希，本报告一行不填数值（A9 已废止“填入前一版实测值”的做法，该值是填入前版本的值、不是定稿值，不得引用）。模拟代码 SHA-256 由 MUSE 两次独立复算一致（补丁后与模拟运行后各一次，均为 `cbff4b1e…`）；输出文件 SHA-256 由 MUSE 对目录内第一验证跑输出实测（34,481 字节，见第五节）。

A9 六份原始证据复算未改动：报告 `c17e61a2…`、模拟 `79abc135…`、输出 `090348fb…`、方案 `7f942e5d…`、Diff `01c0a30d…`、清单 `0822d3b0…`（完整值见 `SHA-256清单-A9-2026-12-02.txt`）。A9 目录 `S23-stageA9/` 内无任何文件被改动。

## 第九节 未做的事

- 未改真实项目文件；未启动任何服务；未连正式数据库；未执行 WAL/备份/恢复。
- 未发 GT、未上传 GitHub（父代理接手）。
- 未动 A2–A9 任何原始证据；未动调度中心 Issue；未改台账。
- 未验证 Windows 命名互斥锁、未做现场 ACL 核对、未做真实脚本验收（B/C/D/E 冻结）。
