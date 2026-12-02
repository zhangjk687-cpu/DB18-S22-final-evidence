# S23 验收脚本最小修正方案（A9 修订版，GT 审查用）

| 项目 | 内容 |
|---|---|
| 修正对象 | D 盘隔离测试目录中的验收脚本 `run_s23_once.py`（仅此一文件） |
| 修正范围 | 只改登录认证相关行：`request()` L61–74（保留响应头 + `getheaders` 解析 + 统一安全出口 + Cookie 名 `session_token` 改 `session` + Secure 规则）、L161–162（登录取 Set-Cookie 的 session，overview 带 `Cookie: session=<值>`）；新增一个提取 helper（约 45 行，逐条 HttpOnly 检查）；**入口模式重构**：`--auth-only` / `--wal-restore` 双入口，E 代码 L166–194 移入 `run_stage_e()`，无 flag 拒绝运行；**A5 增**：`run_stage_e()` 签名改为显式参数传递（mode + expected，GT P1）、D 标记六项逐项核对（GT P1-1 + P0-2，run_id 与基线摘要）、E 审批签名凭证验证落地（GT P0，Ed25519 双人独立签名）、D 标记写入顺序改为全部清理与对账成功之后（GT 第二轮 P0-3）、marker 与 run_id 跨进程传递机制（GT 第二轮 P0-2，E 只加载不自生成）；**A6 增**（已保留）：公钥信任根（两把公钥分别登记可信 SHA-256 指纹，指纹来自独立受保护基线，E 入口先验指纹后验签，GT 第四轮 P0-1）、审批原子认领（独占锁在整个 E 操作期间保持，锁内重读、原子写入，GT 第四轮 P0-2）、撤销清单哈希链 + 双人确认（GT 第四轮 P1-1）、时间水位哈希链 + 原子写（GT 第四轮 P1-2）、run_id 只在 D 分支生成（GT 第四轮 P1-3）；**A7 增**（已保留）：锁覆盖整个 E 操作（GT 第五轮 P0-1）、租约续租与接管 fencing（GT 第五轮 P0-2）、时间水位追加式历史链（GT 第五轮 P1）；**A8 增**：E 安全收尾控制流重构（GT 第六轮 P0-1，成功与失败路径都执行安全收尾，不用 return 绕过）、取锁与初始化统一资源管理（GT 第六轮 P0-2，取锁→读 fencing→启动续租全在外层 try 内）、续租线程退出确认与线程异常上报（GT 第六轮 P0-3，stop_renewal 返回 alive/error，线程仍存活时不释放锁）、续租与接管共用原子互斥锁（GT 第六轮 P0-4，互斥锁文件 `claim.lock.mutex` 串行化临界区）、水位历史链接入 E 主流程（GT 第六轮 P1-1，`run_stage_e()` 内优先用 `WatermarkHistory`，`.bak` 交叉核对）、意向文件身份核验与原子接管（GT 第六轮 P1-1，删前重读核对指纹、改名到唯一垃圾名再删）、平台存活判定适配器（GT 第六轮 P1-2，`_platform_alive()` 为唯一探活入口，Linux 模拟用 `os.kill(pid, 0)`，Windows 真实脚本换 `OpenProcess`） |
| 状态 | **未批准**。B 阶段待凯哥批准。本方案只供 GT 审查；落地须凯哥批准后由 Codex 在本机执行。**A9 通过也不等于批准 B，更不等于批准 D 或 E**（GT 多轮审查均特别强调）。A8 第七轮裁定：暂缓签署，不批准 B；A9 交 GT 第八轮独立审查 |
| 依据 | 快照源码（GitHub 固定提交 724910d8，`S23-stageA2/` 三份文件，MUSE 已独立复算 SHA-256）+ 修订版模拟验证（138/138 通过，退出码 0）+ GT 第七轮独立审查（2026-12-02 15:13，A8 暂缓签署，三项 P0、两项 P1） |
| 关键变化 | 相对 A7 修订版的改动（GT 第六轮 A7 独立审查，2026-12-02 13:34 到达，A7 暂缓签署）：① P0-1 成功路径安全收尾被绕过（A7 的 `run_stage_e()` 在 try 内 `return "e-executed"` / `return "entered-but-not-executed"`，else 中的 `_safe_teardown()` 永不执行；except 只捕 `StageRefused`，普通异常也不进收尾；改为显式结果变量 + 内层 try/except 记 error + 执行阶段之后无条件执行一次 `_safe_teardown()`，收尾失败且无原异常则以收尾失败拒绝，有原异常则保留原异常）；② P0-2 取锁后初始化失败可能遗留锁（A7 的 `acquire_lock → _read_lock_fencing → start_renewal` 全在外层 try 之前，初始化失败时锁没有经过统一释放流程；改为三步全纳入同一个外层 try/finally，任一步失败都走统一 finally 清理）；③ P0-3 续租线程停止后未确认真正退出（A7 的 `stop_renewal()` 只有 `join(timeout=10)`，无 `is_alive()` 检查、无线程异常检查；`LeaseRenewer.run()` 只捕 `StageRefused`，其他异常丢到线程未处理异常打印里；改为 `stop_renewal()` 返回 `(alive, error)`，线程仍存活时不释放锁、不报告成功，锁留待人工恢复；`run()` 改捕 `BaseException`，任何异常都记入 `self.error` 由主线程检查上报）；④ P0-4 续租原子替换与锁接管之间仍有竞态窗口（A7 的 `renew_lease()` 读旧锁、核对 owner、写临时文件、`os.replace`、重读核对，与 `_takeover_lock` 的 `os.replace` 之间无共享互斥机制，写后检查不能替代写前原子所有权保护；改为续租与接管共用同一互斥锁文件 `claim.lock.mutex`（O_EXCL 创建、nonce 令牌），临界区全程串行化；屏障同步测试精确制造竞争）；⑤ P1-1 水位历史链未接入 E 主流程（A7 的 `run_stage_e()` 仍调旧 `WatermarkStore`，修正方案把切换安排到 B 阶段；改为 A8 在模拟主流程内优先接入 `WatermarkHistory`，执行前加载并全链验证历史与锚点，推进时同时验证两个链头；另给 `WatermarkHistory.load()` 增加 `.bak` 交叉核对）；⑥ P1-1 意向文件清理仍有竞态（A7 的 `_cleanup_stale_intent()` 读意向、判陈旧后直接 `os.unlink(intent_path)`，读删之间无身份核对；改为删前重读核对四项指纹、不符即放弃，删除经改名到唯一垃圾名再删垃圾名，绝不直接 unlink 意向路径本身；接管全程在互斥锁内）；⑦ P1-2 Windows 真实环境锁机制（A7 只给部署设计、未形成可验收方案；A8 在方案中定 Windows 正式实现：存活判定走 `OpenProcess`、执行互斥走命名互斥锁、进程异常退出时系统回收互斥锁、文件锁与命名互斥锁的选用结论及未定事项，见第六节新增小节；Linux 模拟结果不能冒充 Windows 实际验收）。A7 的六项修复全部保留，102 项测试（T01–T102）测试本体逐行未变（见第八节比对实测：A7 段 2,492 行、A8 段 2,520 行，difflib 相同比例 0.9944，差异全部是插入的 28 行 A8 测试脚手架，无一行被改动）。**相对 A8 修订版的改动（GT 第七轮 A8 独立审查，2026-12-02 15:13 到达，A8 暂缓签署）**：① P0-1 收尾中途失锁安全边界未闭环（A8 的 `_safe_teardown()` 三步循环调用，步与步之间没有任何 fencing 复核；锁已易主时只置 `lock_release_failed=True`，不改写执行结果；T113 断言“E 已成功仍报告成功”被 GT 明确否决；改为每步之前都做 fencing 复核，失锁后进入失锁收尾分支——停实例（只按本进程 PID）仍可执行、恢复配置必须停、正式库对账只读执行但结论记不可信；失锁后一律以 `StageRefused`（须人工恢复）拒绝，T113 与 T102 的断言同步改写，见第六节新增小节与修订版调查报告第一节）；② P0-2 互斥锁过期回收 TOCTOU（A8 的 `_mutex_acquire()` 过期回收直接 `os.unlink`，删除前无身份核对；`_mutex_release()` 先读核对再直接 `os.unlink`，核对依据的是旧读数；改为引入 `_mutex_unlink_if_identity()` 作为互斥锁唯一删除路径——打开文件 → `flock(LOCK_EX)` → fstat 核对 inode → 重读核对 nonce/pid/at → 全部一致才在持 flock 期间 unlink；过期回收与正常释放都走它）；③ P0-3 T114 同进程线程屏障不能证明跨进程安全（改为新增测试全部用 `multiprocessing` 真实子进程 + 进程间屏障同步，见第六节新增小节与第八节 T123–T138）；④ P1-1 水位历史链 `.bak` 回滚边界依赖 ACL（补充三重回滚边界的精确条件与锚点目录 ACL 最终防护边界，`advance()` 增加锚点可写预检，C 阶段新增 S37 五项核实）；⑤ P1-2 Windows 实现五项待定事项继续列出（与 A8 相同五项，不宣称已完成，S36 延续、新增 S37 与 S38 挂钩）。A8 的七项修复全部保留，122 项测试（T01–T122）测试本体逐行未变，唯一例外是 T102 与 T113 的断言按 GT 第七轮 P0-1 规则改写（见第八节比对实测：T01–T102 段相同比例 0.9954，差异全部在 T102 的 3 处替换块内；T103–T122 段相同比例 0.9701，差异全部在 T113 的 2 处替换块内）。其余 diff 仍按快照原文（`run_s23_once.py` 快照 207 行）逐行核对，行号与上下文以快照为准 |

## 一、前提与适用范围

1. **只改隔离验收脚本**，不碰 `app.py`、正式数据库、监督程序、启动安全门、备份脚本、测试流程与验收标准；E 代码只做位置移动（L166–194 移入 `run_stage_e()`），一行逻辑不改。
2. **第一次 S23 仍记 FAIL**。修正后不是“重跑失败的测试”，须按第七节阶段门（B→C→D→E）走新方案、新窗口、新批准。
3. **禁止直接重跑完整脚本**（GT 新增 P0，见第六节）：修正方案不提议重跑完整脚本；认证验证（D）与 WAL/备份/恢复（E）分属两道独立审批门；无 flag 时脚本拒绝运行。
4. **A9 新增五项只在 A 阶段做技术方案、模拟代码和纯模拟测试**（138/138），不落地、不签发真实凭证、不注册真实密钥；其中收尾 fencing 复核、互斥锁身份核验删除、跨进程测试、水位锚点可写预检在模拟内已实现，真实脚本的落地仍是 B 阶段步骤，须 C 阶段静态检查核对（S37–S39 新增）。A8 新增七项（安全收尾控制流、初始化统一资源管理、续租线程退出确认、续租与接管共用互斥锁、水位历史链接入 E 主流程、意向文件身份核验、平台存活判定适配器）与 A7 新增三项（锁覆盖整个 E 操作、租约续租与接管 fencing、时间水位追加式历史链）仍在 B 阶段落地。A6 新增五项（公钥信任根、审批原子认领、撤销清单哈希链、时间水位哈希链、run_id 分支）全部保留。

## 二、修正原则

- 最小改动：只动 `request()` L61–74、L161–162 两处 + 一个 helper + 入口模式重构；不改测试流程、不改验收标准、不改函数签名（除必须外）。
- 单一凭据来源：全脚本只用一个凭据变量，其值只能来自登录响应的 `Set-Cookie`。
- 显式行为：不用共享 CookieJar 自动携带，用显式 `Cookie` 请求头（可审计、可 pin 源）。
- 失败即停止：任一步失败以非零退出，不重试、不猜字段、不降级。
- 阶段门：认证验证与 WAL/备份/恢复拆成两个独立入口，各有各的批（见第六节、第七节）。
- 确定性隔离：D/E 的隔离不依赖监督程序的终止时机，只依赖代码结构（`return` 的位置与函数首行自检）。
- 显式参数：模式、标记、审批凭证一律显式传参，不读隐式全局变量（GT P1-2）；期望上下文同样显式传参，`run_stage_e()` 内部一律用收到的 expected，不读模块级常量（GT 第四轮 P1）。
- 审批凭证：D 通过标记只证明 D 跑过且通过，不能代替 E 审批；E 入口必须验证独立的 E 审批签名凭证（GT P0，见第六节）；签名须绑定项目实例、D 通过标记、运行实例、E 阶段、approval_id、批准时间、有效期，缺失、过期、无效、重复使用或内容不匹配立即拒绝。
- 跨进程传递：marker 与 run_id 只在 D 生成一次，随 D 标记文件传给 E；E 只加载不自生成（GT 第二轮 P0-2，见第六节）。
- 标记写入时机：D 通过标记在全部清理与对账成功之后才写，失败路径不留有效标记（GT 第二轮 P0-3，见第六节）。
- 信任根先行：E 入口验证签名之前，先验证公钥指纹是否等于独立受保护基线登记的可信值；指纹不符即拒绝，不走到验签（GT 第四轮 P0-1，见第六节）。
- 原子认领：审批“查已用”与“记已用”之间须有跨进程互斥；独占锁在整个 E 操作期间保持，认领在锁内重读后原子写入；认领写入失败即停止，不带未记录的已用状态执行 E（GT 第四轮 P0-2，见第六节）。
- 链式防删：撤销记录与时间水位以哈希链存，删一条、改一条即断链拒绝；加载失败一律 fail-closed，不猜旧值（GT 第四轮 P1-1、P1-2，见第六节）。
- run_id 单一来源：run_id 只在 D 分支生成一次；E 分支只从 D 标记与已验证审批加载，不生成新值（GT 第四轮 P1-3，见第六节）。
- 锁覆盖全程（A7，GT 第五轮 P0-1）：独占锁从取锁起覆盖门禁、认领、全部 E 操作与安全收尾，`finally` 里最后释放；释放先于 E 操作的顺序是缺陷，不是“持有期”——方案文字与代码顺序须一致，模拟须建模释放与 E 操作的先后顺序（见第六节）。
- 租约是活物不是死值（A7，GT 第五轮 P0-2）：`renew_lease()` 必须有真实调用点（续租线程）；过期不等于死亡，存活核对是接管的前提；接管是原子操作，不是“读→删”两步；释放与续租同时核对 owner_pid、run_id、fencing 三项，任一不符即不动。
- 历史链须有独立锚点（A7，GT 第五轮 P1）：单条记录的哈希自洽不能证明“这是最新”；最新链头须与独立受保护目录里的锚点链逐项比对；`.bak` 恢复须验证链完整且链头与锚点一致，否则拒绝回滚；`recover_temp()` 只清临时文件，与 `.bak` 恢复是两个不同的函数，不得混写。
- 成功与失败都收尾（A8，GT 第六轮 P0-1）：执行阶段不用 `return` 绕过收尾，结果与异常记入显式变量；`_safe_teardown()` 在执行阶段之后无条件执行一次；收尾失败不能伪装成功，有原异常时保留原异常、收尾失败记入清单上报（见第六节）。
- 初始化失败也要走统一清理（A8，GT 第六轮 P0-2）：取锁、读 fencing、启动续租全部在同一个外层 try/finally 内；任一步失败都走统一 finally，不遗留活动锁；锁是否真正取得、续租线程是否启动须以显式标志区分（见第六节）。
- 线程退出必须确认，不能只等 join 超时（A8，GT 第六轮 P0-3）：`join(timeout)` 超时返回不代表线程已结束；线程仍存活时不得正常释放锁并报告成功；续租线程内任何异常都须由主线程检查上报（见第六节）。
- 续租与接管共用同一互斥机制（A8，GT 第六轮 P0-4）：核对与替换之间不是原子事务时，写后检查不能替代写前原子所有权保护；续租前后都验证 fencing，旧持有者不得替换新持有者的锁；竞争测试须用同步屏障精确制造，不能靠随机多进程碰运气（见第六节）。
- 水位历史链必须接入主流程才算闭环（A8，GT 第六轮 P1-1）：独立测试通过不能直接认定 E 主流程具备水位抗回滚能力；E 每次执行前加载并验证历史链及独立锚点，推进时同时验证两个链头；水位验证失败时 E 操作计数为零（见第六节）。
- 接管锁也要身份核验（A8，GT 第六轮 P1-1）：意向文件清理的读删之间须再次核对文件身份；删除须经改名到唯一垃圾名再删垃圾名，绝不直接 unlink 意向路径本身（见第六节）。
- 存活判定只走平台适配器（A8，GT 第六轮 P1-2）：全文件唯一的进程探活调用点是 `_platform_alive()`；Linux 模拟实现用 `os.kill(pid, 0)`，Windows 真实脚本把本函数体换成 `OpenProcess` 句柄核对，其余代码只调本函数，不直接碰进程 API（见第六节）。
- 收尾失锁即停，失锁后只做不冲突的操作（A9，GT 第七轮 P0-1）：`_safe_teardown()` 每步之前都做 fencing 复核；失锁后停实例（只按本进程 PID）仍可执行、恢复配置必须停、正式库对账只读执行但结论记不可信；失锁后一律不得报告成功，须以 `StageRefused`（须人工恢复）拒绝（见第六节）。
- 互斥锁删除只经身份核验（A9，GT 第七轮 P0-2）：互斥锁的删除时刻须在 `flock` 内重读核对 nonce/pid/at 与 inode，全部一致才删；旧读数不能直接删；该机制只约束协作进程，非协作进程直接 `unlink` 仍可破坏，部署上靠目录 ACL 兜底，不得夸大（见第六节）。
- 跨进程测试须用真实子进程（A9，GT 第七轮 P0-3）：竞争测试不得用 `threading.Barrier` 冒充进程竞争，须用 `multiprocessing` 真实子进程 + 进程间屏障同步；子进程测试须设 `join` 超时 + `terminate` 兜底，不留僵尸进程（见第六节）。

## 三、两处修正（diff 形式，针对快照真实行号）

### 修正 1——`request()` L61–74：保留响应头 + 统一安全出口 + Cookie 名修正 + Secure 规则

**现状（快照原文，`run_s23_once.py` L61–74）**：

```python
def request(method,path,body=None,token=None):
    c=http.client.HTTPConnection("127.0.0.1",18767,timeout=3)
    hdr={"Content-Type":"application/json"}
    if token:
        hdr["Cookie"]="session_token="+token
    with closing(c):
        c.request(method,path,json.dumps(body) if body else None,hdr)
        r=c.getresponse()
        b=r.read()
        if r.status!=200:
            raise RuntimeError(f"{path} HTTP {r.status}")
        if path=="/":
            return len(b)
        return json.loads(b)
```

三处问题（快照证实）：① 全程不读响应头，`Set-Cookie` 被丢弃；② Cookie 名 `session_token` 错误，服务端只认 `session`（`app.py` L36、L76–79）；③ 无显式源 pin 与 3xx 拒绝策略（`http.client` 不自动跟随重定向，但无统一安全策略；非 200 才抛错，302 靠状态码分支兜底，未在发前验源）。

**修正后**：

```python
ALLOWED_ORIGIN = ("http", "127.0.0.1", 18767)

def request(method,path,body=None,token=None):
    # 统一安全出口（P0-1）：固定协议 http、主机 127.0.0.1、端口 18767
    # 三项全等才发；每次发凭据前重验源（request() 内写死该源，不接受
    # 调用方传入其他 host/port；localhost 也不行）。
    c=http.client.HTTPConnection("127.0.0.1",18767,timeout=3)
    hdr={"Content-Type":"application/json"}
    if token:
        hdr["Cookie"]="session="+token
    with closing(c):
        c.request(method,path,json.dumps(body) if body else None,hdr)
        r=c.getresponse()
        if r.status in (301,302,303,307,308):
            raise RuntimeError(f"{path} HTTP {r.status} redirect refused")
        b=r.read()
        if r.status!=200:
            raise RuntimeError(f"{path} HTTP {r.status}")
        if path=="/":
            return len(b)
        return json.loads(b), r.getheaders()
```

要点：

- 返回值改为 `(body, headers)` 二元组（登录调用方须取 headers；其余调用方按第五节适配，见下）。
- `token=` 最终以 `Cookie: session=<值>` 发出（L65 的 `session_token` 改为 `session`；**已确认**不是 Bearer，无须改 helper 的头形态）。
- 3xx 显式拒绝（不跟随、不向 `Location` 转发凭据），先于读 body。
- Secure 规则（P0-2）：本修正不向请求头加任何 Secure 相关内容；若登录响应的 session 带 Secure，提取 helper（第四节）即拒绝，不走到发 overview 这一步；不擅自给生产源码加 Secure。
- `http.client` 不自动跟随重定向是事实，但修正后仍保留显式 3xx 分支——策略必须写在代码里，不能依赖库的默认行为。

### 修正 2——L161–162：登录取 Set-Cookie 的 session，overview 带 `Cookie: session=<值>`

**现状（快照原文，`run_s23_once.py` L161–162）**：

```python
login=request("POST","/api/login",dict(username=user,password=...))
overview=request("GET","/api/overview",token=login["token"])
```

其中 `password=...` 处为文件中的测试口令字面值，本方案不复述。两处错：L162 误读 `login["token"]`（JSON 无顶层 token，报 `KeyError: 'token'`）；即使修掉，L65 的 `session_token` 错名也会让 overview 401。

**修正后**：

```python
login_body, login_headers = request("POST","/api/login",dict(username=user,password=...))
session_cookie = extract_session_cookie(login_headers)  # 唯一凭据来源
overview_body, _overview_headers = request("GET","/api/overview",token=session_cookie)
```

其中 `login_body` 为登录 JSON（含 `username`、`role`、`must_change_password`，不读其中任何 token 字段）；`session_cookie` 在登录后立即提取，全脚本只此一个凭据变量；`login["token"]` 与 `session_token` 从全脚本删除。

## 四、新增 helper（约 45 行，只用标准库；A3 改逐条 HttpOnly 检查）

```python
from http.cookies import SimpleCookie

class _FailStop(RuntimeError):
    """失败即停止：任一步骤失败即中止，不继续、不重试、不猜字段。"""

def _split_merged_set_cookie(value):
    """把一个可能含逗号合并的 Set-Cookie 头值拆成单条 Cookie 串。
    只在逗号后紧跟“Cookie 名=”时才拆分（Expires 日期里的逗号不误拆）。
    已知局限：Cookie 值本身含“, 名=”时会被错切，此时提取失败即停止，
    不猜（见修订版调查报告第三节第二项）。"""
    import re
    parts = re.split(r",\s*(?=[A-Za-z0-9_\-]+\s*=)", value)
    return [p.strip() for p in parts if p.strip()]

def extract_session_cookie(headers_list):
    """从登录响应头列表提取 session Cookie；任一不满足即失败即停止。
    入参是 r.getheaders() 形态的列表 [(name, value), ...]，逐条解析。
    注：不用 getheader() 取单个合并串——标准库 getheader() 把多个
    同名头的值以 ", " 合并返回（CPython 3.12.3 实测），合并串是有损
    形态（值含逗号时错切、HttpOnly 无法逐条归属），不可作提取依据；
    A2 的“getheader() 只取首值”是错的，现予纠正。"""
    raw_values = [v for (k, v) in headers_list
                  if k.lower() == "set-cookie"]
    if not raw_values:
        raise _FailStop("FAIL: 登录响应缺少 Set-Cookie，停止")
    session_values = []
    session_secure = False
    all_httponly = True  # A3 改：每一条 session 都必须有 HttpOnly
    session_count = 0
    for raw in raw_values:
        for piece in _split_merged_set_cookie(raw):
            jar = SimpleCookie()
            jar.load(piece)
            morsel = jar.get("session")
            if morsel is None:
                continue
            session_count += 1
            session_values.append(morsel.value)
            if morsel.get("secure"):
                session_secure = True
            if not morsel.get("httponly"):
                all_httponly = False
    if not session_values:
        raise _FailStop("FAIL: Set-Cookie 中没有 session，停止")
    if len(set(session_values)) > 1:
        raise _FailStop("FAIL: session 被重复设置且值不一致，停止")
    value = session_values[0]
    if not value:
        raise _FailStop("FAIL: session 值为空，停止")
    if session_secure:
        # P0-2：带 Secure 的 Cookie 一律拒绝经明文 HTTP 发送；
        # 不许为通过测试忽略 Secure；不擅自给生产源码加 Secure。
        raise _FailStop("FAIL: session 带 Secure，拒绝明文发送，停止")
    if not all_httponly:
        # A3 改：逐条检查，任意一条 session 缺 HttpOnly 即停止；
        # 去掉 A2 的累计 OR 逻辑（一条有、一条没有会被漏过）。
        raise _FailStop("FAIL: 存在未标记 HttpOnly 的 session Cookie，停止")
    return value
```

## 五、修正后的登录与认证序列（参考实现）

```python
ALLOWED_ORIGIN = ("http", "127.0.0.1", 18767)
BASE_URL = "http://127.0.0.1:18767"

# 登录：走统一安全出口，保留完整响应头——修正 1
login_body, login_headers = request("POST", "/api/login", json=credentials)
session_cookie = extract_session_cookie(login_headers)  # 唯一凭据来源

# overview：用提取的 session_cookie ——修正 2
overview_body, _ov_headers = request("GET", "/api/overview", token=session_cookie)

# 核对 overview 授权结果符合测试实例预期（HTTP 200 ≠ 认证成功）——
# 授权结果的字段形态以真实 overview_stats() 输出为准（仍待确认，
# 见第九节）；占位字段不得代核。
# 校验通过后：清理内存凭据、保存 D 通过标记、对账正式库，停实例。
# 注意：--auth-only 模式此处即 return，不续跑 WAL/备份/恢复（见第六节）。
```

**必须同时满足的配套要求**（不在 diff 里，但修正无效即未完成）：

- 发 overview 前校验目标源为 `http://127.0.0.1:18767`，否则发前拒绝（Cookie 不区分端口；`localhost` 也不行）。
- 关闭自动重定向；收到 3xx 即停止，不向 `Location` 转发凭据。
- 凭据只放内存变量；测试结束清理（同长度覆写后删引用、置空）；不记日志、不写文件；日志只记元数据。
- 任一步失败以非零退出，不重试、不猜字段。

**返回值适配说明**：`request()` 返回值改为 `(body, headers)` 后，脚本内其余调用点（首页 `"/"` 探测等）须同步适配——只改返回值的解包形式，不改其逻辑；适配点在 C 阶段静态检查时逐项核对（见第八节 S9）。

## 六、入口模式重构：--auth-only 与 --wal-restore（A3 新增，GT P0）

### 为什么必须拆入口

**快照证实**（`run_s23_once.py` L166–194，逐行核对）：overview 成功后，脚本自动继续执行：`stop(pair)` → `PRAGMA wal_checkpoint(TRUNCATE)` + 断言 → 复制备份 db→备份→恢复验证 → `PRAGMA integrity_check` + 断言 → `pair=start(); stop(pair)`（再次启动服务）。即该脚本是一次跑完认证 + WAL + 备份 + 恢复 + 重启的完整链条，无 flag 即跑完整链条，不存在“只跑认证”的开关。直接重跑完整脚本，等于未经批准执行 WAL、备份、恢复——这是 GT 新增 P0 禁止的行为。A2 方案靠监督程序定时杀进程隔离，GT 判定不可靠（终止时机偏移就可能进入 WAL/备份）。

### 重构设计（diff 形式，针对快照 L150–203 原文）

**现状（快照原文结构，`run_s23_once.py` L150–203）**：

```python
pair=start()                                  # L150
...  # 插入隔离样本行（L153-159）
login=request("POST","/api/login",...)         # L161
overview=request("GET","/api/overview",token=login["token"])  # L162
print("LIVE OVERVIEW",overview,flush=True)    # L163
print("ISOLATED SAMPLE",marker,...)           # L165
stop(pair); pair=None                         # L166-167
within()                                      # L168
...  # WAL TRUNCATE + 断言（L169-175）
within()                                      # L176
...  # 复制备份/恢复 + digest 断言（L177-184）
...  # integrity_check + 样本比对 + 保存证据（L185-191）
pair=start(); stop(pair); pair=None           # L192-194
# finally（L195-202）：停实例、恢复配置、正式库前后对账
print("S23 CORE PASS; ...")                   # L203
```

**重构后**：

```python
import argparse

def run_stage_e(mode, d, db, marker, expected, e_approval, trust):
    """E 段独立入口（只设计门禁，执行路径须单独批准）。
    A4 改（GT P1-2）：mode 作显式参数，不读 main() 的局部变量 MODE，
    不读任何隐式全局变量。
    A5 改（GT 第四轮 P1）：expected 作显式参数，内部核对一律用收到
    的 expected，不再读模块级 INSTANCE；trust（公钥基线/撤销/已用/
    水位）同样显式传入。
    A5 改（GT 第二轮 P0-2）：marker 是从 D 标记文件加载的值（见
    main()），不是 E 进程新生成的 marker；样本绑定：用该 marker 重读
    恢复库样本行，与 D 证据比对。
    A6 改（GT 第四轮 P0-1）：验签之前先验信任根——verify_trust_root()
    核对两把公钥的 SHA-256 指纹是否等于独立受保护基线登记的可信值；
    指纹不符即拒绝，不走到验签。
    A6 改（GT 第四轮 P0-2）：先取独占锁（claim.lock），认领在锁内重
    读后原子写入；写入失败即停止，不带未记录的已用状态执行 E。
    A6 改（GT 第四轮 P1-2）：水位改走哈希链原子推进（见下）。
    A7 改（GT 第五轮 P0-1）：锁覆盖整个 E 操作——取锁后，门禁、认
    领、全部五步 E 操作、安全收尾都在锁内完成；释放是 finally 里的
    最后一步（先停续租线程，再释放；核对 owner_pid + run_id +
    fencing，锁已易主即不动）。A6 缺口（已核实）：旧 run_stage_e()
    在 finally 里先释放锁，WAL/备份/恢复/重启全在锁外执行，与“锁
    在整个 E 操作期间保持”的注释不一致；本轮修齐。
    A7 改（GT 第五轮 P0-2）：取锁后立即启动续租线程（LEASE/3 周期
    调用 renew_lease），长 E 操作期间租约不断；每步 E 操作前复核
    fencing（锁已易主或租约过期即停）。
    A7 改（GT 第五轮 P1）：水位改走追加式历史链（见下 WatermarkHistory）；
    旧 WatermarkStore 保留作回归对照。
    A8 改（GT 第六轮 P0-1）：成功与失败路径都执行安全收尾——执行阶段
    不用 return，结果记入 result 变量；StageRefused 与普通异常都记入
    error 变量；_safe_teardown() 在执行阶段之后无条件执行一次，成功
    与失败路径都走；收尾失败时无原异常则以收尾失败拒绝，有原异常则
    保留原异常、收尾失败记入 teardown_errors 上报；最后按 error 决定
    返回或抛原异常。A7 缺口（已核实）：try 内 return
    “e-executed”/“entered-but-not-executed” 直接返回，else 中的
    _safe_teardown() 永不执行；except 只捕 StageRefused，其他异常
    也不进收尾。
    A8 改（GT 第六轮 P0-2）：取锁、读 fencing、启动续租全部纳入同一
    个外层 try/finally（统一资源管理）；任一步失败都走统一 finally
    清理，不遗留活动锁。A7 缺口（已核实）：acquire → _read_lock_fencing
    → start_renewal 全在 try 之前，初始化失败时锁没有经过统一释放流程。
    A8 改（GT 第六轮 P0-3）：finally 里停续租线程后确认真正退出
    （stop_renewal 返回 alive/error）；线程仍存活时不释放锁、不报告
    成功，锁留待人工恢复；线程内异常由主线程检查上报。A7 缺口
    （已核实）：join(timeout=10) 超时返回不代表线程已结束，后续仍
    执行 release_lock；LeaseRenewer.run() 只捕 StageRefused，其他
    异常丢到线程未处理异常打印里，主线程看不到。
    A8 改（GT 第六轮 P1-1）：WatermarkHistory 接入 E 主流程——提供
    watermark_history 时，执行前加载并全链验证历史与锚点，推进时
    同时验证两个链头；未提供时沿用旧 WatermarkStore（T01–T102
    回归）。A7 缺口（已核实）：新历史链只独立测试（T96–T101），
    run_stage_e() 仍调旧类；修正方案把切换安排到 B 阶段。
    A9 改（GT 第七轮 P0-1）：收尾 fencing 复核与失锁操作边界——
    _safe_teardown() 每步之前都做 fencing 复核（重读锁文件，核对
    run_id + fencing 与本 run 一致、租约未过期）；复核失败即进入失锁
    收尾分支：停实例（只按本进程 PID）仍可执行、恢复配置必须停、
    正式库对账只读执行但结论记不可信；失锁后一律以 StageRefused
    （须人工恢复）拒绝，即使 E 五步已成功。A8 缺口（已核实）：三步
    循环调用，步与步之间没有任何 fencing 复核；锁已易主时只置
    lock_release_failed=True，不改写执行结果；T113 断言“E 已成功
    仍报告成功”被 GT 明确否决。
    A9 改（GT 第七轮 P0-2）：互斥锁身份核验删除——
    _mutex_unlink_if_identity() 是互斥锁唯一删除路径（flock 内重读
    核对 nonce/pid/at 与 inode，全部一致才删）；过期回收与正常释放
    都走它。A8 缺口（已核实）：过期回收直接 os.unlink，删除前无身
    份核对；释放先读核对再直接 os.unlink，核对依据的是旧读数。
    A9 改（GT 第七轮 P1-1）：WatermarkHistory.advance() 增加锚点可
    写预检——锚点不可写时拒绝且不产生半推进的历史记录；.bak 三重
    回滚边界（回滚目标恰好等于 .bak 状态时交叉核对无法发现）已在
    方案中写明精确条件，防护责任在锚点目录 ACL（C 阶段 S37 五项
    核实）。
    纵深防御：函数首行依次自检五项门禁，任一不满足即拒绝：
    ① 模式确为 --wal-restore；② 信任根（指纹验证）；③ D 通过标记
    六项逐项核对（A5 P0-2，见下）；④ E 审批签名凭证验证（A5 P0，
    见下）；⑤ 样本绑定。"""
    if mode != "wal-restore":
        raise RuntimeError("FAIL: E 入口要求 --wal-restore，停止")
    # A8 P0-1：显式结果与异常变量；执行阶段不用 return，不用
    # try/except/else（return 会绕过 else，else 不可靠）。
    result = None
    error = None
    teardown_errors = []
    lock_acquired = False
    fencing = None
    renewer = None
    renewer_started = False
    renewer_alive = False
    renewer_error = None
    try:
        # ---- 资源获取（外层 try 内；任一步失败都走统一 finally）----
        # A8 P0-2：取锁 → 读 fencing → 启动续租全在 try 内。
        claim_lock = acquire_claim_lock(d, expected["run_id"])
        lock_acquired = True
        fencing = claim_lock["fencing"]
        renewer = start_renewal(d, expected["run_id"], fencing)
        renewer_started = True
        # ---- 执行阶段（不用 return；结果与异常记入变量）----
        try:
            # A8 P1-1：水位历史链优先——执行前加载并全链验证历史与
            # 锚点；未接历史链时沿用旧 WatermarkStore。
            if trust.get("watermark_history") is not None:
                h_head, _a_head = load_watermark_history(
                    d, trust["protected_dir"])
                trust["watermark"] = datetime.fromisoformat(
                    h_head["value_iso"])
            elif trust.get("watermark") is not None:
                stored = load_watermark(d / "00-审批与基线"
                                        / "S23-时间水位.json")
                trust["watermark"] = datetime.fromisoformat(
                    stored["value_iso"])
            verify_trust_root(trust)  # A6 P0-1：指纹先行（见下）
            d_marker = load_d_pass_marker(d)  # 见下
            verify_d_marker(d_marker, expected)  # 六项逐项核对，见下
            verify_e_approval(e_approval, expected, trust)  # 签名验证，见下
            verify_sample_binding(d, marker, expected)  # 样本绑定，见下
            # 门禁全开：锁内原子认领（fresh read + 原子写），再推进水位
            # （写失败即拒绝，不带未记录的已用状态执行 E）。
            claim_approval(d, e_approval["approval_id"],
                           expected["run_id"], expected["instance"])  # 见下
            trust["consumed_ids"].add(e_approval["approval_id"])
            # A8 P1-1：水位推进（历史链：同时验证两个链头）。
            if trust.get("watermark_history") is not None:
                advance_watermark_history(d, datetime.now(  # A7 P1，见下
                    timezone(timedelta(hours=8))))
            else:
                advance_watermark(d, datetime.now(  # A6 P1-2，见下
                    timezone(timedelta(hours=8))))
            # 五步 E 操作全部在锁内执行；每步前复核 fencing（A7 P0-1/P0-2）：
            # 锁已易主或租约过期即立即停止，不再执行剩余步骤。
            assert_fencing(d, expected["run_id"], fencing)
            within()
            ...  # WAL TRUNCATE + 断言（原 L169-175，一行逻辑不改）
            assert_fencing(d, expected["run_id"], fencing)
            within()
            ...  # 复制备份/恢复 + digest 断言（原 L177-184）
            assert_fencing(d, expected["run_id"], fencing)
            ...  # integrity_check + 样本比对 + 保存证据（原 L185-191）
            assert_fencing(d, expected["run_id"], fencing)
            pair=start(); stop(pair)  # 再次启动服务（原 L192-193）
            result = "e-executed"
        except StageRefused as exc:
            # 模拟中的拒绝异常形态；真实脚本落地时与本方案其余函数
            # 一致用 RuntimeError，子类先捕、父类后捕的顺序不变。
            error = exc
        except Exception as exc:  # noqa: BLE001
            # A8 P0-1：普通异常同样进入收尾，不静默、不绕过。
            error = exc
        # ---- 安全收尾：成功与失败路径都执行，不用 else、不用 return 绕过 ----
        # A9 P0-1：收尾前先把本 run 身份（run_id + fencing）写入，
        # 供 teardown_e() 每步前 fencing 复核用；teardown_e() 本身
        # 保持无参数签名（模拟 _safe_teardown() 同理）。
        teardown_run_id = expected["run_id"]
        teardown_fencing = fencing
        teardown_errors = teardown_e(d, db)  # 见下
        if teardown_errors and error is None:
            error = RuntimeError("E 安全收尾失败：%s"
                                 % ("；".join(teardown_errors),))
    finally:
        # ---- 统一资源清理：停续租线程（确认真正退出）→ 检查线程异常
        # → 释放前复核归属 → 释放锁（最后一步）----
        if renewer is not None and renewer_started:
            renewer_alive, renewer_error = stop_renewal(d, renewer)
        if renewer_error is not None and error is None:
            error = RuntimeError("续租线程异常：%r" % (renewer_error,))
        if lock_acquired:
            if renewer_alive:
                # A8 P0-3：续租线程仍存活——不得正常释放锁并报告成功；
                # 锁留待人工恢复；lock_left_unreleased 记入上报。
                lock_left_unreleased = True
                if error is None:
                    error = RuntimeError(
                        "续租线程未退出：锁未释放，须人工恢复"
                        "（失败即停止）")
            else:
                released = release_claim_lock(d, claim_lock)
                if not released:
                    # 锁已易主或不存在：释放未动别人的锁。只记录，不把
                    # 已定的执行结果改写——安全不变量（不删他人锁）本身
                    # 已成立。A9 改（GT 第七轮 P0-1）：该“只记录”仅适
                    # 用于收尾本身未失锁的释放失败；收尾期间已失锁时，
                    # teardown_e() 已按失锁分支拒绝（见上），不再走
                    # “E 已成功仍报告成功”的旧取舍（A8 第九节第 27 项
                    # 已由 GT 第七轮明确否决，A9 已改写）。
                    lock_release_failed = True
    if error is not None:
        raise error
    return result
```

**与 A7 的逐段差异**（对照 A7 方案第六节 `run_stage_e()` 参考实现与 A7 模拟 `run_stage_e()` L1342–L1351）：

| 段 | A7 | A8 |
|---|---|---|
| 资源获取位置 | `acquire_lock → _read_lock_fencing → start_renewal` 在外层 try 之前 | 三步全在外层 try 内（模拟 L1348–L1352），任一步失败都走统一 finally |
| 执行阶段出口 | 内层 try 内 `return "e-executed"` / `return "entered-but-not-executed"` | 不用 return；结果记入 `result` 变量（模拟 L1336–L1337、L1392/L1395） |
| 异常捕获 | `except StageRefused` 一种 | `except StageRefused`（模拟 L1396）+ `except Exception`（模拟 L1398），普通异常同样记入 `error` |
| 安全收尾 | 在 `else:` 里调 `_safe_teardown()`，成功路径 return 绕过 | 执行阶段之后无条件执行一次（模拟 L1402），不用 else |
| 收尾失败 | 成功路径收尾失败才抛收尾错误；失败路径收尾失败记清单不掩盖原异常 | 同一规则，但覆盖全部路径：`teardown_errors and error is None` 时以收尾失败拒绝（模拟 L1403–L1405），有原异常时保留原异常 |
| finally | 只停续租线程、释放锁 | 停续租线程并确认真正退出（模拟 L1410）、检查线程异常（模拟 L1412）、线程仍存活则不释放锁并标记 `lock_left_unreleased`（模拟 L1414–L1422）、否则释放锁并复核 fencing（模拟 L1424–L1430，释放失败只记 `lock_release_failed`、不改写执行结果） |
| 返回 | try 内 return | 按 `error` 决定抛原异常（模拟 L1431）或返回 `result`（模拟 L1433） |
| 水位调用点 | 旧 `WatermarkStore`（切换安排到 B 阶段） | 历史链优先：提供 `watermark_history` 时 `load()` 全链验证（模拟 L1358–L1359）、`advance()` 双链头核对（模拟 L1380–L1381）；未提供时沿用旧类 |

**与 A8 的逐段差异**（对照 A8 方案第六节 `run_stage_e()` 参考实现与 A8 模拟 `run_stage_e()` L1271–1433）：

| 段 | A8 | A9 |
|---|---|---|
| 安全收尾 | 三步循环调用，步与步之间无 fencing 复核（模拟 `_safe_teardown` L1255–1270） | 每步之前都做 fencing 复核（模拟 `_check_teardown_fencing` L1328）；复核失败即进入失锁收尾分支（模拟 `_teardown_lost_step` L1346） |
| 失锁后操作 | 收尾三步照常执行；锁已易主时只置 `lock_release_failed = True`（模拟 L1430），不改写执行结果 | 停实例（只按本进程 PID）仍可执行、恢复配置必须停、正式库对账只读执行但结论记不可信（`teardown_baseline_untrusted`）；失锁后以 `StageRefused`（须人工恢复）拒绝，即使 E 五步已成功 |
| 恢复配置 | 写操作前无 fencing 复核 | 写操作前再复核一次 fencing（模拟 `_restore_config` L1174，写前复核 L1188–1190）；写中途失锁即抛 `_TeardownLockLost`（模拟 L550）转入失锁分支 |
| 收尾身份 | 收尾调用时不传身份 | `run_stage_e()` 调收尾前写入本 run 身份（`_teardown_run_id` / `_teardown_fencing`，模拟 L1567–1568）；`_safe_teardown()` 保持无参数签名 |
| 互斥锁删除 | 过期回收直接 `os.unlink`（模拟 L1938）；释放先读核对再直接 `os.unlink`（模拟 L1972） | 唯一删除路径 `_mutex_unlink_if_identity()`（模拟 L2082）：flock 内重读核对 nonce/pid/at 与 inode，全部一致才删；过期回收（模拟 L2164）与正常释放（模拟 L2202）都走它；全文件 `os.unlink(self.mutex_path)` 只剩 1 处（模拟 L2122） |
| 水位推进 | `advance()` 无锚点可写预检 | 推进前先验锚点可写（模拟 L3390–3397），锚点不可写时拒绝且不产生半推进的历史记录 |
| T113 取舍 | E 已成功仍报告成功、仅记录 `lock_release_failed`（见 A8 第九节第 27 项） | 已由 GT 第七轮明确否决，A9 改写为失锁后拒绝/须人工恢复（见第九节第 27 项）；T102 断言同步改写（见修订版调查报告第一节（三）P0-1 末尾） |

**模拟行号对照**（`S23-stageA9/s23_stageA9_simulation.py`，以该文件为准；A8 行号见修订版调查报告第一节）：`_safe_teardown` L1365；`_check_teardown_fencing` L1328；`_teardown_lost_step` L1346；`_TeardownLockLost` L550；`_restore_config` L1174（写前 fencing 复核 L1188–1190）；`run_stage_e` L1427–1617；收尾身份写入 L1567–1568、收尾调用 L1569；水位历史链 load L1521、advance L1543；`_mutex_unlink_if_identity` L2082（全文件 `os.unlink(self.mutex_path)` 只剩 1 处，即本函数内 L2122）；`_mutex_acquire` L2134（身份核验删除调用 L2164）；`_mutex_release` L2187（身份核验删除调用 L2202）；`WatermarkHistory.load` L3341（`.bak` 交叉核对 L3355–3367）；`WatermarkHistory.advance` L3380（锚点可写预检 L3390–3397）；`MockScriptRun.__init__` 标志 `lock_left_unreleased` / `lock_release_failed` L1114–1115；互斥锁 nonce L2144、续租 nonce L2567。A8 对照：`_safe_teardown` L1255；`run_stage_e` L1271–1433；`result` / `error` 变量 L1336–L1337；外层 try L1345；取锁→读 fencing→启动续租 L1348–L1352；执行阶段内层 try L1355；水位历史链 load L1358–1359、advance L1380–L1381；`except StageRefused` L1396、`except Exception` L1398；无条件收尾 L1402；收尾失败处理 L1403–L1405；finally L1406；停续租线程 L1410；线程异常检查 L1412；线程仍存活处理 L1414–L1422；释放锁 L1424–L1430；按 error 抛异常 L1431、返回 result L1433。

**异常形态说明**：模拟用 `StageRefused`（模拟 L526，`FailStop` 子类）建模拒绝；本方案其余参考函数用 `RuntimeError`。两者在控制流上等价（先捕拒绝异常、后捕普通异常；收尾失败与原异常的保留规则相同）。真实脚本落地时二选一、全文统一，C 阶段静态检查核对（S31）。

INSTANCE = "DB18-S23-ISOLATION-20261201"  # 本次项目实例（与批准文本一致）

def verify_d_marker(d_marker, expected):
    """A5 P0-2：D 通过标记六项逐项核对——stage / result / marker /
    instance / run_id / baseline_sha256，任一不符即拒绝（A3 代码只查
    了 marker，A4 扩到四项，A5 再加 run_id 与基线摘要两项；基线摘要
    是 A4 加固方向②的落地）。
    expected 是期望上下文（由已验证签名的 E 审批组装，见 main()），不是模块
    常量。"""
    if not isinstance(d_marker, dict):
        raise RuntimeError("FAIL: D 通过标记无效，停止")
    if d_marker.get("stage") != "D":
        raise RuntimeError("FAIL: D 通过标记 stage 不是 D，停止")
    if d_marker.get("result") != "pass":
        raise RuntimeError("FAIL: D 通过标记 result 不是 pass，停止")
    if d_marker.get("marker") != expected["marker"]:
        raise RuntimeError("FAIL: D 通过标记 marker 与本次运行不一致，停止")
    if d_marker.get("instance") != expected["instance"]:
        raise RuntimeError("FAIL: D 通过标记 instance 与本次项目实例"
                           "不一致，停止")
    if d_marker.get("run_id") != expected["run_id"]:
        raise RuntimeError("FAIL: D 通过标记 run_id 与本次运行实例"
                           "不一致，停止")
    if d_marker.get("baseline_sha256") != expected["baseline_sha256"]:
        raise RuntimeError("FAIL: D 通过标记基线摘要与本次正式库基线"
                           "不一致，停止")

def verify_e_approval(e_approval, expected, trust):
    """A5 P0：E 审批签名凭证验证（A4 只查 JSON 字段的做法已废弃——
    改 JSON 就能冒充双批准）。--wal-restore 参数本身不是审批。
    分两步，顺序固定：
    1. 签名先行（verify_e_approval_signature，见下）：不依赖任何期望
    值，先验证两份签名及其内容完整性、时间、撤销、已用、实例常量；
    2. 绑定核对：instance / d_marker / run_id 与 expected 绑定一致。
    顺序保证：期望上下文由已验证签名的审批组装（见 main()），绑定核
    对才有意义；若先拿审批组装期望值再验签名，绑定核对就是拿审批跟
    自己比，是空的。缺失、过期、无效、重复使用或内容不匹配立即拒绝
    执行 WAL、备份、恢复及 integrity_check。凭证文件：d/"00-审批与基线"/
    "S23-E审批.json"，由凯哥 + GT 对 E 阶段的明确批准签发（签发属 E
    阶段批准动作，B/C 阶段只落地验证逻辑，不签发真实凭证）。
    签名方案：Ed25519（非对称；验证只需公钥，私钥永不上测试机）。
    真实脚本落地必须用受检库（cryptography 的 Ed25519），禁止把模拟
    的纯 Python 参考实现当作生产密码学用。HMAC 只作备选（对称，验证
    方须持密钥，防伪造边界只剩密钥库访问控制），本方案不采用。
    规范载荷：JSON sort_keys=True、分隔符 (",", ":")、ensure_ascii=False、
    UTF-8；签名绑定 stage / instance / d_marker / run_id / approval_id /
    approved_at / expires_at / approver 八项。"""
    verify_e_approval_signature(e_approval, trust)
    if e_approval.get("instance") != expected["instance"]:
        raise RuntimeError("FAIL: E 审批凭证绑定的实例与本次项目实例"
                           "不一致，停止")
    if e_approval.get("d_marker") != expected["marker"]:
        raise RuntimeError("FAIL: E 审批凭证绑定的 D 通过标记与本次运行"
                           "不一致，停止")
    if e_approval.get("run_id") != expected["run_id"]:
        raise RuntimeError("FAIL: E 审批凭证绑定的运行实例与本次运行"
                           "不一致，停止")

def verify_e_approval_signature(e_approval, trust):
    """签名先行核对（不依赖任何期望值）：结构、stage、approval_id、
    时间（解析、时区 +08:00、approved_at < expires_at、窗口内、水位）、
    未撤销、未用过、instance == INSTANCE 常量、两份 Ed25519 签名真实
    验证。任一不符即拒绝。main() 在组装期望上下文之前先调本函数；
    verify_e_approval() 首行复用本函数作纵深防御。"""
    if not isinstance(e_approval, dict):
        raise RuntimeError("FAIL: 无 E 审批凭证，拒绝执行 WAL/备份/恢复")
    if e_approval.get("stage") != "E":
        raise RuntimeError("FAIL: E 审批凭证 stage 不是 E，停止")
    approval_id = e_approval.get("approval_id")
    if not approval_id:
        raise RuntimeError("FAIL: E 审批凭证缺少 approval_id，停止")
    try:
        approved_at = datetime.fromisoformat(e_approval["approved_at"])
        expires_at = datetime.fromisoformat(e_approval["expires_at"])
    except Exception:
        raise RuntimeError("FAIL: E 审批凭证批准时间无法解析，停止")
    for label, moment in (("approved_at", approved_at),
                          ("expires_at", expires_at)):
        if moment.tzinfo is None:
            raise RuntimeError("FAIL: E 审批凭证 %s 缺少时区，停止" % label)
        if moment.utcoffset() != timedelta(hours=8):
            raise RuntimeError("FAIL: E 审批凭证 %s 时区不是 CST，停止"
                               % label)
    if approved_at >= expires_at:
        raise RuntimeError("FAIL: E 审批凭证批准时间无效，停止")
    now = datetime.now(timezone(timedelta(hours=8)))  # CST
    if now < approved_at or now >= expires_at:
        raise RuntimeError("FAIL: E 审批凭证不在有效窗口内（过期或未生效）")
    if trust["watermark"] is not None and now < trust["watermark"]:
        raise RuntimeError("FAIL: 当前时间早于时间水位（疑似时钟回拨）")
    if approval_id in trust["revoked_ids"]:
        raise RuntimeError("FAIL: E 审批凭证已被撤销，停止")
    if approval_id in trust["consumed_ids"]:
        raise RuntimeError("FAIL: E 审批凭证已被使用过，不可重复使用，停止")
    if e_approval.get("instance") != INSTANCE:
        raise RuntimeError("FAIL: E 审批凭证绑定的实例与批准文本不一致")
    signatures = e_approval.get("signatures")
    if not isinstance(signatures, dict):
        raise RuntimeError("FAIL: E 审批凭证缺少签名证据（改 JSON 字段"
                           "不能冒充批准），停止")
    for approver in ("凯哥", "GT"):
        sig_hex = signatures.get(approver)
        if not sig_hex:
            raise RuntimeError("FAIL: E 审批凭证缺少%s的签名，停止"
                               % approver)
        public_key = trust["public_keys"].get(approver)
        if public_key is None:
            raise RuntimeError("FAIL: 审批公钥基线缺少%s的公钥，停止"
                               % approver)
        canonical = approval_canonical(
            e_approval["stage"], e_approval["instance"],
            e_approval["d_marker"], e_approval["run_id"], approval_id,
            e_approval["approved_at"], e_approval["expires_at"], approver)
        try:
            public_key.verify(bytes.fromhex(sig_hex), canonical)
        except Exception:
            raise RuntimeError("FAIL: E 审批凭证%s的签名验证失败，停止"
                               % approver)

def approval_canonical(stage, instance, d_marker, run_id, approval_id,
                       approved_at, expires_at, approver):
    """待签名的规范载荷：固定键序 + 紧凑分隔 + UTF-8。"""
    payload = {"stage": stage, "instance": instance,
               "d_marker": d_marker, "run_id": run_id,
               "approval_id": approval_id,
               "approved_at": approved_at, "expires_at": expires_at,
               "approver": approver}
    return json.dumps(payload, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False).encode("utf-8")

def verify_sample_binding(d, marker, expected):
    """A5 P0-2 样本绑定：用 D 的 marker 重读恢复库样本行（建模快照
    L187 sample_rows(v, marker)），与 D 证据里的期望样本行比对（建模
    快照 L190 actual==expected）。恢复库或证据文件缺失、行缺失、行内
    容不符，任一情形即拒绝。"""
    restored = d / "04-备份与恢复" / "S23恢复验证.db"
    evidence = d / "05-完整性验证" / "S23恢复结果.json"
    if not restored.exists() or not evidence.exists():
        raise RuntimeError("FAIL: 恢复库或 D 证据缺失，样本绑定无法核对")
    expected_rows = json.loads(evidence.read_text(encoding="utf-8"))[
        "expected_sample"]
    with closing(sqlite3.connect(restored.as_uri() + "?mode=ro&immutable=1",
                                 uri=True)) as v:
        actual = sample_rows(v, marker)
    if actual != expected_rows or not all(actual):
        raise RuntimeError("FAIL: 恢复库样本行与 D 证据不符，停止")

def load_d_pass_marker(d):
    """读 D 通过标记文件并解析为 dict；文件缺失返回 None（由
    verify_d_marker 拒绝，不在此处默认通过）；解析失败即拒绝。"""
    path = d / "00-审批与基线" / "S23认证通过.json"
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))

def expected_from_approval(e_approval, baseline):
    """E 进程的期望上下文由已验证签名的 E 审批组装（instance / marker /
    run_id 全取审批里的签发值；instance 另与批准文本的项目实例常量
    INSTANCE 比对；baseline 是 E 运行时重算的正式库基线摘要），不是
    由 D 标记文件拼出来——D 标记文件是被核对的对象，签过名的审批才
    是独立的锚；若期望值取自 D 文件本身，核对就是拿文件跟自己比，
    是空的。调用前须先过 verify_e_approval_signature() 的签名先行核对
    （main() 里的顺序是：读审批 → 验签 → 组装期望上下文 → 进
    run_stage_e()；验签失败即拒绝，不组装期望上下文）。"""
    if e_approval.get("instance") != INSTANCE:
        raise RuntimeError("FAIL: E 审批绑定的实例与批准文本不一致，停止")
    return {"instance": e_approval["instance"],
            "marker": e_approval["d_marker"],
            "run_id": e_approval["run_id"],
            "baseline_sha256": baseline}

def load_e_approval(d):
    """从批准目录读 E 审批凭证文件并解析为 dict；文件缺失返回 None
    （由 verify_e_approval 拒绝，不在此处默认通过）。"""
    path = d / "00-审批与基线" / "S23-E审批.json"
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))

def load_approval_trust(d, protected_dir, expected_digest):
    """读 E 审批验证所需的信任材料（只从基线文件取，绝不从凭证文件
    本身取公钥）。A6 P0-1 改：公钥加载后先验证指纹，指纹来自独立受
    保护基线（protected_dir），不在可写项目目录里；指纹不符即拒绝，
    不返回半可信对象。
    - public_keys：d/"00-审批与基线"/"S23-审批公钥.json"；
    - fingerprints：protected_dir/"S23-审批公钥指纹.json"（规范字节；
      文件本身的 SHA-256 须等于部署登记摘要 expected_digest）；
    - revoked_ids：d/"00-审批与基线"/"S23-E审批撤销.json"（哈希链，
      见下）；
    - consumed_ids：磁盘认领记录（见 claim_approval，不再以内存 set
      为准）；
    - watermark：d/"00-审批与基线"/"S23-时间水位.json"（哈希链，见下）；
    - watermark_history：A8 P1-1 新增——提供时 run_stage_e() 优先用
      水位历史链（load 全链验证 + advance 双链头核对），不提供时沿用
      旧 WatermarkStore；历史文件与锚点文件的路径与 Owner/ACL 见
      第十节第 7 项。
    任一基线文件缺失或解析失败即拒绝，不默认通过。"""
    trusted = load_trusted_fingerprints(protected_dir, expected_digest)
    base = d / "00-审批与基线"
    public_keys = {
        name: Ed25519PublicKey.from_public_bytes(bytes.fromhex(hex_key))
        for name, hex_key in json.loads(
            (base / "S23-审批公钥.json").read_text(
                encoding="utf-8")).items()}
    trust = {
        "public_keys": public_keys,
        "fingerprints": trusted["fingerprints"],
        "fingerprint_baseline_digest": trusted["baseline_digest"],
        "revoked_ids": load_revocation_log(
            base / "S23-E审批撤销.json", public_keys,
            trusted_revocation_head(d)),
        "consumed_ids": set(),  # 仅作单进程内补充；授权判断读磁盘认领记录
        "watermark": load_watermark(base / "S23-时间水位.json"),
        "watermark_history": load_watermark_history(d, protected_dir),
    }
    verify_trust_root(trust)  # A6 P0-1：指纹先行，不符即拒绝
    return trust

def load_trusted_fingerprints(protected_dir, expected_digest):
    """A6 P0-1：从独立受保护基线加载公钥指纹。
    1. 读指纹文件原始字节，算 SHA-256，与部署登记摘要比对；不符即
       拒绝（指纹文件被换、被改都拦住；摘要本身不在可写目录里——GT
       原话：“不能把公钥文件与它自己的 SHA-256 清单放在同一个可写
       目录，就认为完成了防篡改。”）。
    2. 解析 {approver: fingerprint_hex}；每项须为 64 位小写 hex。
    3. 两把指纹缺一不可，否则拒绝。"""
    path = protected_dir / "S23-审批公钥指纹.json"
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected_digest:
        raise RuntimeError("FAIL: 公钥指纹基线完整性不符，停止")
    fingerprints = json.loads(raw.decode("utf-8"))
    for approver in ("凯哥", "GT"):
        fp = fingerprints.get(approver)
        if (not isinstance(fp, str) or len(fp) != 64
                or fp != fp.lower()
                or any(c not in "0123456789abcdef" for c in fp)):
            raise RuntimeError("FAIL: 公钥指纹缺失或格式错误：%s，停止"
                               % approver)
    return {"fingerprints": fingerprints,
            "baseline_digest": expected_digest}

def verify_trust_root(trust):
    """A6 P0-1：在任何签名验证之前调用。指纹未登记即拒绝；每把公钥
    SHA-256 须等于登记指纹；指纹集合规范摘要须等于加载时登记的基线
    摘要。"""
    fingerprints = trust.get("fingerprints")
    if not fingerprints:
        raise RuntimeError("FAIL: 公钥指纹未登记，拒绝执行 E")
    for approver, public_key in trust["public_keys"].items():
        expected_fp = fingerprints.get(approver)
        if expected_fp is None:
            raise RuntimeError("FAIL: 公钥指纹缺失：%s，停止" % approver)
        actual_fp = hashlib.sha256(
            public_key.public_bytes_raw()).hexdigest()
        if actual_fp != expected_fp:
            raise RuntimeError("FAIL: 公钥指纹不符：%s 的公钥与登记指纹"
                               "不一致，公钥可能已被替换，停止" % approver)
    canonical = json.dumps(fingerprints, sort_keys=True,
                           separators=(",", ":"), ensure_ascii=False)
    if hashlib.sha256(canonical.encode("utf-8")).hexdigest() != (
            trust.get("fingerprint_baseline_digest")):
        raise RuntimeError("FAIL: 公钥指纹集合摘要不符，停止")

# A6 P0-2：save_trust() 的普通 write_text 已废弃——已用记录改走
# 磁盘原子认领（claim_approval），水位改走哈希链原子写
# （advance_watermark）。两者只在 run_stage_e() 的锁内调用。
# 公钥基线与撤销清单不在此处写（改动须走新基线记录）。

def acquire_claim_lock(d, run_id, lease_seconds=120):
    """A7 P0-2（GT 第五轮）：独占锁文件 claim.lock 以 O_EXCL 创建，内容含
    owner_pid / run_id / acquired_at / lease_expires / fencing；租约
    120 秒；fencing 为单调递增整数（新锁无旧值从 1 起，接管时旧值 + 1）。
    锁状态四分：live（租约未过期）后来者立即拒绝；expired-live（租约
    过期但持有进程仍存活）任何人不得打破；expired-dead（租约过期且持
    有进程已死亡）可经接管程序（见 _takeover_lock）打破；empty-stale
    （0 字节残留超 10 秒）可打破。A6 缺口（已核实）：旧实现过期判断
    只看 lease_expires、不查持锁进程是否存活，且过期删除是“读状态→
    os.unlink”两步、存在 TOCTOU 竞态。存活核对只走平台适配器
    _platform_alive()（A8 P1-2，见下），不再直接调 os.kill。锁时序用
    真实墙钟。"""
    ...  # 见模拟 DiskClaimStore.acquire_lock（A8 L2009）

def _platform_alive(pid):
    """A8 P1-2（GT 第六轮）：平台存活判定适配器，全文件唯一的进程探活
    调用点（模拟 L1883；_holder_alive L1876 只委托本函数，不直接碰
    进程 API；全文件 os.kill 仅剩 1 处，即本函数内的 os.kill(pid, 0)
    L1895）。Linux 实现：os.kill(pid, 0)，进程不存在报
    ProcessLookupError 即死亡，无权发信号报 PermissionError 即存活，
    pid 非法即死亡。Windows 真实脚本：把本函数体换成 OpenProcess
    句柄核对（见本节新增小节“Windows 正式环境锁机制设计”），其余
    代码只调本函数。T122 核对：全文件生产代码中 os.kill 只出现 1 次，
    且在 _platform_alive 内。"""
    ...  # 见模拟 DiskClaimStore._platform_alive（A8 L1883）

def _mutex_unlink_if_identity(expected_nonce, expected_pid, expected_at):
    """A9 P0-2（GT 第七轮新增）：互斥锁身份核验删除——互斥锁唯一删除
    路径。打开互斥锁文件 → flock(LOCK_EX) 独占 → fstat 核对 inode
    与 os.stat(path) 的 inode 一致（文件仍挂在该路径下）→ 重读文件
    内容核对 nonce/pid/at 与期望身份逐项一致 → 全部一致才在持 flock
    期间 os.unlink → 返回 True；任一不符返回 False，不动文件。
    flock 用 fcntl（Linux 模拟环境，Python 3.12.3）；Windows 真实
    脚本须把本函数换成命名互斥锁 + OpenProcess 落地，Linux 模拟结
    果不能冒充 Windows 实际验收。边界：该机制只约束协作进程（同一
    份代码的实例）；非协作进程直接 unlink 仍可破坏，部署上靠目录
    ACL（DB-18 权限方案）兜底，不得夸大。模拟对应
    DiskClaimStore._mutex_unlink_if_identity（A9 L2082；全文件
    os.unlink(self.mutex_path) 只剩 1 处，即本函数内 L2122）。"""

def _mutex_acquire(timeout=5.0):
    """A8 P0-4（GT 第六轮）：取得续租/接管共用的原子互斥锁——互斥锁
    文件 claim.lock.mutex（模拟 MUTEX_NAME L1848）用 O_EXCL 创建，
    创建本身是原子操作；文件内容含 owner_pid 与随机 nonce（令牌）。
    持有者已死且文件超 MUTEX_STALE_SECONDS（10 秒，模拟 L1849）未变
    时，删掉重建（崩溃恢复）；否则自旋等待至超时即拒绝，不无限等。
    超时报 StageRefused（真实脚本落地用 RuntimeError，见 run_stage_e
    末尾的异常形态说明）。临界区只含读锁→核对→写临时文件→
    os.replace→重读核对等文件操作，持有时间短，5 秒超时足够。
    A9 改（GT 第七轮 P0-2）：过期回收不再直接 os.unlink，改走
    _mutex_unlink_if_identity()（身份核验删除调用在模拟 L2164；
    返回 False 即重读再判，不按旧读数删）。A8 缺口（已核实）：旧
    实现 stale 且持有者死亡时直接 os.unlink（A8 L1938），删除前无
    身份核对。"""
    ...  # 见模拟 DiskClaimStore._mutex_acquire（A9 L2134）

def _mutex_release(token):
    """A8 P0-4：释放互斥锁——仅当文件内容 nonce 与 owner_pid 与我一致
    才删；不符即别人的锁，不动。返回是否真正释放。A9 改（GT 第七轮
    P0-2）：改走 _mutex_unlink_if_identity()（身份核验删除调用在模
    拟 L2202；返回 False 即如实上报、锁留待人工恢复）。A8 缺口（已
    核实）：旧实现先读核对再直接 os.unlink（A8 L1972），核对依据的
    是旧读数，读与删之间不是原子操作。"""
    ...  # 见模拟 DiskClaimStore._mutex_release（A9 L2187）

def release_claim_lock(d, claim_lock):
    """A7 P0-2（GT 第五轮）：仅锁的持有者可释放——释放前同时核对
    owner_pid == 本进程、run_id 一致、fencing 一致（传入时）；任一
    不符即不动（不删别人的锁）。删除前用 open+fstat 与 os.stat 比对
    inode，防止读到删之间锁已被接管换新。A6 缺口（已核实）：修正方案
    声称“仅锁的持有者（owner_pid 与 run_id 一致）可释放”，但模拟
    release_lock 只核对 run_id、不核对 owner_pid——代码与注释不一
    致，A7 修齐。A8 补充：run_stage_e() 的 finally 里释放失败只记
    lock_release_failed、不改写执行结果（见上 run_stage_e 与第九节
    第 27 项）。"""
    ...  # 见模拟 DiskClaimStore.release_lock（A8 L2246）

def claim_approval(d, approval_id, run_id, instance):
    """A6 P0-2：锁内原子认领——核对锁归属 → 锁内重读认领记录
    （fresh read）→ 原子写认领记录（临时文件 + fsync + os.replace）
    → 锁内更新已用镜像。认领写入失败即停止，不带未记录的已用状态
    执行 E。授权判断只读 claims/<approval_id>.json，不读镜像。"""
    ...  # 见模拟 DiskClaimStore.claim_approval（A8 L2434）

def advance_watermark(d, now):
    """A6 P1-2：水位前进（哈希链原子写）——只进不退；先备份旧记录
    再原子写入新记录；写失败即拒绝。A7 保留本函数作回归对照
    （T81–T84）；A8 起 run_stage_e() 内优先调
    advance_watermark_history()（见下），未接历史链时才调本函数。"""
    ...  # 见模拟 WatermarkStore.advance

def load_watermark(path):
    """A6 P1-2：水位加载 fail-closed——缺失、解析失败、链哈希不符
    一律拒绝（须双批准重建基线，不猜旧值）。A7 保留本函数作回归对照
    （T81–T84）；A8 起 run_stage_e() 内优先调 load_watermark_history()
    （见下），未接历史链时才调本函数。"""
    ...  # 见模拟 WatermarkStore.load

def advance_watermark_history(d, now):
    """A7 P1（GT 第五轮）：时间水位追加式历史链前进——只进不退；
    先刷新 .bak（当前完整历史的副本），再依次追加历史行与锚点行；
    每行 seq 连续、value 严格递增、哈希链逐条链接；写失败即拒绝，
    不留半条记录。历史文件与锚点文件分别位于工作目录与独立受保护
    目录（见下）。A8 改（GT 第六轮 P1-1）：本函数在 run_stage_e()
    内真实调用（模拟 L1380–L1381），不再是“B 阶段落地时切换”的
    待办；真实脚本的调用点切换仍是 B 阶段落地步骤，须 C 阶段静态
    检查核对（S30 已修订）。A9 改（GT 第七轮 P1-1）：推进前先验锚
    点可写（只追加打开、不建文件、不写内容），锚点不可写时拒绝且不
    产生半推进的历史记录（fail-closed；模拟 L3390–3397）。预检只能
    关闭“锚点确定不可写”这一确定情形，预检通过后锚点写盘仍可能失败
    （竞态），彼时仍按旧规则 fail-closed（下次加载即拒绝），不是
    TOCTOU 证明。"""
    ...  # 见模拟 WatermarkHistory.advance（A9 L3380）

def load_watermark_history(d, protected_dir):
    """A7 P1：水位历史链加载 fail-closed——历史链逐条重算、锚点链
    逐条重算、两头 seq/head_hash/value_iso 逐项一致；任一不符即拒绝
    （须双批准重建基线，不猜旧值）。A8 改（GT 第六轮 P1-1）：新增
    .bak 交叉核对（模拟 load() L3113）：.bak 是上一次推进前的历史
    副本，其链头正常比当前链头恰好老一个 seq；若 .bak 链头比当前链头
    还新，说明历史与锚点被同时回滚到了更早的一致状态（两头核对已
    通过），拒绝，不静默接受回滚。残留限制：回滚目标恰好等于 .bak
    状态时本检查不触发，须靠锚点目录 ACL 兜底（见第九节第 28 项）。
    A8 改：本函数在 run_stage_e() 内真实调用（模拟 L1358–L1359）。
    A9 改（GT 第七轮 P1-1）：.bak 三重回滚边界已在方案中写明精确条
    件——回滚目标状态 == .bak 保存的状态时，历史、锚点、.bak 三者链
    头 seq 与哈希全部一致，交叉核对无任何可据以拒绝的差异，按设计
    无法检出，防护责任在锚点目录 ACL（C 阶段 S37 五项核实）；哈希链
    是防篡改证据，不是防篡改证明，全文不得把哈希链描述成绝对防回滚。
    A9 模拟 load() 在 L3341（.bak 交叉核对 L3355–3367）。"""
    ...  # 见模拟 WatermarkHistory.load（A9 L3341）

def recover_watermark_history(d, protected_dir):
    """A7 P1：水位历史链恢复——先清残留 .tmp；load() 通过即无事；
    load() 失败时 .bak 须自身链完整且链头与锚点一致才原子恢复，
    否则拒绝回滚（过期 .bak 不得冒充当前水位）。A8 补充：.bak 交叉
    核对加入 load() 后，恢复路径的 .bak 仍须过同一核对；同时回滚到
    .bak 状态本身的情形仍靠锚点目录 ACL 兜底（见第九节第 28 项）。"""
    ...  # 见模拟 WatermarkHistory.recover（A8 L3181）

def renew_lease(d, run_id, fencing=None):
    """A8 P0-4（GT 第六轮重构，模拟 L2311）：续租——与接管共用同一互
    斥锁。顺序固定：屏障会合（测试用，见下）→ 取互斥锁 → 读锁核对
    owner（run_id 与 owner_pid 不符即拒绝）→ 写临时文件 → 测试钩子
    _renew_write_hook（仅测试用，模拟续租线程卡在文件写入阶段）→
    os.replace 原子落盘 → 重读核对 renew_nonce + fencing + owner /
    run_id（任一不符即本次续租作废、立即停止，绝不覆盖他人的锁）。
    写盘 OSError 仍按旧契约报 StageRefused（真实脚本落地用
    RuntimeError）。续租前后都验证 fencing：替换前核对 owner/fencing，
    替换后重读核对 renew_nonce + fencing + owner。A7 缺口（已核实）：
    旧 renew_lease 读旧锁、核对、写临时文件、os.replace、重读核对，
    与接管的 os.replace 之间无共享互斥机制，写后检查不能替代写前
    原子所有权保护。"""
    ...  # 见模拟 DiskClaimStore.renew_lease（A8 L2311）

def start_renewal(d, run_id, fencing):
    """A8 改（GT 第六轮 P0-2/P0-3）：启动租约续租线程——持有锁期间每
    interval 调用一次 renew_lease()；interval 未给时用 store
    .renew_interval（测试可调小，模拟 DiskClaimStore.renew_interval
    属性 L1862），再未给时用 LEASE_SECONDS//3（模拟
    RENEW_INTERVAL_DIVISOR = 3，L1846）。续租失败即记错停表，由主
    流程在下一 fencing 复核点发现并停止。daemon 线程，须由持有者在
    释放锁前显式 stop_renewal()。每次成功续租记 renew_count + 1
    （供测试断言续租真实发生）。"""
    ...  # 见模拟 DiskClaimStore.start_renewal（A8 L2372）

def stop_renewal(d, renewer):
    """A8 P0-3（GT 第六轮重构，模拟 L2384）：停止续租线程——置停表位
    并等待线程真正退出（join 超时 STOP_TIMEOUT = 10 秒，模拟 L1850；
    测试可调小）；返回 (alive, error)：alive 为 True 表示 join 超时
    后线程仍存活（调用方不得正常释放锁并报告成功）；error 为续租线程
    内捕获的异常（StageRefused 或其他如磁盘 OSError），主线程须检查
    上报；renewer 为 None 时返回 (False, None)。A7 缺口（已核实）：
    旧实现只有 renewer.join(timeout=10)，无 is_alive() 检查、无
    renewer.error 检查，超时返回仍执行 release_lock。"""
    ...  # 见模拟 DiskClaimStore.stop_renewal（A8 L2384）

def assert_fencing(d, run_id, fencing):
    """A7 P0-1/P0-2：E 操作每步前复核——锁文件当前内容须仍是本运行
    的 fencing（owner_pid / run_id / fencing 一致），且租约未过期；
    任一不符即本运行已失锁，立即停止——旧进程不能在失去锁后继续
    执行 E。"""
    ...  # 见模拟 DiskClaimStore._assert_fencing（A8 L2286）

def teardown_e(d, db):
    """A7 P0-1：E 安全收尾——停实例 → 恢复配置 → 正式库前后对账；
    每步失败记入清单、不中断其余步骤、不掩盖原异常；返回失败清单。
    A8 改（GT 第六轮 P0-1）：成功路径与失败路径都执行（见上
    run_stage_e 的无条件收尾 L1402，不再是内层 try/except/else）。
    A9 改（GT 第七轮 P0-1）：每步之前都做 fencing 复核（重读锁文件，
    核对 run_id + fencing 与本 run 一致、租约未过期）；复核失败即进
    入失锁收尾分支：停实例（只按本进程 PID）仍可执行、恢复配置必须
    停、正式库对账只读执行但结论记不可信；失锁后收尾失败清单非空，
    run_stage_e() 据此以 StageRefused（须人工恢复）拒绝。恢复配置
    写操作前再复核一次 fencing，写中途失锁即转入失锁分支。模拟对应
    MockScriptRun._safe_teardown（A9 L1365；复核 L1328；失锁分支
    L1346；恢复配置写前复核 L1188–1190）。"""
    ...  # 见模拟 MockScriptRun._safe_teardown（A8 L1255）

def _takeover_lock(d, run_id):
    """A8 P0-4（GT 第六轮重构，模拟 L2154）：接管过期死锁——与续租共
    用同一互斥锁。顺序固定：屏障会合（测试用）→ 取互斥锁 → 互斥锁内
    清理陈旧意向（内部版，不重入）→ O_EXCL 建意向 → 二次确认摘要与
    状态（锁内容须仍是接管前读到的那一份）→ 写临时文件 → os.replace
    原子换锁 → 写后重读核对 → finally 释放互斥锁 + 身份核对后删意向
    （只删本进程创建的那一份：重读意向、指纹须与本进程建意向时的
    own_fp 一致，否则不动）。新 fencing = 旧值 + 1。陈旧意向文件
    （超 30 秒或 owner 已死亡；解析失败的超 5 秒未变）可清理。
    A7 缺口（已核实）：旧接管的意向清理是读后直接 unlink，读删之间
    无身份核对；续租与接管之间无共享互斥机制。"""
    ...  # 见模拟 DiskClaimStore._takeover_lock（A8 L2154）

def _cleanup_stale_intent(d):
    """A8 P1-1（GT 第六轮重构）：清理崩溃遗留的接管意向文件。公开版
    （模拟 L2142）：取互斥锁后调内部版；取锁失败即返回（不清理、不
    报错——清理是尽力而为的善后，不是门禁）。内部版（模拟 L2092）：
    读意向 → 判陈旧（A7 规则原样保留：超 30 秒或 owner 死亡为陈旧，
    解析失败残留须超 5 秒未变；见 _intent_is_stale L2073）→ 测试钩子
    _intent_cleanup_hook（仅测试用）→ 删前重读核对指纹（owner_pid /
    run_id / at / old_digest 四项，见 _intent_fingerprint L2057；不符
    即已有他人新建，放弃）→ 改名到唯一垃圾名再删垃圾名，绝不直接
    unlink 意向路径本身。A7 缺口（已核实）：旧实现读意向、判陈旧后
    直接 os.unlink(intent_path)，读删之间无身份核对，会删掉他人新建
    的意向。"""
    ...  # 见模拟 DiskClaimStore._cleanup_stale_intent（A8 L2142）/
    ...  # _cleanup_stale_intent_locked（A8 L2092）

def load_revocation_log(path, public_keys, expected_head_hash):
    """A6 P1-1：撤销日志加载——逐条核对 prev_hash、双人 revoked_by、
    双签名、entry_hash 重算、链头哈希；任一不符即拒绝。"""
    ...  # 见模拟 verify_revocation_log

def save_d_pass_marker(d, marker, run_id, baseline):
    """A5 P0-3：写 D 通过标记。只在全部清理与对账成功之后由 main()
    调用（见下）。临时文件 + 原子改名（os.replace），写一半崩溃也不
    留有效标记；标记文件已存在时拒绝覆盖（防旧标记被悄悄替换）。
    baseline 是本次运行的正式库基线摘要（finally 里 source_state()
    算出的 end 的 digest）。"""
    target = d / "00-审批与基线" / "S23认证通过.json"
    if target.exists():
        raise RuntimeError("FAIL: D 通过标记已存在，拒绝覆盖，停止")
    obj = {"stage": "D", "result": "pass", "marker": marker,
           "instance": INSTANCE, "date": datetime.now(
               timezone(timedelta(hours=8))).date().isoformat(),
           "run_id": run_id, "baseline_sha256": baseline}
    tmp = target.with_suffix(".json.tmp")
    with tmp.open("x", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    os.replace(tmp, target)

def main():
    args = argparse.ArgumentParser()
    args.add_argument("--auth-only", action="store_true")
    args.add_argument("--wal-restore", action="store_true")
    ns = args.parse_args()
    if ns.auth_only == ns.wal_restore:
        # 两 flag 互斥且必填：无 flag 或双 flag 均拒绝运行，
        # 不设默认全链条。
        raise SystemExit("须显式指定 --auth-only 或 --wal-restore 二者之一")
    MODE = "auth-only" if ns.auth_only else "wal-restore"
    # A6 P0-1：PROTECTED_DIR（独立受保护基线目录）与 EXPECTED_DIGEST
    # （部署登记摘要）由部署时凯哥 + GT 双人确认后提供，不在可写项目
    # 目录里；传递链路见第十节第 4 项。
    ...
    pair=None
    try:
        if MODE == "auth-only":
            # A6 P1-3：run_id 只在 D 分支生成一次（此前在分支前生成，
            # E 模式也生成一个无人用的新值，与注释不一致，现已修正）。
            run_id = "S23-RUN-" + uuid.uuid4().hex
            config.write_text(...)
            pair=start()
            ...  # 插入隔离样本行（L153-159 不变；marker 由本次 D 运行一次生成）
            login_body, login_headers = request("POST","/api/login",...)
            session_cookie = extract_session_cookie(login_headers)
            overview_body, _ov = request("GET","/api/overview",
                                         token=session_cookie)
            print("LIVE OVERVIEW",overview_body,flush=True)
            print("ISOLATED SAMPLE",marker,"company count",count,flush=True)
            # --auth-only：校验通过后即正常退出。A5 P0-3 修正顺序：D 通过
            # 标记不在 try 内写——finally 任一步失败，标记写不到（见本节
            # “D 通过标记写入顺序”）。本分支内无任何 E 调用点（互斥分支
            # 隔离，见要点）。
            clear_session(session_cookie)
        else:
            # --wal-restore：E 模式不跑前段（不起实例、不登录、不插入
            # 样本行、不生成新 marker）。只从文件加载 D 标记、读入 E 审
            # 批与信任材料；先验信任根、再验签（verify_e_approval_signature
            # 不依赖任何期望值；失败即拒绝，不组装期望上下文），再由已验证
            # 签名的审批组装期望上下文（见本节“跨阶段绑定与传递机制”
            # 第 4 点：文件是被核对的对象，签名审批才是独立的锚），
            # 最后进 run_stage_e()（函数首行再自检一遍，纵深防御）。
            d_marker = load_d_pass_marker(d)
            if d_marker is None:
                raise SystemExit("FAIL: 无 D 通过标记，拒绝执行 E")
            e_approval = load_e_approval(d)
            # A6 P0-1：先验信任根（load_approval_trust 内验证指纹，
            # 不符即拒绝），再验签；顺序不可颠倒。
            trust = load_approval_trust(d, PROTECTED_DIR,
                                        EXPECTED_DIGEST)  # 见下
            verify_e_approval_signature(e_approval, trust)  # 再验签
            baseline = hashlib.sha256(
                json.dumps(source_state(), sort_keys=True
                           ).encode("utf-8")).hexdigest()
            expected = expected_from_approval(e_approval, baseline)
            run_stage_e(MODE, d, db, d_marker["marker"], expected,
                        e_approval, trust)
    finally:
        if pair:
            stop(pair)
        config.write_bytes(original)
        end=source_state()
        save(d/"00-审批与基线"/"S23实际正式库后.json",end)
        assert source==end,"Formal database or sidecar changed"
        print("FORMAL BASELINE MATCH",end,flush=True)
    # A5 P0-3：全部清理与对账成功之后，才写 D 通过标记。
    # finally 抛错则执行不到这里；写标记用临时文件 + 原子改名，
    # 已存在标记拒绝覆盖。
    if MODE == "auth-only":
        baseline = hashlib.sha256(
            json.dumps(end, sort_keys=True).encode("utf-8")).hexdigest()
        save_d_pass_marker(d, marker, run_id, baseline)  # 见上
        print("S23 AUTH PASS; no WAL/backup/restore executed", flush=True)
        return 0
    print("S23 CORE PASS; no production release authorized",flush=True)
```

### 跨阶段绑定与传递机制（A5 P0-2 新增）

**核实（MUSE 对照快照与 A4 方案，GT 的主张属实）**：快照 `run_s23_once.py` L15 `import uuid`、L151 `marker="S23-"+uuid.uuid4().hex`，每次运行生成新随机标记；该 marker 是隔离样本行的唯一键（L157–159 写入测试库，L187 从恢复库重读比对，L190 断言 `actual==expected`）。A4 要求 E 拿“当前 marker”与 D 保存的 marker 比较，但 E 作为独立进程重跑 `main()` 会走到 L151 再生成一个新 marker，两值必然不同，验证必然失败。A4 模拟从未建模过两进程（T23/T31 都是同一 MockScriptRun 对象内直接调 `run_stage_e()`），所以冲突在 A4 没暴露。

**机制（不能简单删除 marker 比对——删掉它，E 可以对任意一个恢复库“验证通过”，隔离证明就作废了）**：

1. **marker 只在 D 生成一次**：D 运行按快照 L151 生成样本 marker（uuid），写入测试库样本行，随 D 通过标记文件持久化。E 进程只从 D 标记文件加载 marker，永不为验证生成自己的 marker；E 模式不跑前段（不起实例、不登录、不插入样本行），也就走不到 L151。
2. **运行实例标识 run_id**：一次 D/E 配对的唯一标识（D 运行生成一次，格式 `S23-RUN-<uuid hex>`），写进 D 标记文件，并绑进 E 审批签名载荷（见 `verify_e_approval()` 的八项绑定）。E 三方核对：D 标记文件的 run_id == E 审批的 run_id == 期望上下文的 run_id，任一不符即拒绝。marker 与 run_id 是两个不同的标识：marker 是隔离样本行的键，run_id 是本次 D/E 配对的标识。
3. **样本绑定**：E 用从 D 文件加载的 marker 重读恢复库样本行（`verify_sample_binding()`，建模快照 L187/L190），与 D 证据 `05-完整性验证/S23恢复结果.json` 里的期望样本行比对；恢复库被换、样本被掉包时，D 标记与 E 审批都可能是真的，但样本绑定仍会拦住。
4. **期望上下文的来源（防循环核对）**：E 进程的期望上下文由**已验证签名的 E 审批**组装（`expected_from_approval()`：instance / marker / run_id 全取审批里的签发值；instance 另与批准文本的项目实例常量 INSTANCE 比对；基线摘要由 E 运行时重算正式库基线得出），**不是由 D 标记文件拼出来**——D 标记文件是被核对的对象，签过名的审批才是独立的锚；若期望值取自 D 文件本身，核对就是拿文件跟自己比，是空的。顺序固定：main() 先调 `verify_e_approval_signature()` 验签（不依赖任何期望值），验签通过后再组装期望上下文；`run_stage_e()` 首行再自检一遍，纵深防御。
5. **基线摘要绑定**：D 标记文件内追加 `baseline_sha256`（D 运行时正式库基线摘要，A4 加固方向②落地）；E 运行时重算正式库基线并比对，正式库在 D 与 E 之间被动过即拒绝；复制到其他运行或实例的标记因基线摘要不符而失效。

**证明**：模拟 T50（两次独立进程完整衔接：两个不同的 MockScriptRun 对象，只靠磁盘快照 JSON 字符串传递）、T51（E 自生成新 marker：拒绝——复现 GT 指出的逻辑冲突）、T52（D 标记文件途中被改：marker、基线摘要两种子情形均拒绝）、T53（恢复库样本被换：样本行缺失、内容不符两种子情形均拒绝）、T54（运行实例不一致：拒绝）。

### D 通过标记写入顺序（A5 P0-3 新增）

**核实（MUSE 对照 A4 修正方案，GT 的主张属实）**：A4 参考实现 L330–334 在 try 内先写标记（`save_d_pass_marker(d, marker)` 后 `return 0`），finally（L340–346）才做停实例、恢复配置、正式库前后对账。`return 0` 虽会执行 finally，但标记已在 finally 之前写下；finally 的 assert 失败时异常传播，标记文件仍在磁盘上。另：A4 模拟的 `run_auth_only()` 当时根本没建模标记写入，所以该顺序缺陷在 A4 模拟里也没暴露。

**新顺序（见上 `main()`）**：

1. try 内只做认证（登录 + overview + 清理内存凭据）；`--auth-only` 分支内无 `return`——隔离保证由互斥分支结构提供（E 代码只在 `else` 分支内，auth-only 分支内无任何 E 调用点），不再依赖 try 内 early return 的位置。
2. finally 块做三步清理（停实例 → 恢复配置 → 正式库基线核对），两种模式都执行。
3. **全部成功之后，才在 try/finally 块之外写 D 通过标记**。finally 任一步抛错、try 内认证失败，异常直接传播，标记写不到。
4. 标记写入本身的原子性：`save_d_pass_marker()` 用临时文件 + 原子改名（`os.replace`），写一半崩溃也不留有效标记；标记文件已存在时拒绝覆盖。

**证明**：模拟 T55（finally 对账失败、登录本身失败两种子情形：均抛错且无标记）、T56（服务停止失败：抛错且无标记）、T57（配置恢复失败：抛错且无标记）、T58（旧顺序对照：先写标记再 finally，对账失败后仍抛错，但磁盘上已留下 result=pass 的错误标记——本测试“通过”即证明 A4 顺序缺陷存在；旧顺序只用于对照，不在正常路径调用）、T59（全部清理与对账成功后才写标记：标记内容六项齐全，返回仍为 `{"auth": "pass"}`）、T60（标记写入本身失败：抛错且无有效标记）。

### E 审批签名凭证的密钥管理与签发流程（A5 P0 新增）

- **私钥**：由凯哥、GT 各自离线生成、各自保管，永不进项目、永不进测试机 D 盘、永不由待执行脚本生成。真实脚本落地须用受检库（`cryptography` 的 Ed25519；导入：`from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey`，验证用 `public_key.verify(signature, canonical)`）。
- **公钥**：进基线文件 `00-审批与基线/S23-审批公钥.json`，SHA-256 登记，改动须走新基线记录。验证时公钥只从基线取，绝不从凭证文件本身取。
- **签名**：由批准人在测试机之外离线生成并交付，脚本永不签名。规范载荷见 `approval_canonical()`（八项绑定）。
- **撤销**：批准人任一方撤销，approval_id 进撤销清单 `S23-E审批撤销.json`，E 入口即拒绝；撤销清单本身须走基线登记。
- **重复使用**：凭证单次使用，通过门禁后 approval_id 即记入已用记录 `S23-E审批已用.json` 并写回；旧凭证第二次递交即拒绝。
- **时间回拨**：签名绑定 approved_at / expires_at 有效期；时间水位 `S23-时间水位.json` 只进不退，now 早于水位即拒绝；时钟完整性最终是环境控制——水位文件的 Owner 与 ACL 由 C 阶段静态检查核对（新增 S22）。
- **HMAC 备选的局限**：HMAC 是对称的，验证方必须持有密钥，谁能读到验证密钥就能签名，防伪造的边界只剩密钥库的访问控制；本方案不采用 HMAC。

要点：

- **确定性隔离不依赖终止时机**：`--auth-only` 与 `--wal-restore` 是互斥分支，E 代码只在 wal-restore 分支内，auth-only 分支内无任何 E 调用点；`finally` 块两种模式都执行（停实例、恢复配置、正式库前后对账）。监督程序的截止时间仍保留（第二层防护），但隔离本身由代码结构保证。A3/A4 的“try 内 early return”保证已改为互斥分支保证（A5 P0-3 要求标记写在 try/finally 块之后，try 内 return 会使标记写不到，故取消 early return；模拟 T20/T32 仍证明基线核对已执行，T59 证明新顺序下标记只在全部成功后写）。
- **`finally` 块仍执行**：Python 的 `try` 内 `return` 仍执行 `finally`——停实例、恢复配置、正式库前后对账三项在两种模式下都做（模拟 T20 证明基线核对已执行）。
- **E 代码只做位置移动**：L166–194 的 WAL/备份/恢复/重启逻辑一行不改，只移入 `run_stage_e()`；原 L166 的 `stop(pair)` 不再需要（实例停在 `finally` 里；E 模式下实例本来就没在跑——D 运行结束时已停）。
- **D 通过标记**（`00-审批与基线/S23认证通过.json`，由 `--auth-only` 成功运行写入，字段：`{"stage": "D", "result": "pass", "marker": "<隔离样本 marker>", "instance": "DB18-S23-ISOLATION-20261201", "date": "2026-12-01", "run_id": "<本次运行实例标识>", "baseline_sha256": "<本次正式库基线摘要>"}`）：E 入口六项逐项核对（A5 P0-2：stage/result/marker/instance/run_id/baseline_sha256，任一不符即拒绝）。**标记不是批准**：标记只证明 D 跑过且通过；E 的真实执行仍须单独批准（凯哥 + GT）。
- **E 审批签名凭证**（A5 P0，`00-审批与基线/S23-E审批.json`）：字段 `{"stage": "E", "instance": "DB18-S23-ISOLATION-20261201", "d_marker": "<本次 D 标记值>", "run_id": "<本次运行实例标识>", "approvers": ["凯哥", "GT"], "approved_at": "<批准时间 ISO>", "expires_at": "<有效期止 ISO>", "approval_id": "E-APPROVAL-20261201-001", "signatures": {"凯哥": "<Ed25519 签名 hex>", "GT": "<Ed25519 签名 hex>"}}`。`run_stage_e()` 首行验证：缺失、stage 不是 E、实例不匹配、D 标记不匹配、run_id 不匹配、批准人签名缺失或验证失败、时间无法解析或时区不对、不在有效窗口内、已撤销、已用过，任一情形即拒绝。`--wal-restore` 参数本身不是审批。落地时须补 `import json` 与 `from datetime import datetime, timezone, timedelta`，C 阶段静态检查核对。
- **D 标记加固方向（只做方案、不落地实现）**：标记当前只是普通 JSON 文件，可被任何能写该目录的进程复制或改写。加固方向：① 沿用 DB-18 权限模型收紧 `00-审批与基线/` 的 ACL，仅执行账户与管理员可写（C 阶段静态检查 S18 核对 Owner 与 ACL）；② 内容绑定（**A5 已落地进核对**）：标记内追加 `run_id` 与正式库基线摘要 `baseline_sha256`，复制到其他运行或实例的标记因 run_id 或基线摘要不符而失效；③ 标记内 `date` 须与批准窗口日期一致，过期窗口的标记不得复用；④ 远期：由批准方对标记内容做签名（如 HMAC，密钥由批准方持有），`run_stage_e()` 验签后才认；密钥管理与签发流程须凯哥 + GT 另行定，不在本修订内实现。——注：E 审批凭证的签名机制已先行落地，D 标记本身的签名仍在远期。
- **`within()` 窗口检查保留**：E 段内两处 `within()` 不动；D 模式在登录前同样受批准窗口约束（窗口由批准文本定，不在本方案内改）。

### 公钥信任根（A6 P0-1 新增）

**A5 缺口（已核实，见修订版调查报告第一节）**：A5 的 `load_approval_trust()`（L445–471）直接读 `(base / "S23-审批公钥.json")` 生成 `Ed25519PublicKey`，全程没有计算 SHA-256、没有与任何独立登记值比对；“SHA-256 已登记”只是对基线文件哈希已记入证据清单的陈述，不是运行时的验证步骤。攻击者同时替换公钥文件与审批文件并用自生成私钥签名，验签会通过（自签自验）。

- **指纹登记**：两把 Ed25519 公钥分别登记可信 SHA-256 指纹（公钥原始字节的 SHA-256 hex）。指纹文件 `S23-审批公钥指纹.json` 以规范字节（固定键序 + 紧凑分隔 + UTF-8）写入，存放在**独立受保护基线目录**（`PROTECTED_DIR`，与公钥文件不在同一可写目录）；指纹文件本身的 SHA-256 由部署登记摘要（`EXPECTED_DIGEST`，来自批准文本/部署记录，不在可写项目目录里）核对。
- **加载顺序**：`load_trusted_fingerprints()` 先读指纹文件原始字节、算 SHA-256、与部署登记摘要比对（不符即拒绝），再解析内容（每项须为 64 位小写 hex，两把缺一不可）；`load_trust_with_fingerprints()` 再把公钥文件与指纹组装成信任对象，不返回半可信对象。
- **验证顺序**：`verify_trust_root()` 在任何签名验证之前调用；`run_stage_e()` 内再验一次（纵深防御）。
- **轮换**：公钥替换须凯哥和 GT 双重批准。轮换记录由双方用旧私钥签名，规范载荷绑定旧指纹头 + 新指纹；轮换后旧公钥失效（旧密钥签发的审批指纹不符即拒绝），单方签名轮换拒绝。轮换属部署动作，须凯哥 + GT 另行批准，本方案只定轮换记录格式与验证逻辑。
- **模拟证明**：T61–T67（攻击者自签自验对照 T67：无指纹检查时攻击者验签会通过）。

### 审批原子认领（A6 P0-2 新增）

**A5 缺口（已核实，见修订版调查报告第一节）**：A5 的 `run_stage_e()`（L254–258）顺序是“查已用 → 内存 set 记已用 → `save_trust()` 写回”；`save_trust()`（L469–480）是普通 `write_text`（截断写，无锁、无原子改名）。真实 E 是独立进程，GT 的 T1–T7 时序成立。

- **独占锁**：`claim.lock` 以 `O_EXCL` 创建，内容含 owner_pid / run_id / acquired_at / lease_expires；租约 120 秒（须在 B 阶段按真实 E 执行时间复核）；锁时序用真实墙钟，业务时间仍用调用方传入的 now。
- **原子认领**：锁内重读 → 原子写认领记录（临时文件 + fsync + `os.replace`）→ 锁内更新已用镜像；认领写入失败即停止。
- **锁的持有期（A7 修正，GT 第五轮 P0-1）**：A6 方案此处写“锁在整个 E 操作期间保持（`acquire → finally 释放`）”，但 A6 的 `run_stage_e()` 代码顺序是 `finally` 先释放、然后才执行 E 操作——文字与代码不一致，GT 第五轮已指出。A7 改为：锁从取锁起覆盖门禁、认领、全部五步 E 操作与安全收尾，`finally` 里最后释放（见上 `run_stage_e()` 与新增小节“锁覆盖整个 E 操作”）。
- **恢复**：只打破 expired-dead/empty-stale 锁；expired-live（租约过期但持有进程仍存活）上报 `live-expired-lock-kept`、不动；打破前同样用意向文件串行化；清理 `*.tmp`、不删合法认领记录；认领后崩溃 → 审批保持已用（须双批准重发新审批）；认领前崩溃 → 恢复后可重新认领。
- **模拟证明**：T68–T76（含 8 个真实工作进程并发 T69 与 8 线程并发 T70）。

### 锁覆盖整个 E 操作（A7 P0-1 新增）

**A6 缺口（已核实，见修订版调查报告第一节）**：A6 修正方案第六节 `run_stage_e()` 代码顺序是 `claim_lock = acquire_claim_lock(...)` → try 内门禁 + 认领 + `advance_watermark` → `finally: release_claim_lock(...)`，然后才 `within()` / WAL TRUNCATE / 复制备份/恢复 / `integrity_check` / 再次启动服务；docstring 声称“锁在整个 E 操作期间保持（finally 释放）”与代码顺序不一致。模拟 `run_stage_e`（A6 L1204–1268）同样只在门禁后 finally 释放，返回 `"entered-but-not-executed"`，永不执行 E 操作。T76（A6 L3884–）只证明 2 秒睡眠窗口内后来者取不到锁，未建模释放先于 E 操作的顺序。**附加发现**：修正方案 `release_claim_lock` 的 docstring 声称“仅锁的持有者（owner_pid 与 run_id 一致）可释放”，但模拟 `release_lock`（A6 L1744–1763）只核对 run_id、不核对 owner_pid——代码与注释不一致，A7 一并修齐。

- **新顺序（见上 `run_stage_e()`）**：取锁 → 启动续租线程 → 门禁 → 认领 → 全部五步 E 操作（每步前复核 fencing）→ 安全收尾 → `finally` 里最后释放锁（先停续租线程，再释放）。失败时执行安全收尾再抛原异常；成功时收尾失败则抛收尾错误。
- **A8 补充**：取锁→启动续租三步已移入外层 try 内（P0-2）；安全收尾改为无条件执行一次，不再走 else（P0-1）；finally 里先确认续租线程真正退出再释放（P0-3）。顺序的其余部分不变。
- **证明**：模拟 T87（5 步 E 操作全程持锁、窗口内后来者被拒绝、收尾后才释放）、T88（中途失败即停、收尾三步执行、锁已释放、认领保持已用）、T89（两个不同有效审批同时启动 E：多进程，恰 1 执行 5 步、1 在取锁时被拒绝，共享日志只含一个 run_id）、T102（E 执行中途锁被他人接管 → 下一步 fencing 复核即停、剩余阶段不执行、收尾已执行、认领保持已用、释放未动别人的锁）。

### 租约续租与接管 fencing（A7 P0-2 新增）

**A6 缺口（已核实，见修订版调查报告第一节）**：全文件 grep 证实 `renew_lease` 只有 L1764 一处定义、零调用点；`_lock_status()`（L1681–1705）过期判断只有 `datetime.now(CST) >= lease → ("expired", owner)`，无存活检查；`acquire_lock`（L1707–1743）“读状态→`os.unlink`”两步非原子，`recover()`（L1879–1907）同样模式；`release_lock` 只查 run_id。

- **续租线程**：取锁后立即启动 `LeaseRenewer` 守护线程（`LEASE_SECONDS//3` 周期调用 `renew_lease`，失败记错停表），释放锁前显式停表；成功续租记 `renew_count`。`renew_lease` 本身原子 replace + `renew_nonce` 写后重读核对。
- **过期两态**：`_lock_status()` 增加 `expired-dead`（租约过期且持锁进程已死亡，可接管）与 `expired-live`（租约过期但持有进程仍存活，任何人不得打破）。存活核对只走平台适配器 `_platform_alive()`（A8 P1-2：Linux 模拟用 `os.kill(pid, 0)`，Windows 真实脚本改走 `OpenProcess`，模拟内只建模判定本身）。
- **接管 fencing**：fencing token（单调递增整数，接管时旧值 + 1，新锁无旧值从 1 起）；接管走 `_takeover_lock()`——意向文件 `claim.lock.takeover` 经 `O_EXCL` 串行化 + 读锁摘要二次确认 + 唯一临时文件 + `os.replace` 原子换锁 + 写后重读核对 fencing，任一步不符即放弃；陈旧意向文件（超 30 秒或 owner 已死亡；解析失败的超 5 秒未变）可清理。
- **释放核对**：`release_lock` 核对 owner_pid + run_id + fencing（传入时），删除前用 `open`+`fstat` 与 `os.stat` 比对 inode；`_assert_fencing()` 每步复核（pid/run_id/fencing 一致且租约未过期）。
- **替代方案**：另建 `SQLiteClaimStore`（`BEGIN IMMEDIATE` 事务内认领 + 已用镜像，`approval_id` 主键冲突即拒绝）作为 GT 建议的替代方案并建模测试；Windows 命名互斥锁（`CreateMutex`）只在修正方案中给部署设计，Linux 模拟内不伪造实现。两种方案职责不同：SQLite 管“认领的原子性”，DiskClaimStore 的 fencing 锁管“E 操作期间的执行互斥”，不互相替代。
- **A8 补充**：续租与接管改为共用同一互斥锁文件串行化临界区（P0-4，见新增小节）；意向清理改为身份核对后原子删除（P1-1，见新增小节）；存活核对改为唯一入口 `_platform_alive()`（P1-2，见新增小节）。
- **证明**：模拟 T90（续租真实调用、长 E 操作完成；不续租 2.5 秒后 fencing 复核失败）、T91（租约过期但持有进程存活 → 取锁拒绝）、T92（死进程过期锁接管成功、新 fencing = 旧 5 + 1、旧 fencing 复核即停、旧释放不动）、T93（8 个恢复进程同时接管同一过期死锁：恰 1 成功、7 拒绝，锁文件完好归属胜者）、T94（释放核对三项任一不符即不动）、T95（8 进程 SQLite 原子认领：恰 1 成功、7 拒绝，认领与已用镜像一致）。

### 时间水位追加式历史链（A7 P1 新增）

**A6 缺口（已核实，见修订版调查报告第一节）**：`WatermarkStore` 单条记录；`_verify_record()`（L2052）只验本记录自身 SHA-256；`load()`（L2082）只调 `_verify_record`，不验全链、不比对独立链头；`advance()`（L2098）把旧记录写 `.bak`（普通写），全文件无任何代码读 `.bak`；`recover_temp()`（L2123）只删残留 `.tmp`；哈希是无密钥 SHA-256，攻击者可重算任意较早时间的有效记录。

- **新结构 `WatermarkHistory`**：历史文件 `S23-时间水位-历史.jsonl`（工作目录，只追加，记录 `{seq, value_iso, prev_hash, record_hash}`，seq 从 0 连续、value 严格递增）；锚点文件 `S23-时间水位-链头.jsonl`（独立受保护目录，同样只追加，记录 `{seq, head_hash, value_iso, prev_anchor_hash, anchor_hash}`）。
- **`load()` 全链验证**：历史链逐条重算、锚点链逐条重算、两头 seq/head_hash/value_iso 逐项一致；任一不符即拒绝。
- **`advance()`**：先刷新 `.bak` 再依次追加历史行与锚点行；`recover()` 清 `.tmp`，`load()` 通过即无事，失败时 `.bak` 须自身链完整且链头与锚点一致才原子恢复，否则拒绝。
- **旧类保留**：旧 `WatermarkStore` 类保留不动（T81–T84 回归用）；`run_stage_e()` 内的水位调用点在 A8 已切换为新类（调用点：`load()` 同步处与 `advance()` 处，见上 `run_stage_e()` 与新增小节“水位历史链接入 E 主流程”；真实脚本的调用点切换仍是 B 阶段落地步骤，须 C 阶段静态检查核对，S30 已修订）。哈希链是防篡改证据、不是防篡改证明，锚点目录 ACL 仍是最终边界。
- **证明**：模拟 T96（删除最新历史记录 → 链头与锚点不一致拒绝）、T97（重算旧记录回滚：伪造链本身哈希自洽，`_verify_history` 能通过，抓住它的只是锚点）、T98（用旧 `.bak` 恢复成当前水位 → 拒绝）、T99（篡改锚点：改链头值 / 删最新锚点行均被拒绝）、T100（崩溃恢复：`.tmp` 清掉、推进中崩溃且 `.bak` 与锚点一致 → 从 `.bak` 恢复并通过；过期 `.bak` → 拒绝回滚）、T101（推进追加、seq 连续、值严格递增、时间倒退即拒绝）。

### 撤销清单与时间水位（A6 P1-1、P1-2 新增）

**A5 缺口（已核实，见修订版调查报告第一节）**：撤销清单只是普通 JSON（`load_approval_trust()` L461–462 只 `json.loads` 成 set）；时间水位只是普通 JSON（L468–470 只 `json.loads` 一个孤立时间值，`save_trust()` L476–478 只普通 `write_text`）。

- **撤销清单**：哈希链（`prev_hash` + `entry_hash`），每条须凯哥与 GT 双人签名；加载时逐条核对 prev_hash、双人 revoked_by、双签名、entry_hash 重算、链头哈希；任一不符即拒绝。撤销权限为双人确认（A5 方案“任一方撤销”的文字已修正为双人确认，与 E 审批双人签名的权限模型一致）。证明：T77–T80。
- **时间水位（A7 P1 已重构，见新增小节“时间水位追加式历史链”；A8 已接入 E 主流程，见新增小节“水位历史链接入 E 主流程”）**：A6 的单条记录哈希链（`value_iso` + `prev_hash` + `record_hash`）只验自身、不验全链、不比对独立链头，可被重算旧记录回滚；A7 改为追加式历史链 + 独立锚点链 + `.bak` 真实恢复验证。旧类保留作回归对照（T81–T84），新类证明为 T96–T101，接入证明为 T117–T120。

### 安全收尾控制流（A8 P0-1 新增）

**A7 缺口（已核实，对照 A7 模拟代码与 A7 方案原文，GT 第六轮 P0-1 的主张属实）**：A7 `run_stage_e()` try 内 `return "e-executed"` / `return "entered-but-not-executed"`（A7 L1342/L1344），`except` 只捕 `StageRefused`（A7 L1345），`else` 才调 `_safe_teardown()`（A7 L1351）。Python 的 try/except/else 有明确语义：try 代码块执行了 return，else 就不会执行。因此 E 五步全部成功与 E 入口模拟成功两条成功路径都直接 return，永不执行 else 中的 `_safe_teardown()`；而失败路径只捕获 `StageRefused`，其他异常类型也没有进入安全收尾。A7 虽然把锁覆盖了 E 操作，却没有把成功收尾真正纳入执行路径。T87、T88、T102 不能替代上述测试（GT 第六轮原话；已对照 A7 模拟核实：T87 只断言返回值、操作日志、后来者被拒、锁已释放与认领存在，未断言收尾三步执行——其描述文字称“收尾后锁才释放”，但检查项里没有 teardown 断言；T88 是失败路径；T102 是失锁路径）。

- **新控制流（见上 `run_stage_e()`）**：执行阶段不用 return，结果记入 `result` 变量、异常记入 `error` 变量；内层 try 只分 `except StageRefused` 与 `except Exception` 两档，普通 `RuntimeError` 等非 `StageRefused` 异常同样记入 `error`、同样进入收尾；`_safe_teardown()` 在执行阶段之后无条件执行一次，不用 else、不用 return 绕过；收尾失败且无原异常则以收尾失败拒绝（`error = RuntimeError("E 安全收尾失败：…")`），有原异常则保留原异常、收尾失败记入 `teardown_errors` 上报；收尾完成后才允许释放锁（finally 里最后一步）；最后按 `error` 决定抛原异常或返回 `result`。
- **为什么不用 else**：else 只在 try 块正常结束（无 return、无异常）时执行，return 会绕过它；显式结果变量 + 无条件收尾是唯一不依赖 else 语义的写法。C 阶段静态检查新增 S31：全文 grep 确认 `run_stage_e()` 的执行阶段内无 `return`（函数尾部的按 error 返回除外），无 `except/else` 形态的收尾调用。
- **证明**：模拟 T103（成功路径收尾三步全部执行：`['停实例', '恢复配置', '正式库对账']`，锁已释放）、T104（收尾先于释放：顺序 `['teardown', 'release']`）、T105（5 个 E 操作位置逐个注入 `StageRefused`，每次都收尾并释放）、T106（普通异常进收尾、原类型保留、锁已释放：注入“磁盘写失败（模拟普通异常）”）、T107（收尾失败即拒绝、操作已执行但不报成功、锁已释放）、T108（原异常保留、收尾失败已记录、锁已释放：E 操作失败为 integrity_check 失败，收尾失败为正式库对账失败，原异常仍为 integrity_check 失败）。


### 收尾 fencing 复核与失锁操作边界（A9 P0-1 新增）

**A8 缺口（已核实，对照 A8 模拟代码，GT 第七轮 P0-1 的主张属实）**：A8 `_safe_teardown()`（L1255–1270）三步循环调用，步与步之间没有任何 fencing 复核。`run_stage_e()` 收尾段（L1402 起）执行阶段后无条件调 `_safe_teardown()`，随后 `finally` 里停续租线程、复核归属、释放锁；锁已易主时只置 `lock_release_failed = True`（L1430），不改写执行结果。T113（L6179–6213）断言 `res113 == "e-executed"` 且 `lock_release_failed` 为真、他人锁完好——即“E 已成功，仍报告成功”，GT 第七轮明确不接受该取舍。T102（L5805–5850）断言失锁后 `teardown_log == ["停实例", "恢复配置", "正式库对账"]`，即失锁后仍恢复配置——与 T113 旧断言是同一设计（见修订版调查报告第一节（三）P0-1 末尾的论证），A9 必须同步改写。

- **每步前复核**：`_safe_teardown()`（模拟 L1365）每步之前都调 `_check_teardown_fencing()`（模拟 L1328）：重读锁文件，核对 run_id + fencing 与本 run 一致且租约未过期；读不到、身份不符、租约过期任一成立即失锁（fail-closed）。复核失败即进入失锁收尾分支（`_teardown_lost_step()`，模拟 L1346）。收尾身份（本 run 的 run_id + fencing）由 `run_stage_e()` 在调收尾前写入（模拟 L1567–1568），`_safe_teardown()` 保持无参数签名——T104 与 T113 的无参数猴子补丁仍可用。
- **失锁后的允许操作边界（逐项论证，不是简单全停）**：停实例仍可执行——只按已记录的本进程 PID 停我们自己的子进程（不按名、不按端口），只影响本 run 自己的子进程，不与新持有者冲突（`_stop_instance` docstring 已注明 PID 范围，模拟 L1165）；恢复配置必须停——恢复配置是写操作，会覆盖新持有者已为其 run 改好的配置；正式库对账是只读（SHA + mtime 比对）仍可执行，但结论只能记为“失锁后只读复核、结论不可作为本 run 的通过证据”，不得记为 PASS（`teardown_baseline_untrusted`）。
- **写前再复核**：`_restore_config()`（模拟 L1174）写操作前再复核一次 fencing（模拟 L1188–1190）：锁在写操作中途被偷即抛 `_TeardownLockLost`（模拟 L550，`StageRefused` 子类），由 `_safe_teardown()` 转入失锁分支，配置写操作恰好只发生一次且不覆盖新持有者的值（写操作次数记 `config_restore_writes`，`config_path` 给定时才真实写文件——T125 以新持有者配置值未被改写为断言）。
- **失锁后一律不得报告成功**：收尾错误清单非空，`run_stage_e()`（模拟 L1427）据此以 `StageRefused`（须人工恢复）拒绝，即使 E 五步已成功；不得删除或覆盖他人的锁；无法确认资源状态时明确报告需要人工恢复。
- **证明**：模拟 T123（步间失锁：恢复配置跳过、只读对账不可信、拒绝并报人工恢复、他人锁完好）、T124（收尾前失锁：只执行按 PID 停本实例 + 只读对账，恢复配置不执行、最终拒绝）、T125（恢复配置执行中途失锁：写操作恰好一次、新持有者配置值未被改写、最终拒绝）、T126（全程未失锁回归：三步全部执行且最终成功）、T127（真实子进程收尾中途偷锁、父进程按失锁分支处理）、T113（新断言：结果为拒绝/须人工恢复、他人锁完好、恢复配置未执行、只读对账已执行但记为不可信）、T102（新断言：E 中途失锁、原异常仍为 E 阶段 fencing 拒绝，收尾按失锁分支处理）。

### 初始化统一资源管理（A8 P0-2 新增）

**A7 缺口（已核实，GT 第六轮 P0-2 的主张属实）**：A7 `run_stage_e()` 的顺序是 `acquire_lock → _read_lock_fencing → start_renewal`，三步全在外层 try 之前；try 从门禁才开始。假如取锁成功、读取 fencing 失败，或续租线程启动失败，程序就可能在进入 try/finally 之前退出，锁没有经过统一释放流程。

- **新顺序（见上 `run_stage_e()`）**：取锁、读 fencing、启动续租全部纳入同一个外层 try/finally（统一资源管理）；`lock_acquired` / `renewer_started` 两个显式标志区分“锁是否真正取得”“续租线程是否启动”，finally 只清理已真正取得的资源（未取到锁时不释放，未启动续租时不停表）；任一步失败都走统一 finally 清理，不遗留活动锁；初始化失败时 `result` 仍为 None、`error` 为初始化异常，函数按 error 抛错，不返回成功。
- **证明**：模拟 T109（取锁后读 fencing 失败：注入读失败，锁文件须被统一 finally 释放，run 拒绝且 `lock_left_unreleased` 为假）、T110（取锁后续租线程启动失败：注入启动失败，同样无遗留锁）。

### 续租线程退出确认（A8 P0-3 新增）

**A7 缺口（已核实，GT 第六轮 P0-3 的主张属实）**：A7 的 `stop_renewal()` 只有 `renewer.stop()` + `renewer.join(timeout=10)`，无 `is_alive()` 检查、无 `renewer.error` 检查；`LeaseRenewer.run()` 只捕 `StageRefused`，其他异常丢到线程未处理异常打印里，主线程看不到。`join(timeout=10)` 超时返回并不代表线程已经结束，但后续代码仍会执行 `release_lock()`。如果续租线程仍在运行，就可能出现：主线程准备释放锁、续租线程仍在写锁文件、主线程删除锁、续租线程随后完成一次锁文件替换、已经释放的锁文件又重新出现；或者新进程已经取得锁，旧续租线程又覆盖新锁。

- **新机制（见上 `run_stage_e()` 与 `stop_renewal`）**：`stop_renewal()`（模拟 L2384）置停表位后 `join(timeout=STOP_TIMEOUT)`，返回 `(alive, error)`——alive 为 True 表示 join 超时后线程仍存活，error 为续租线程内捕获的异常；renewer 为 None 时返回 `(False, None)`。`LeaseRenewer.run()`（模拟 L2557）改捕 `BaseException`，`StageRefused` 或其他异常（如磁盘 OSError）都记入 `self.error`，由主线程检查上报，线程本身不再把异常丢到 threading 的未处理异常打印里。finally 里：先停续租线程并取 `(renewer_alive, renewer_error)`（模拟 L1410）；线程异常非空且无原异常时，以续租线程异常拒绝（模拟 L1412）；锁已取得且线程仍存活时，不释放锁、不报告成功，标记 `lock_left_unreleased = True`、锁留待人工恢复（模拟 L1414–L1422）；否则释放锁并复核 fencing（模拟 L1424–L1430）。
- **卡住场景**：续租写临时文件后、`os.replace` 前设测试钩子 `_renew_write_hook`（模拟 L2351–L2352），钩子内阻塞即模拟续租线程卡在文件写入阶段；此时主线程停表等待超时，线程仍存活，不释放锁、不报告成功；放开钩子后线程退出，锁可人工释放。`MockScriptRun.last_renewer`（模拟 L1085）供测试确认线程真正退出。
- **证明**：模拟 T111（续租线程 OSError 由主线程上报、不报成功、锁已释放：注入续租写盘失败）、T112（续租线程卡在写入阶段即不释放锁、不报成功；放开后退出、可人工释放）。

### 续租与接管原子互斥（A8 P0-4 新增）

**A7 缺口（已核实，GT 第六轮 P0-4 的主张属实）**：A7 的 `renew_lease()` 使用读取当前锁、核对 owner_pid 和 run_id、写入临时文件、`os.replace()` 替换锁文件、重读并检查 `renew_nonce`。这个设计比 A6 的截断原位写更好，但核对旧锁与替换新锁之间不是一个原子事务。可能发生：续租线程读取旧锁、核对通过；接管进程判断旧锁已经过期且持有进程死亡；接管进程替换旧锁、生成新 fencing；原续租线程继续执行 `os.replace()`；原续租线程覆盖接管进程的新锁。后续 nonce 检查可能发现异常，但这时新锁已经可能被覆盖。因此写后检查不能替代写前的原子所有权保护。这项风险与 P0-2 不完全相同，不能只用 T93 的八进程接管成功结果覆盖。

- **新机制（见上 `renew_lease` / `_takeover_lock` / `_mutex_acquire` / `_mutex_release`）**：续租与接管共用同一互斥锁文件 `claim.lock.mutex`（模拟 `MUTEX_NAME` L1848）。`_mutex_acquire(timeout=5.0)`（模拟 L1913）以 `O_EXCL` 创建互斥锁文件，创建本身是原子操作；文件内容含 owner_pid 与随机 nonce（令牌）；持有者已死且文件超 `MUTEX_STALE_SECONDS`（10 秒，模拟 L1849）未变时，删掉重建（崩溃恢复）；否则自旋等待至超时即拒绝，不无限等。`_mutex_release(token)`（模拟 L1960）仅当文件内容 nonce 与 owner_pid 与我一致才删，不符即别人的锁，不动。续租（模拟 L2311）与接管（模拟 L2154）的临界区——读锁→核对→写临时文件→`os.replace`→重读核对——全程在互斥锁内串行化；接管进程不可能在续租的核对与替换之间换锁，反之亦然。续租前后都验证 fencing：替换前核对 owner/fencing，替换后重读核对 renew_nonce + fencing + owner/run_id；任一不符即拒绝，绝不覆盖他人的锁。写盘 OSError 仍按旧契约报 StageRefused。
- **测试钩子（仅测试用，真实脚本里不存在）**：`DiskClaimStore` 新增三个测试钩子（默认 None，模拟 L1870–L1872）：`_pre_replace_barrier`（续租/接管进入临界区前等待的同步屏障，用于精确制造续租与接管竞争，不靠随机多进程碰运气）、`_renew_write_hook`（续租写临时文件后、`os.replace` 前调用，用于模拟续租线程卡在文件写入阶段）、`_intent_cleanup_hook`（意向清理删前重读前调用，用于模拟另一进程在读删之间新建意向）。`renew_interval` 为可配属性（模拟 L1862）：`start_renewal` 的 interval 未给时用 `store.renew_interval`（测试可调小），再未给时用 `LEASE_SECONDS//3`（模拟 L2372–L2380）。
- **证明**：模拟 T114（屏障同步续租与接管竞争：恰 1 获胜，锁一致，互斥锁无残留；获胜方为接管，fencing = 2）、T115（旧持有者不得替换新锁：旧续租被拒绝、新锁原样保留）、T116（续租前后验证 fencing、租约延长：续租不改 fencing、复核通过、租约延长）。

### 互斥锁身份核验删除（A9 P0-2 新增）

**A8 缺口（已核实，对照 A8 模拟代码，GT 第七轮 P0-2 的主张属实）**：A8 `_mutex_acquire()`（L1913 起）读旧互斥锁判过期且持有者死亡后（`if stale and dead:` L1936）直接 `os.unlink(self.mutex_path)`（L1938），删除前没有任何重新核对文件身份的步骤。`_mutex_release()`（L1960 起）先读文件核对 nonce 与 owner_pid（L1963–1970），再直接 `os.unlink`（L1972）：核对依据的是旧读数，读与删之间不是原子操作，期间文件被替换仍会被删掉。关于 GT 原文的表述修正：GT 称 release“没有使用文件身份核验”，严格讲是“没有在删除时刻做身份核验”——A8 的 docstring 称“仅当一致才删”只对读的那一刻成立；本方案与修订版调查报告一律写准这一表述，不得照抄 GT 的简化说法。

- **唯一删除路径**：`_mutex_unlink_if_identity(expected_nonce, expected_pid, expected_at)`（模拟 L2082）：打开互斥锁文件 → `flock(LOCK_EX)` 独占 → `fstat` 核对 inode 与 `os.stat(path)` 的 inode 一致（文件仍挂在该路径下）→ 重读文件内容核对 nonce/pid/at 与期望身份逐项一致 → 全部一致才在持 `flock` 期间 `os.unlink` → 返回 `True`；任一不符返回 `False`，不动文件。`flock` 用 `fcntl`（Linux 模拟环境，Python 3.12.3）。
- **两条删除路径都走它**：`_mutex_acquire()` 的过期回收（模拟 L2134，身份核验删除调用在 L2164；返回 `False` 即重读再判、不按旧读数删）与 `_mutex_release(token)`（模拟 L2187，身份核验删除调用在 L2202；返回 `False` 即如实上报、锁留待人工恢复）。创建仍用 O_EXCL 原子创建。全文件 `os.unlink(self.mutex_path)` 只剩 1 处，即身份核验删除函数内（模拟 L2122）。
- **flock 的作用域**：同一文件系统上所有协作进程（含线程，`flock` 按打开文件描述符区分）都经此函数串行化，删除时刻的身份核对在锁内完成，旧读数不能直接删。
- **边界**：该机制只约束协作进程（同一份代码的实例）；非协作进程直接 `unlink` 仍可破坏，部署上靠目录 ACL（DB-18 权限方案）兜底，不得夸大。
- **证明**：模拟 T128（4 个真实子进程同时回收同一个过期死互斥锁：恰 1 成功、其余失败且无人删掉胜者的锁）、T129（A 回收建新锁后 B 按旧读数删必须失败、A 的新锁完好；B 重试超时拒绝）、T130（释放竞态：按旧读数释放返回 `False`、他人锁完好）、T131（持有者崩溃恢复：SIGKILL 后经身份核验删除路径成功回收；存活但过期时不得打破）、T133（回收后紧接着的 E 进入仍只能有一方）、T135（释放失败后可回收重取、不永久死锁）。

### 跨进程测试与 Windows 等价边界（A9 P0-3 新增）

**A8 缺口（已核实，对照 A8 模拟代码，GT 第七轮 P0-3 的主张属实）**：A8 的 T114（L6215–6275）用 `threading.Barrier(2)` + 两个线程在同一进程内竞争，只能证明线程级同步；T115（L6277 起）同样是同进程。方案第九节/证据边界已承认：屏障竞争建模的是同进程线程，不是真实操作系统进程；Linux 文件互斥锁与 Windows 命名互斥锁不等价。

- **真实子进程**：新增测试 T127/T128/T132–T136 全部用 `multiprocessing` 真实子进程实现（`fork` 启动方式，Linux 环境）。进程间同步用 `multiprocessing.Barrier` / `Event` / `Queue`；不得用 `threading.Barrier` 冒充进程竞争。工作函数在模拟 L7425–7581。
- **超时回收**：子进程测试一律设 `join` 超时 + `terminate` 兜底（`_a9_join`），不得留下僵尸子进程（四遍验证跑后 `ps` 复核：无残留 `s23_stageA9` 进程）。
- **等价边界**：Linux 测试环境的进程模型（`multiprocessing` 子进程 + 文件互斥锁 + `flock`）与 Windows 命名互斥锁的等价边界——等价的是“协作进程间的互斥语义与身份核验逻辑”，不等价的是内核对象语义（命名互斥锁由内核管理、持有者死亡自动 abandoned；文件互斥锁靠过期 + 存活核对 + 回收）。Windows 命名互斥锁仍只列为设计，不能冒充已实测。T114/T115 同进程线程测试保留作局部模拟证据，不冒充跨进程证明。
- **证明**：模拟 T127（真实子进程在收尾中途偷锁）、T128（多进程同时回收过期互斥锁）、T132（两个独立工作进程同时续租与接管）、T133（回收后紧接着的 E 进入）、T134（持有者崩溃时的 E 层恢复）、T135（释放失败后的恢复）、T136（旧持有者不得覆盖新锁，T115 的进程级版本）。
### 水位历史链接入 E 主流程（A8 P1-1 新增）

**A7 缺口（已核实，GT 第六轮 P1 的主张属实）**：A7 新增的 `WatermarkHistory` 有以下改进：历史记录追加写入、独立锚点追加写入、全链验证、`.bak` 恢复时验证链头、发现旧记录回滚时拒绝；T96–T101 对这些独立功能提供了模拟证据。但模拟主流程仍然使用旧的 `WatermarkStore`：A7 `run_stage_e()` 中仍然调用 `stored = self.watermark_store.load()` 与 `self.watermark_store.advance(now)`；修正方案把 `WatermarkHistory` 的切换安排到了 B 阶段。也就是说，A7 的新历史链虽然单独测试通过，但尚未证明 E 主流程真正使用它。这不是说新历史链设计无效，而是不能将 T96–T101 的独立测试结果直接认定为 E 主流程已经具备水位抗回滚能力。

- **新接入（见上 `run_stage_e()`）**：A8 在纯模拟中完成接入。`MockScriptRun.__init__` 新增 `watermark_history=None` 参数（模拟 L1057）；提供时，执行前加载并全链验证历史与锚点（模拟 L1358–L1359：`h_head, _a_head = self.watermark_history.load()`，并把历史链头值同步为信任水位），推进时同时验证两个链头（模拟 L1380–L1381：`self.watermark_history.advance(now)`，其内部先 `load()` 全链验证再追加）；未提供时沿用旧 `WatermarkStore`（T01–T102 回归）。水位验证失败时，执行阶段在认领之前即拒绝，E 操作计数为零、审批未认领（T118–T120 均断言这一点）。
- **`.bak` 交叉核对（新增，模拟 `WatermarkHistory.load()` L3113）**：`.bak` 是上一次推进前的历史副本，其链头正常比当前链头恰好老一个 seq；若 `.bak` 链头比当前链头还新，说明历史与锚点被同时回滚到了更早的一致状态（上面的两头核对已通过），拒绝，不静默接受回滚。残留限制已在代码注释与本方案第九节写明：回滚目标恰好等于 `.bak` 状态时本检查不触发，须靠锚点目录 ACL 兜底。
- **真实脚本切换**：模拟主流程已接入；真实脚本的调用点切换仍是 B 阶段落地步骤，须 C 阶段静态检查核对（S30 已修订：检查 `run_stage_e()` 内的水位调用点确为 `WatermarkHistory`，且 `load_approval_trust()` 组装了 `watermark_history`）。
- **A9 改（GT 第七轮 P1-1）：`.bak` 三重回滚边界**——边界成立的精确条件是回滚目标状态 == `.bak` 保存的状态（此时历史、锚点、`.bak` 三者链头 seq 与哈希全部一致，交叉核对无任何可据以拒绝的差异）；锚点目录 ACL 是最终防护边界；哈希链是防篡改证据，不是防篡改证明，全文不得把哈希链描述成绝对防回滚。**A9 改：锚点可写预检**——`advance()`（模拟 L3380）推进前先验锚点可写（模拟 L3390–3397：只追加打开、不建文件、不写内容），锚点不可写时拒绝且不产生半推进的历史记录（fail-closed）；预检只能关闭“锚点确定不可写”这一确定情形，不是 TOCTOU 证明。**A9 改：C 阶段新增 S37 五项核实**——① 锚点目录 Owner、② 执行账户写入权限、③ 普通业务账户是否能够修改、④ 管理员权限边界、⑤ 备份和恢复时是否可能同时回滚锚点。
- **证明**：模拟 T117（历史链接入主流程：E 成功推进 seq=1，双链头一致）、T118（历史回滚即拒绝、E 计数为零、审批未认领）、T119（锚点回滚即拒绝、E 计数为零、审批未认领）、T120（历史与锚点同时回滚到一致旧状态、`.bak` 交叉核对拒绝、E 计数为零）、T137（`.bak` 三重回滚边界：构造历史 = 锚点 = `.bak` 的一致旧状态，验证 `load()` 按设计无法检出，测试断言的是“边界行为与文档一致”，不是“边界不存在”）、T138（锚点不可写时推进拒绝：历史文件字节不变，无半推进记录）。

### 意向文件身份核验与原子接管（A8 P1-1 新增）

**A7 缺口（已核实，GT 第六轮 P1-1 的主张属实）**：`_cleanup_stale_intent()` 读取旧意向文件，判定过期后直接 `os.unlink()`。在读取和删除之间，没有再次核对文件身份。存在一个可能的竞争顺序：恢复进程 A 读取旧意向；进程 B 删除旧意向并创建新意向；进程 A 根据旧读数删除意向路径；进程 A 删除了 B 新建的意向。

- **新机制（见上 `_cleanup_stale_intent`）**：意向文件身份指纹 `_intent_fingerprint`（模拟 L2057）为 owner_pid / run_id / at / old_digest 四项，任一不同即不是同一份意向。公开版 `_cleanup_stale_intent()`（模拟 L2142）取互斥锁后调内部版；取锁失败即返回（清理是尽力而为的善后，不是门禁）。内部版 `_cleanup_stale_intent_locked()`（模拟 L2092）：读意向 → 判陈旧（A7 规则原样保留，见 `_intent_is_stale` L2073：超 30 秒或 owner 死亡为陈旧，解析失败残留须超 5 秒未变）→ 测试钩子 `_intent_cleanup_hook`（仅测试用）→ 删前重读核对指纹，不符即已有他人新建，放弃 → 改名到唯一垃圾名再删垃圾名，绝不直接 unlink 意向路径本身。无法解析的残留沿用 A7 的 5 秒规则，同样经改名再删。
- **接管侧**：`_takeover_lock()`（模拟 L2154）全程在互斥锁内：屏障会合（测试用）→ 取互斥锁 → 互斥锁内清理陈旧意向（内部版，不重入）→ O_EXCL 建意向 → 二次确认摘要与状态 → 写临时文件 → os.replace → 写后重读核对 → finally 释放互斥锁 + 身份核对后删意向（只删本进程创建的那一份：重读意向、指纹须与本进程建意向时的 own_fp 一致，否则不动）。
- **证明**：模拟 T121（意向清理读删竞态：有干扰时新意向完好、无干扰时陈旧意向删除）。

### Windows 正式环境锁机制设计（A8 P1-2 新增）

**A7 缺口（已核实，GT 第六轮 P1-2 的主张属实）**：A7 明确承认：`os.kill(pid, 0)` 是模拟中的存活判定；Windows 真实脚本需要改用 `OpenProcess`；SQLite 目前只负责审批认领；E 执行互斥仍依赖 `DiskClaimStore`；Windows 命名互斥锁仅在方案中提出。因此目前没有证据证明 A7 的文件锁、续租、接管在目标 Windows 环境中具有相同的安全语义。A8 在方案中确定 Windows 正式实现如下；Linux 模拟结果不能冒充 Windows 实际验收（见本小节末尾声明）。

- **存活判定：`OpenProcess`**。Linux 模拟的 `_platform_alive()` 用 `os.kill(pid, 0)`（模拟 L1883–L1895）只是模拟中的存活判定。Windows 真实脚本把 `_platform_alive()` 函数体换成 `OpenProcess` 句柄核对：以 `PROCESS_QUERY_LIMITED_INFORMATION`（不足时退 `SYNCHRONIZE`）打开目标 pid；打开成功且 `GetExitCodeProcess` 返回 `STILL_ACTIVE`（259）即存活；打开失败且 `GetLastError() == ERROR_INVALID_PARAMETER`（87）即进程不存在、视为死亡；其他打开失败（如拒绝访问）视为存活（fail-closed：不因无权探活就打破别人的锁），与 Linux 模拟中 `PermissionError → True` 的语义一致。其余代码只调 `_platform_alive()`，不直接碰进程 API；`os.kill` 不得出现在真实脚本其他位置（C 阶段静态检查新增 S35：全文 grep 确认探活调用点唯一）。
- **执行互斥：命名互斥锁（`CreateMutex`）**。Windows 正式环境的 E 执行互斥走命名互斥锁，不走 Linux 模拟的 `claim.lock` 文件锁 + `claim.lock.mutex` 文件互斥锁。命名：`Global\KaigeMail-S23-E-<INSTANCE>`（INSTANCE 为本次项目实例常量；`Global\` 前缀使互斥锁在同一 Windows 会话的所有用户会话间可见，须与部署的服务账户模型复核——服务以 SYSTEM 身份运行时 `Global\` 命名空间可用，见第十节第 6 项）。持有：E 进程在门禁之前 `CreateMutex`（已存在即打开并 `WaitForSingleObject`，超时即拒绝，不无限等）；持有期间任何其他 E 进程 `WaitForSingleObject` 超时即拒绝；释放：`ReleaseMutex` 后 `CloseHandle`。fencing 仍保留：命名互斥锁只解决“同一时刻只有一个 E 在执行”，不解决“旧进程在失去锁后继续执行”——每步 E 操作前的 fencing 复核（锁文件内容核对）仍须保留，锁文件本身仍由 `DiskClaimStore` 的文件锁机制维护；两者职责不同，不互相替代。
- **进程异常退出与锁释放**：命名互斥锁由 Windows 内核对象管理，持有进程异常退出（崩溃、被杀、无响应被终止）时，内核自动把互斥锁置为 abandoned 状态并唤醒下一个等待者；等待者收到 `WAIT_ABANDONED` 时即知上一持有者已异常退出，不得直接继续执行 E——须先走与文件锁相同的恢复程序（核对 fencing、核对认领记录、核对水位链头，确认上一持有者未留下半执行的 E 状态），恢复通过后才重新取锁执行；恢复不通过即拒绝并上报人工处理。文件锁 `claim.lock` 本身不随进程退出自动释放，仍靠租约过期 + 存活核对 + 接管程序回收（A7 机制保留）；两者并行时，恢复程序以 fencing 与认领记录为准，不以“互斥锁已空闲”为准。
- **文件锁与命名互斥锁的选用结论**：Windows 正式环境二者并用、分工明确——命名互斥锁管“同一时刻只有一个 E 进程在执行”（内核保证、进程退出自动回收），文件锁（`claim.lock` + fencing + 租约 + 接管）管“跨进程的认领原子性、失锁即停、崩溃恢复的证据链”。SQLite 原子认领（`BEGIN IMMEDIATE` 事务）仍是认领原子性的替代方案（A7 已建模，T95），与命名互斥锁不冲突：SQLite 管“认领的原子性”，命名互斥锁管“E 操作期间的执行互斥”，文件锁管“失锁即停与崩溃恢复”。三者职责不同，不互相替代。
- **未定事项（须 B 阶段定、C 阶段静态检查核对，见第十节第 6 项）**：① 命名互斥锁的 `Global\` 与 `Local\` 前缀最终决定（取决于服务账户与会话模型）；② `WaitForSingleObject` 超时值（部署参数，须与真实 E 执行时间匹配）；③ `WAIT_ABANDONED` 后的恢复程序细节（恢复检查清单与人工上报路径）；④ 命名互斥锁与文件锁并行时，fencing 仍以文件锁为准的落地核对；⑤ Windows 下 `OpenProcess` 的权限模型（执行账户须有打开目标进程句柄的权限，否则 fail-closed 视为存活，可能导致死锁须人工恢复）。
- **声明**：Linux 模拟结果不能冒充 Windows 实际验收。A9 模拟证明的是模拟逻辑（互斥锁文件串行化、真实子进程竞争、收尾 fencing 复核、水位接入），不是 Windows 命名互斥锁、`OpenProcess`、进程异常退出回收的实际行为；Windows 正式实现须在 B→C 阶段落地后，在目标 Windows 环境上单独验收（D/E 阶段现场验收时核对），不得以 138/138 模拟通过代替。五项未定事项继续列出（与 A8 相同五项），不允许在没有实际依据时宣称已完成；T122 通过只能证明模拟中进程探活经过适配器，不能证明 Windows 生产实现已完成——此边界在报告与方案中写明，保留在 B/C 的设计与静态检查任务中（S36 延续，新增 S37 与 S38 挂钩，见第八节）。

## 七、阶段门与禁止重跑完整脚本（GT 新增 P0）

### 阶段门（与修订版调查报告第四节一致）

| 门 | 内容 | 准入条件 | 通过标准 | 批准方 |
|---|---|---|---|---|
| A | 纯模拟 | GT 任务书；不碰实际文件、不启动服务 | 技术调查报告 + 模拟 138/138 + 最小修正方案，GT 独立审查通过 | GT 独立审查（本交付即 A9 修订） |
| B | 仅隔离验收脚本修正 | A 通过 + 凯哥明确批准 | 按本方案改登录认证相关行 + 入口模式重构；E 代码已移入 `run_stage_e()`；E 审批签名凭证验证、公钥信任根、审批原子认领、撤销链、水位链、run_id 分支落地；D 标记写入顺序与跨进程传递落地；**新增：锁覆盖整个 E 操作（释放最后）、续租线程与接管 fencing、WatermarkHistory 切换；A8 新增：安全收尾控制流（显式结果变量、无条件收尾）、初始化统一资源管理（外层 try/finally）、续租线程退出确认（alive/error）、续租与接管共用互斥锁、水位历史链接入 E 主流程、意向身份核验、平台存活判定适配器与 Windows 命名互斥锁设计落地；A9 再新增：收尾 fencing 复核与失锁操作边界、互斥锁身份核验删除、水位历史链锚点可写预检（S37 锚点五项核实）**；不改其他文件 | 凯哥批准后 Codex 本机执行 |
| C | 静态检查 | B 完成 | 第八节静态检查表全过（S1–S39，含新增 S37 锚点目录五项核实、S38 收尾 fencing 复核与互斥锁身份核验删除静态检查、S39 跨进程测试复核，以及已修订的 S30 水位历史链切换检查与 S31 异常形态统一检查） | GT 独立审查 |
| D | 认证验证（单独批准） | C 通过 + 单独批准 | 以 `--auth-only` 实际启动隔离实例，验证登录 + overview 授权结果符合预期；通过后即正常退出，不续跑 WAL/备份/恢复；保存 D 通过标记；归档证据 | 单独批准（凯哥 + GT） |
| E | WAL、备份及恢复测试（单独批准） | D 通过 + 单独批准 + D 通过标记存在 + **E 审批签名凭证有效** | 以 `--wal-restore` 执行 WAL TRUNCATE、独立复制、备份、恢复验证、`integrity_check`、再次启动；`run_stage_e()` 首行验证公钥信任根与 E 审批签名凭证（指纹不符、缺失、过期、无效、重复使用或内容不匹配即拒绝）与样本绑定；正式库前后对账一致 | 单独批准（凯哥 + GT） |

**硬规则**：任何阶段不得自动跨越下一阶段；D 通过不自动进入 E；任一阶段失败即停；失败后重跑须新方案、新窗口、新批准；第一次 S23 仍记 FAIL，不得追溯改写。

**执行层面的拆分办法**：D 阶段验证认证时，Codex 在本机以 `--auth-only` 执行到 overview 校验通过即正常退出（监督程序截止时间仍保留为第二层防护）；E 阶段另行批准后，再以 `--wal-restore` 按验收表执行 WAL/备份/恢复。拆分的具体执行命令与监督配置由 Codex 在 D 阶段方案中写明，交 GT 审查——本方案不预设执行命令，不替 Codex 写本机操作。

## 八、测试用例

### C 阶段静态检查（改完即做，不启动服务）

| # | 检查项 | 通过标准 |
|---|---|---|
| S1 | 全文 grep `login["token"]` | 0 命中（注释说明除外） |
| S2 | 全文 grep `session_token` | 不再作为凭据来源（已删除或只剩注释说明） |
| S3 | `Set-Cookie` 解析存在 | `extract_session_cookie` 被登录后调用，且只此一处提取；入参为 `getheaders()` 列表 |
| S4 | 请求头形态 | `request()` 的 `token=` 最终以 `Cookie: session=<值>` 发出（快照 L65 已证实，改名即可） |
| S5 | 源 pin | 带凭据请求的目标恒为 `127.0.0.1:18767`；无 `localhost`、无其他 host/port |
| S6 | 重定向 | 3xx 分支为显式拒绝、失败即停止（不依赖库默认行为） |
| S7 | Secure 规则 | 提取逻辑含 Secure 校验；带 Secure 即拒绝明文发送；生产源码未被加 Secure |
| S8 | 日志与落盘 | 无 `print`/日志含凭据或响应头原文；无文件写凭据；以 `-B` 运行 |
| S9 | 返回值适配 | `request()` 返回 `(body, headers)` 后，全部调用点已同步适配，无遗漏的旧解包 |
| S10 | 失败分支 | 每个断言失败均以非零退出，无静默吞错、无重试循环 |
| S11 | 阶段门 | L166–194 的 WAL/备份/恢复代码已移入 `run_stage_e()`；原位置无残留调用；方案中无“重跑完整脚本”的表述 |
| S12 | --auth-only 结构隔离（A3 新增） | `--auth-only` 分支在 overview 校验后 `return`，`return` 之后无 E 调用点；`run_stage_e()` 只在 `--wal-restore` 分支被调用一次 |
| S13 | E 入口自检与无 flag 拒绝（A3 新增） | `run_stage_e()` 首行自检模式与 D 通过标记；`argparse` 两 flag 互斥且必填，无 flag 或双 flag 均拒绝运行 |
| S14 | 逐条 HttpOnly（A3 新增） | 提取逻辑为逐条检查（无累计 OR 变量）；全文 grep 确认无 `session_httponly = ... or ...` 形态的累计逻辑 |
| S15 | E 审批签名凭证验证（A5 新增，A4 字段检查已废弃） | `run_stage_e()` 首行调用 `verify_e_approval()`；验证含 stage、approval_id、时间解析与时区（+08:00）、有效窗口、时间水位、未撤销、未用过、实例/D 标记/run_id 三方绑定、两份 Ed25519 签名真实验证（公钥只从基线取）；任一不符即拒绝；`--wal-restore` 不作审批依据；全文 grep 确认无“只查 approvers 字段”的旧形态 |
| S16 | E 审批凭证与信任材料加载（A5 新增） | `load_e_approval()` 读 `00-审批与基线/S23-E审批.json`，`load_approval_trust()` 读公钥基线/撤销/已用/水位四份文件；任一文件缺失或解析失败即拒绝，不默认通过；公钥绝不从凭证文件本身取 |
| S17 | D 标记六项核对（A5 新增，A4 四项已扩） | `verify_d_marker()` 逐项核对 stage/result/marker/instance/run_id/baseline_sha256 六项；全文 grep 确认无“只查 marker”的旧形态 |
| S18 | D 标记文件权限（A4 新增，方案检查） | `00-审批与基线/S23认证通过.json` 的 Owner 与 ACL 符合 DB-18 权限模型（仅执行账户与管理员可写）；标记内容绑定见第六节加固方向 |
| S19 | MODE/expected 显式参数（A5 新增，A4 MODE 检查已扩） | `run_stage_e()` 签名含 mode 与 expected 显式参数；`main()` 显式传参；全文 grep 确认 `run_stage_e` 内无读全局 `MODE`，模块无名为 `MODE` 的全局变量；`run_stage_e` 内无读模块级 `E_INSTANCE` / `E_D_MARKER_VALUE` |
| S20 | E 入口不生成验证用 marker（A5 新增，P0-2） | 全文 grep 确认 `run_stage_e()` 及其调用路径无 `uuid.uuid4()` 调用；E 模式不跑前段（不起实例、不登录、不插入样本行）；marker 只从 D 标记文件加载 |
| S21 | D 标记文件字段齐全（A5 新增，P0-2） | `save_d_pass_marker()` 写入的标记文件含 stage/result/marker/instance/run_id/baseline_sha256/date 七项；`expected_from_approval()` 由已验证签名的 E 审批组装期望上下文（先验签后组装） |
| S22 | D 标记写入顺序与水位文件权限（A5 新增，P0-3） | 全文 grep 确认 `save_d_pass_marker` 调用位于 try/finally 块之后，finally 内无 `save_d_pass_marker` 调用；`save_d_pass_marker` 用临时文件 + 原子改名，已存在标记拒绝覆盖；`S23-时间水位.json` 的 Owner 与 ACL 符合 DB-18 权限模型 |
| S23 | 公钥信任根指纹验证（A6 新增，P0-1） | `load_approval_trust()` 内先调 `load_trusted_fingerprints()`（指纹文件原始字节 SHA-256 与部署登记摘要比对）再组装信任对象；`run_stage_e()` 首行调 `verify_trust_root()`（公钥 SHA-256 须等于登记指纹，指纹集合规范摘要须等于加载时登记的基线摘要）；全文 grep 确认 `verify_e_approval()` 及其调用路径上无“跳过指纹验证”的分支；指纹文件与公钥文件不在同一可写目录（部署时核对路径） |
| S24 | 审批原子认领锁机制（A6 新增，A7 修订，P0-1/P0-2） | `run_stage_e()` 内 `acquire_claim_lock()` 在信任根与 D 标记核对之前调用；锁覆盖门禁、认领、全部五步 E 操作与安全收尾，`finally` 里最后释放（先停续租线程，再释放），全文 grep 确认 E 操作代码不在释放锁之后；`claim_approval()` 在锁内执行（核对锁归属 → 锁内重读 → 原子写认领记录 → 锁内更新镜像）；全文 grep 确认锁外无写已用记录的路径；`claim.lock` 与 `claims/` 目录的 Owner 与 ACL 符合 DB-18 权限模型 |
| S25 | 认领写入失败即停止（A6 新增，P0-2） | `claim_approval()` 写入失败即抛错，调用方拒绝执行 E；全文 grep 确认无“认领写入失败仍继续执行 E”的分支；`consumed.json` 镜像只作审计，授权判断不读它 |
| S26 | 撤销链与水位链文件权限及验证（A6 新增，P1-1、P1-2） | `S23-E审批撤销.json` 与 `S23-时间水位.json` 的 Owner 与 ACL 符合 DB-18 权限模型；`load_revocation_log()` 逐条核对 prev_hash、双人 revoked_by、双签名、entry_hash 与链头哈希；`load_watermark()` 缺失/损坏/篡改一律拒绝；全文 grep 确认无“只 `json.loads` 成 set/孤立时间值”的旧形态 |
| S27 | run_id 只在 D 分支生成（A6 新增，P1-3） | 全文 grep 确认 `run_id = "S23-RUN-" + uuid.uuid4().hex` 只出现在 `--auth-only` 分支内；`--wal-restore` 分支内无 `uuid.uuid4()` 调用；E 分支只从 D 标记与已验证审批加载 run_id |
| S28 | 续租真实调用与 fencing 复核（A7 新增，P0-1/P0-2） | 全文 grep 确认 `renew_lease` 除定义外至少有一处真实调用点（续租线程 `start_renewal` 内）；`run_stage_e()` 内每步 E 操作前有 `assert_fencing()` 调用；`release_lock` 核对 owner_pid + run_id + fencing 三项（全文 grep 确认无“只查 run_id”的旧形态）；`_lock_status` 区分 expired-dead 与 expired-live，expired-live 不得打破 |
| S29 | 接管无 TOCTOU（A7 新增，P0-2；A8 修订，P0-4/P1-1） | 全文 grep 确认接管路径无“读状态→`os.unlink`”两步形态；接管走互斥锁（`_mutex_acquire`/`_mutex_release`）+ 意向文件（`O_EXCL` 串行化）+ 原子换锁（`os.replace`）+ 写后重读核对 fencing；意向清理删前重读核对指纹、经改名到唯一垃圾名再删，绝不直接 unlink 意向路径本身；陈旧意向文件清理有明确时限（30 秒 / 5 秒未变）；`SQLiteClaimStore` 的认领在 `BEGIN IMMEDIATE` 事务内完成（`approval_id` 主键冲突即拒绝） |
| S30 | 水位历史链与锚点（A7 新增，P1；A8 修订，P1-1；A9 修订，P1-1） | `run_stage_e()` 内的水位调用点已切换为 `WatermarkHistory`（`load()` 同步处与 `advance()` 处，模拟 L1521/L1543；真实脚本的调用点切换在 B 阶段落地，本检查核对落地后的真实脚本）；历史文件只追加、seq 连续、value 严格递增；`load()` 逐条重算历史链与锚点链、两头逐项比对，并做 `.bak` 交叉核对（`.bak` 链头比当前链头还新即拒绝）；`.bak` 恢复须自身链完整且链头与锚点一致；`recover_temp()` 只清 `.tmp`、不碰 `.bak`；历史文件与锚点文件的 Owner 与 ACL 符合 DB-18 权限模型（锚点目录独立受保护）；`.bak` 三重回滚边界（回滚目标恰好等于 `.bak` 状态时交叉核对无法发现）已在方案中写明精确条件，防护责任在锚点目录 ACL（S37 五项核实）；`advance()` 推进前先验锚点可写，锚点不可写时拒绝且不产生半推进的历史记录 |
| S31 | 安全收尾控制流（A8 新增，P0-1） | 全文 grep 确认 `run_stage_e()` 的执行阶段内无 `return`（函数尾部按 error 返回除外），无 `except/else` 形态的收尾调用；`_safe_teardown()` 在执行阶段之后无条件执行一次；收尾失败且无原异常时以收尾失败拒绝，有原异常时保留原异常；`result` / `error` 为显式变量；`except StageRefused` 与 `except Exception` 两档齐全，顺序为子类在先 |
| S32 | 初始化统一资源管理（A8 新增，P0-2） | 全文 grep 确认 `acquire_claim_lock`、`_read_lock_fencing`、`start_renewal` 三处调用均在 `run_stage_e()` 的外层 try 内；`lock_acquired` / `renewer_started` 显式标志齐全；finally 只清理已真正取得的资源 |
| S33 | 续租线程退出确认（A8 新增，P0-3） | `stop_renewal()` 返回 `(alive, error)` 二元组；`run_stage_e()` 的 finally 里先取 alive/error 再决定是否释放锁；线程仍存活时不释放锁、不报告成功，标记 `lock_left_unreleased`；`LeaseRenewer.run()` 捕获 `BaseException` 并记入 `self.error`；全文 grep 确认无“`join(timeout=…)` 后直接释放锁”的旧形态 |
| S34 | 续租与接管共用互斥锁（A8 新增，P0-4） | `renew_lease()` 与 `_takeover_lock()` 的临界区均在 `_mutex_acquire` / `_mutex_release` 之间；互斥锁文件以 `O_EXCL` 创建、内容含 nonce 令牌、持有者已死且超 `MUTEX_STALE_SECONDS` 才可清理重建；续租替换前核对 owner/fencing、替换后重读核对 renew_nonce + fencing + owner/run_id；全文 grep 确认续租与接管无第二套互斥机制；三个测试钩子（`_pre_replace_barrier` / `_renew_write_hook` / `_intent_cleanup_hook`）只在模拟内存在，真实脚本落地时不得带入 |
| S35 | 平台存活判定唯一入口（A8 新增，P1-2） | 全文 grep 确认进程探活调用点唯一：Linux 模拟中 `os.kill(` 只出现 1 次且在 `_platform_alive()` 内；真实脚本中 `_platform_alive()` 函数体为 `OpenProcess` 句柄核对，其余代码只调本函数；`_holder_alive()` 只委托 `_platform_alive()`，不直接碰进程 API |
| S36 | Windows 正式实现（A8 新增，P1-2；A9 延续） | Windows 部署设计已定：存活判定 `OpenProcess`、执行互斥命名互斥锁（命名含 INSTANCE，`Global\`/`Local\` 前缀已定）、`WAIT_ABANDONED` 后先走恢复程序再重新取锁、fencing 仍以文件锁为准；五项未定事项（第十节第 6 项）已有明确责任人与定稿时限，不得以“Linux 模拟通过”代替 Windows 现场验收；五项未定事项继续列出（与 A8 相同五项），T122 通过只能证明模拟中进程探活经过适配器，不能证明 Windows 生产实现已完成 |
| S37 | 锚点目录五项核实（A9 新增，P1-1） | C 阶段现场核实五项：① 锚点目录 Owner、② 执行账户写入权限、③ 普通业务账户是否能够修改、④ 管理员权限边界、⑤ 备份和恢复时是否可能同时回滚锚点；锚点目录 ACL 是 `.bak` 三重回滚边界的最终防护，哈希链是防篡改证据、不是防篡改证明 |
| S38 | 收尾 fencing 复核与互斥锁身份核验删除（A9 新增，P0-1/P0-2） | 全文 grep 确认：`_safe_teardown()` 每步前有 fencing 复核调用；`_restore_config()` 写操作前有 fencing 再复核；失锁后 error 非空（以 `StageRefused` 拒绝，须人工恢复），不得报告成功；互斥锁删除只经 `_mutex_unlink_if_identity()`（全文 grep 确认 `os.unlink(self.mutex_path)` 只剩 1 处，即该函数内）；`_mutex_acquire()` 的过期回收与 `_mutex_release()` 都走该函数；创建仍用 O_EXCL；`_mutex_unlink_if_identity()` 内含 flock、inode 比对、重读核对 nonce/pid/at 三项 |
| S39 | 跨进程测试复核（A9 新增，P0-3） | 模拟测试复核：T127/T128/T132–T136 全部用 `multiprocessing` 真实子进程（`fork` 启动方式）+ `multiprocessing.Barrier` / `Event` / `Queue` 同步，全文 grep 确认跨进程测试无 `threading.Barrier` 冒充进程竞争；子进程测试一律设 `join` 超时 + `terminate` 兜底；验证跑后无残留子进程；Windows 命名互斥锁仍只列为设计，不得以 Linux 模拟通过代替 Windows 现场验收 |

### 模拟测试（修订版模拟 T01–T138，复跑即回归）

`S23-stageA9/s23_stageA9_simulation.py`（`python3 -B` 运行，138/138 通过，退出码 0，两遍除时间行外逐行一致）已实现修正后逻辑的参考行为；修正案落地后，把修正后的提取/传递逻辑与入口模式代入同一 mock 复跑，须仍为 138/138 通过：

**T01–T102 保留比对（实测，2026-12-02）**：A8 段 2,500 行、A9 段 2,511 行，difflib 相同比例 0.9954。差异全部在 T102 的 3 处替换块内（注释改写、断言改写、断言说明文字改写），T01–T101 测试本体逐行未变。准确表述：T01–T101 测试本体逐行未变；T102 仅断言改写，场景本体未变；改动理由见修订版调查报告第一节（三）P0-1 末尾。**T103–T122 保留比对（实测，2026-12-02）**：A8 段 664 行、A9 段 672 行，difflib 相同比例 0.9701。差异全部在 T113 的 2 处替换块内（注释改写、断言改写），T103–T112 与 T114–T122 测试本体逐行未变；T122 块（22 行）与 A8 逐行一致。模拟代码 `main()` 文案已改为 A9，范围声明改为 138/138。

| 用例 | 覆盖的修正点 |
|---|---|
| T01–T03 | 登录契约、Set-Cookie 提取、全链路（统一出口） |
| T04–T07 | 源 pin、端口无关、跨 host、重定向不跟随 |
| T08 | 无 Set-Cookie 即停止 |
| T09 | 旧逻辑复现（`KeyError: 'token'`、L65 `session_token` 错名 401） |
| T10–T13 | 日志、落盘、内存清理、输出脱敏 |
| T14–T19 | P1-2 六类异常（登录 302、缺 session、缺 HttpOnly、带 Secure、重复设置、overview 200 但授权不符预期） |
| T20–T23 | P0 D/E 确定性隔离（--auth-only 退出后 E 不可达、E 函数自检、D 标记门禁、门禁全开仍不执行 E 操作；A4 改：门禁全开须 D 标记 + E 审批双全） |
| T24–T25 | P1 逐条 HttpOnly（属性不一致即停止；两条都有 HttpOnly 可接受） |
| T26 | P0 无 flag 拒绝运行（不设默认全链条） |
| T02（修订） | getheader() 标准库合并语义对照 + 合并串有损性证明 |
| T27–T32 | P0 E 独立审批凭证（无 E 审批拒绝、错误实例拒绝、错误 D 标记拒绝、过期拒绝、双审批有效仅可通过门禁仍不执行 E 操作、auth-only 成功后计数器为零；A5 改：T28/T29/T38/T39 的凭证现为双人真实签名，拒绝发生在绑定或结构核对） |
| T33 | P1-2 MODE 作用域（旧形状报 NameError 对照；显式传参 mode=auth-only 拒绝、mode=wal-restore 门禁全开进入） |
| T34–T37 | P1-1 D 标记六项核对（旧标记重复使用、错误实例、标记篡改两种子情形、无效标记两种子情形；A5 改：核对由四项扩到六项） |
| T38–T39 | P0 E 审批凭证（批准人不全缺 GT 拒绝、stage 不是 E 拒绝；A5 改：凭证现为双人真实签名） |
| T40–T49 | P0 E 审批签名真实性 + P1 expected 统一（伪造 approvers 字段、伪造 approval_id、修改签名内容两种子情形、只有凯哥签名、只有 GT 签名、双签名有效仅可通过门禁、旧凭证重复使用、审批撤销后、时间无效或时区不一致四种子情形、expected 与实际实例不一致两种子情形） |
| T50–T54 | P0-2 D/E 两次独立运行 marker 一致性（两次独立进程完整衔接、E 自生成新 marker 拒绝、D 标记文件途中被改两种子情形、恢复库样本被换两种子情形、运行实例不一致） |
| T55–T60 | P0-3 D PASS 标记写入时机（finally 对账失败与登录失败无标记、服务停止失败无标记、配置恢复失败无标记、旧顺序对照证明 A4 顺序缺陷、全部成功后才写标记内容六项齐全、标记写入失败无有效标记） |
| T61–T67 | P0-1 公钥信任根（正确指纹通过、攻击者同时换公钥与审批自签自验被指纹拒绝、只换公钥被拒绝、指纹文件被改摘要不符被拒绝、指纹缺失被拒绝、双签名轮换通过且旧审批拒绝且单方签名轮换被拒绝、指纹检查先于验签且无指纹检查时攻击者验签会通过的对照实证） |
| T68–T76 | P0-2 审批原子认领（顺序二次认领被拒绝、8 个真实工作进程并发恰 1 个成功、8 线程并发恰 1 个成功、认领写入失败即停止且修复后可重新认领、过期锁可打破后认领成功、live 锁占用时后来者被拒绝且不破锁、认领后崩溃审批保持已用、认领前崩溃恢复后可重新认领、E 执行窗口内后来者取不到锁） |
| T77–T80 | P1-1 撤销清单（双人撤销链完整审批被拒绝、单方签名撤销日志验证失败、删一条记录断链被拒绝、改一条记录哈希不符被拒绝） |
| T81–T84 | P1-2 时间水位（水位文件损坏被拒绝、水位文件缺失被拒绝、残留 tmp 丢弃后用最后一次好记录、水位值被改链哈希不符被拒绝） |
| T85–T86 | P1-3 run_id 分支（D 生成一次、E 只加载 D 的 run_id、两端一致入口全开；E 被给 run_id 不符的审批被拒绝且生成计数仍为 1） |
| T87–T89 | P0-1 锁覆盖整个 E 操作（5 步 E 操作全程持锁、窗口内后来者被拒绝、收尾后才释放；中途失败即停、收尾三步执行、锁已释放、认领保持已用；两个不同有效审批同时启动 E：多进程，恰 1 执行 5 步、1 在取锁时被拒绝，共享日志只含一个 run_id） |
| T90–T95 | P0-2 租约与接管（续租线程真实调用、长 E 操作完成、不续租过期复核失败；租约过期但持有进程存活取锁拒绝；死进程过期锁接管成功、新 fencing = 旧 + 1、旧 fencing 复核即停、旧释放不动；8 恢复进程同时接管恰 1 成功；释放核对三项任一不符即不动；8 进程 SQLite 原子认领恰 1 成功） |
| T96–T101 | P1 水位历史链（删除最新历史记录被链头比对发现；重算旧记录回滚：伪造链哈希自洽、抓住它的只是锚点；旧 .bak 冒充当前水位被拒绝；篡改锚点两种子情形被拒绝；崩溃恢复：有效 .bak 恢复成功、过期 .bak 拒绝回滚；推进追加、seq 连续、值严格递增、时间倒退拒绝） |
| T102 | P0-1/P0-2 失锁即停（**A9 改断言**，见修订版调查报告第一节（三）P0-1 末尾：E 执行中途锁被他人接管 → 下一步 fencing 复核即停、剩余阶段不执行；收尾按失锁分支处理：停实例与只读对账执行、恢复配置跳过、对账结论记不可信；原异常仍为 E 阶段 fencing 拒绝；认领保持已用、释放未动别人的锁） |
| T103 | P0-1 成功路径收尾三步（成功完成五步后，收尾 `['停实例', '恢复配置', '正式库对账']` 全部执行、锁已释放） |
| T104 | P0-1 收尾先于释放（收尾与释放的顺序为 `['teardown', 'release']`） |
| T105 | P0-1 五个失败位置逐个注入（5 个 E 操作位置逐个注入 StageRefused，每次都收尾并释放） |
| T106 | P0-1 普通 RuntimeError 进收尾（普通异常进收尾、原类型保留、锁已释放） |
| T107 | P0-1 收尾失败不返回成功（收尾失败即拒绝、操作已执行但不报成功、锁已释放） |
| T108 | P0-1 收尾失败不掩盖原异常（原异常保留、收尾失败已记录、锁已释放） |
| T109 | P0-2 取锁后读 fencing 失败无遗留锁（注入读失败，锁文件被统一 finally 释放，run 拒绝且 `lock_left_unreleased` 为假） |
| T110 | P0-2 续租启动失败无遗留锁（注入启动失败，同样无遗留锁） |
| T111 | P0-3 续租线程 OSError 由主线程上报（线程异常由主线程上报、不报成功、锁已释放） |
| T112 | P0-3 续租线程卡在写入阶段不释放锁（线程卡住即不释放锁、不报成功；放开后退出、可人工释放） |
| T113 | P0-1 收尾期间锁被偷（**A9 改断言**，GT 第七轮明确否决 A8 取舍：释放前复核发现锁已易主、不动他人锁、如实记录 `lock_release_failed`；新断言：结果为拒绝/须人工恢复、他人锁完好、恢复配置未执行、只读对账已执行但记为不可信） |
| T114 | P0-4 屏障同步续租与接管竞争（恰一个获胜、锁一致、互斥锁无残留；获胜方为接管，新 fencing = 2） |
| T115 | P0-4 旧持有者不得替换新锁（旧续租被拒绝、新锁原样保留） |
| T116 | P0-4 续租前后验证 fencing（续租不改 fencing、复核通过、租约延长） |
| T117 | P1-1 历史链接入 E 主流程（E 成功推进 seq=1，双链头一致） |
| T118 | P1-1 历史回滚 E 计数为零（历史回滚即拒绝、E 计数为零、审批未认领） |
| T119 | P1-1 锚点回滚 E 计数为零（锚点回滚即拒绝、E 计数为零、审批未认领） |
| T120 | P1-1 历史与锚点同时回滚到一致旧状态（`.bak` 交叉核对拒绝、E 计数为零：备份比当前历史更新，疑似历史与锚点同时回滚） |
| T121 | P1-1 意向清理读删竞态（有干扰时新意向完好、无干扰时陈旧意向删除） |
| T122 | P1-2 存活判定只经过平台适配器（进程探活调用点唯一 `_platform_alive`，适配器行为正确） |
| T123 | P0-1 步间失锁（锁在收尾第 1 步与第 2 步之间被偷：恢复配置跳过、只读对账不可信、拒绝并报人工恢复、他人锁完好） |
| T124 | P0-1 收尾前失锁（E 五步完成、收尾开始前已被偷：只执行按 PID 停本实例 + 只读对账，恢复配置不执行、最终拒绝） |
| T125 | P0-1 恢复配置中途失锁（钩子：写操作恰好一次且不覆盖新持有者的值，以新持有者配置值未被改写为断言、最终拒绝） |
| T126 | P0-1 未失锁回归（三步全部执行且最终成功，保证正常路径不被新逻辑破坏） |
| T127 | P0-1/P0-3 跨进程收尾中途偷锁（真实子进程偷锁，父进程按失锁分支处理，偷锁子进程 PID 即为锁的持有者） |
| T128 | P0-2 多进程同抢过期互斥锁（4 个真实子进程：恰 1 成功、其余失败且无人删掉胜者的锁） |
| T129 | P0-2 旧读数删除失败（A 回收建新锁后 B 按旧读数删必须失败、A 的新锁完好；B 重试超时拒绝） |
| T130 | P0-2 释放竞态（按旧读数释放返回 `False`、他人锁完好） |
| T131 | P0-2 持有者崩溃恢复（SIGKILL 后经身份核验删除路径成功回收；存活但过期时不得打破） |
| T132 | P0-3 屏障同步续租与接管（两个独立工作进程：恰 1 获胜，锁文件一致） |
| T133 | P0-3 回收后 E 进入（回收后紧接着的续租/接管仍只能有一方进入 E 临界区） |
| T134 | P0-3 持有者崩溃时的 E 层恢复（子进程持认领锁后 SIGKILL，父进程恢复，新 fencing = 2） |
| T135 | P0-3 释放失败后的恢复（释放返回 `False` 后如实上报、锁留待人工恢复；随后可回收重取、不永久死锁） |
| T136 | P0-3 进程级旧持有者不得覆盖新锁（锁被接管换新后，旧 run_id 调 `renew_lease` 须拒绝、锁不变） |
| T137 | P1-1 .bak 三重回滚边界（构造历史 = 锚点 = .bak 的一致旧状态，验证 `load()` 按设计无法检出；断言“边界行为与文档一致”，不是“边界不存在”） |
| T138 | P1-1 锚点不可写时推进拒绝（锚点路径不可写，`advance()` 拒绝且历史文件字节不变，无半推进记录） |

**模拟运行实测（已亲自跑过，如实记录）**：验证跑四遍——第一遍 2026-12-02 15:24:27 CST 136/138、退出码 1（T133 测试断言下标 bug + T134 子进程 `Queue` 投递竞态，见修订版调查报告第六节第 16 项；修复后第二遍 2026-12-02 15:28:06 CST、第三遍 2026-12-02 15:31:16 CST、第四遍 2026-12-02 15:34:28 CST 均为 138/138、退出码 0；Python 3.12.3，每遍约 3 分 2 秒）。第二遍与第三遍除时间行外逐行一致，差异 4 行：T114 行（墙钟时间戳与接管工作进程 PID）、T128 行（获胜子进程 PID）、T132 行（墙钟时间戳、PID 与 renew_nonce）、T133 行（获胜进程 run_id：RACE-2 vs RACE-0）——均为时变内容（时间戳、进程 PID、哪一个子进程恰好获胜），不变量（恰 1 获胜、锁一致、无残留）四遍均成立，不是测试结果差异；其余全部行完全一致。第四遍与第三遍逐行 diff 仅 3 处差异：时间行、T114 行、T128 行、T132 行（同样是时变内容；T133 本轮获胜者与第三遍相同，无差异）。假 token 字面量四遍均为 0 命中；验证跑后 `ps` 复核无残留 `s23_stageA9` 进程。本段记录保留首次 136/138 的失败过程，不删、不改。

**证据边界**：本模拟建模的是 MockScriptRun，不是实际修改后的 `run_s23_once.py`；138/138 证明模拟逻辑，不能升级为真实脚本安全验收通过。真实脚本的 argparse 分发、finally 执行顺序、E 审批机制、真实 overview 字段均尚未实际验证，须在 B→C→D/E 中逐项验证。新增建模边界（A6）：多进程并发测试（T69）建模的是真实操作系统进程，但认领存储在临时目录，不是真实部署目录；撤销链与水位链建模的是文件格式与验证逻辑，不是真实部署目录的访问控制；run_id 分支测试（T85–T86）建模的是分发逻辑，不是真实 argparse 执行；指纹加载测试（T64–T65）建模的是指纹文件完整性核对，不是真实部署时登记摘要的传递链路。新增建模边界（A7）：多进程竞争测试（T89、T93、T95）建模的是真实操作系统进程，但锁与认领存储在临时目录，不是真实部署目录；续租线程（T90）的续租次数受线程调度影响，断言只要求不少于 2 次、输出文案不含具体次数（两遍输出除时间行外逐行一致已验证）；`os.kill(pid, 0)` 存活核对建模的是判定本身，Windows 真实脚本改走 `OpenProcess`；水位历史链（T96–T101）建模的是文件格式与验证逻辑，不是真实部署目录的访问控制，锚点目录 ACL 仍是最终边界；`WatermarkHistory` 在 A7 尚未接入 `run_stage_e()`（旧 `WatermarkStore` 调用点仍在），A8 已接入模拟主流程（T117–T120），真实脚本的调用点切换仍是 B 阶段落地步骤，须 C 阶段静态检查核对（S30）。新增建模边界（A8）：屏障同步竞争测试（T114）建模的是两个线程在同一进程内进入临界区前的会合，不是两个真实操作系统进程的竞争，跨进程的互斥语义由 `O_EXCL` 创建的原子性保证，不由屏障保证；测试钩子（`_pre_replace_barrier` / `_renew_write_hook` / `_intent_cleanup_hook`）只在模拟内存在，真实脚本落地时不得带入；互斥锁文件 `claim.lock.mutex` 建模的是 Linux 文件系统语义，Windows 正式环境走命名互斥锁（见第六节），两者不等价；续租线程卡住测试（T112）建模的是钩子阻塞，不是真实磁盘故障；`.bak` 交叉核对的残留限制已写明（见第九节第 28 项）。新增建模边界（A9）：收尾 fencing 复核测试（T102、T113、T123–T127）建模的是 `run_stage_e()` 与 `_safe_teardown()` 的 Python 控制流（fencing 复核、异常分支、失锁分支），不是真实脚本的 argparse 分发与 finally 真实执行顺序；互斥锁身份核验删除测试（T128–T131、T133、T135）建模的是文件互斥锁 + `flock` 的语义（Linux 模拟环境，`fcntl`），不是真实部署目录的锁文件 Owner 与 ACL，也不是 Windows 命名互斥锁的内核对象语义；跨进程测试（T127/T128/T132–T136）用 `multiprocessing` 真实子进程（`fork` 启动方式）+ 进程间屏障同步，建模的是协作进程间的互斥语义与身份核验逻辑，不是 Windows 命名互斥锁的内核对象语义；T114/T115 同进程线程测试保留作局部模拟证据，不冒充跨进程证明；水位历史链边界（T137–T138）建模的是文件格式、验证逻辑与 E 主流程调用点，不是真实部署目录的访问控制；`.bak` 三重回滚边界（回滚目标恰好等于 `.bak` 状态时无法发现）按设计无法检出，防护责任在锚点目录 ACL（S37 五项核实）；`advance()` 的锚点可写预检只能关闭“锚点确定不可写”这一确定情形，不是 TOCTOU 证明；T113 的“E 已成功仍报告成功”旧取舍已被 GT 第七轮明确否决，A9 已改写（见第九节第 27 项）。

### D 阶段真实验证（须单独批准，当前未批准）

按第七节阶段门：以 `--auth-only` 实际启动验证登录和 overview，核对 overview 授权结果符合测试实例预期（字段形态以真实 `overview_stats()` 输出为准，见第九节）；**只验证认证，通过后即正常退出，不续跑 WAL/备份/恢复**；保存 D 通过标记；E 阶段另行审批。登录未真正成功时 overview 会 401——这是正确的失败信号，不得绕过。

## 九、风险与回滚

| # | 风险 | 对策 |
|---|---|---|
| 1 | diff 按描述重构，行号/上下文可能与源码不符 | 已解决：本次 diff 已按快照原文逐行核对；应用前仍以快照为准复核一次 |
| 2 | `request()` 的 `token=` 可能发为 Bearer 而非 Cookie | 已解决：快照证实发为 `Cookie: session_token=<值>`，改名即可 |
| 3 | Set-Cookie 可能含 `Secure` | 已解决：快照证实无 `Secure`；带 Secure 时拒绝明文发送的规则已写入（P0-2、T17） |
| 4 | 登录未真正成功（GT 假设③） | 已解决：假设③不成立，登录失败是非 200；overview 401 即停止，不得换字段猜测 |
| 5 | 直接重跑完整脚本 | **新增 P0，已落实为代码结构**：`--auth-only` 与 `--wal-restore` 是互斥分支，E 代码只在 wal-restore 分支内；无 flag 拒绝运行；E 另设独立入口 + D 标记门禁 + E 审批签名凭证验证 |
| 6 | overview 成功字段待确认 | 仍待确认；D 阶段核对授权结果时以真实字段为准，不得以占位字段代核 |
| 7 | 阶段越级 | B/C/D/E 按门走；任一失败即停，不自动进入下一阶段；A9 通过也不等于批准 B/D/E |
| 8 | 追溯改写 | 第一次 S23 仍记 FAIL；修正后走新方案、新窗口、新批准 |
| 9 | D 通过标记被伪造或错用 | 标记只由 `--auth-only` 成功运行写入，含 stage/result/marker/instance/run_id/基线摘要六项；`run_stage_e()` 首行六项逐项核对（T34–T37、T52、T54 证明）；标记本身不是批准，E 仍须单独批准；加固方向见第六节 |
| 10 | `--auth-only` 的 `return` 绕过 `finally` 的基线核对 | 不成立：Python 的 `try` 内 `return` 仍执行 `finally` 块；A5 已取消 try 内 early return（互斥分支结构），finally 两种模式都执行；模拟 T20、T32 证明基线核对已执行 |
| 11 | E 审批凭证缺失、过期、伪造或被错用 | **A5 P0，已落实为签名验证**：`run_stage_e()` 首行验证签名凭证——stage、approval_id、时间与时区、有效窗口、水位、未撤销、未用过、三方绑定、双人 Ed25519 签名真实验证，任一不符即拒绝（T27–T31、T38、T39、T40–T49 证明）；凭证签发属 E 阶段批准动作，A 阶段不签发真实凭证；私钥永不进项目、永不由待执行脚本生成 |
| 12 | `run_stage_e()` 读全局 `MODE` 报 NameError | **A4 P1-2，已修正**：签名改为显式参数，`main()` 显式传参；旧形状复现 NameError 作对照（T33 证明）；A5 补充 expected 同样显式传参（T49 证明） |
| 13 | 模拟结果被误读为真实验收 | **必须说清**：138/138 证明模拟逻辑，不是真实脚本；真实批准人密钥注册、公钥信任根防篡改、并发审批认领、撤销记录真实持久化、真实脚本 Ed25519 落地、argparse 真实执行、finally 顺序、E 审批机制、真实 overview 字段均尚未实际验证；不得把模拟通过说成真实验收通过 |
| 14 | D/E 两次独立运行 marker 对不上 | **A5 P0-2，已落实为传递机制**：marker 只在 D 生成一次，随 D 标记文件传给 E；E 只加载不自生成；run_id 三方绑定；样本绑定重读恢复库样本行（T50–T54 证明） |
| 15 | D PASS 标记先写、finally 对账失败留错标记 | **A5 P0-3，已落实为新顺序**：全部清理与对账成功之后才写标记；五种失败路径均不留有效标记（T55–T57、T59、T60 证明；T58 旧顺序对照证明 A4 顺序缺陷） |
| 16 | 模拟的 Ed25519 参考实现被当成生产密码学用 | **必须说清**：模拟内是纯 Python RFC 8032 参考实现，只用于建模门禁逻辑；真实脚本落地必须用受检库（cryptography 的 Ed25519），禁止把参考实现当作生产密码学用 |

| 17 | 公钥被换后自签自验 | **A6 P0-1，已落实为指纹验证**：指纹来自独立受保护基线，E 入口先验指纹后验签；攻击者同时换公钥与审批仍被拒绝（T62、T67 证明）；但登记摘要的传递链路仍待部署时双人确认（第十节新增第 4 项） |
| 18 | 两个 E 进程同时认领同一审批 | **A6 P0-2，已落实为原子认领**：独占锁在整个 E 操作期间保持，锁内重读、原子写入；8 进程真实并发恰 1 个成功（T69 证明）；但真实部署目录的锁文件 Owner 与 ACL 须 C 阶段静态检查（S24–S25） |
| 19 | 锁遗留导致 E 永久阻塞 | **A6 已处理**：120 秒租约 + 过期可打破 + 空锁宽限期 + 无法解析拒绝；恢复程序打破过期锁、清理临时文件（T72、T75 证明）；租约时长须在 B 阶段按真实 E 执行时间复核 |
| 20 | 撤销记录/水位文件被删改 | **A6 P1-1、P1-2，已落实为哈希链**：删一条即断链、改一条即哈希不符（T79、T80、T84 证明）；但两文件的 Owner 与 ACL 须 C 阶段静态检查（S26）；水位重建基线须双批准 |
| 21 | `enforce_trust_root=False` 默认值被误读为“真实脚本也可关指纹验证” | **必须说清**：默认值只为 T01–T60 回归；真实脚本的指纹验证在 `load_approval_trust()` 内无条件执行，无开关（见修订版调查报告第三节第六项第 8 条） |
| 22 | 锁在真正执行 E 之前就释放 | **A7 P0-1，已落实为新顺序**：锁覆盖门禁、认领、全部五步 E 操作与安全收尾，`finally` 里最后释放；每步 E 操作前复核 fencing；两个不同有效审批同时启动 E 时恰 1 执行（T87–T89、T102 证明）；A6 的顺序缺陷已在修订版调查报告第一节写明并给出证据 |
| 23 | 续租无调用点、过期锁接管有竞态 | **A7 P0-2，已落实为续租线程 + 接管 fencing**：续租线程真实调用（T90 证明）；过期分已死亡可接管 / 仍存活不可打破两态（T91–T92 证明）；接管走意向文件串行化 + 原子换锁 + 写后重读核对（T93 证明）；释放核对三项（T94 证明）；SQLite 原子认领作替代方案（T95 证明）；Windows 命名互斥锁只给部署设计，不在 Linux 模拟内伪造 |
| 24 | 水位单条记录可被重算旧记录回滚 | **A7 P1，已落实为追加式历史链 + 独立锚点**：历史链与锚点链逐条重算、两头逐项比对；删最新记录、重算旧记录、旧 .bak 冒充、篡改锚点均被拒绝（T96–T99 证明）；崩溃恢复只认与锚点一致的 .bak（T100 证明）；旧 `WatermarkStore` 保留作回归对照；模拟主流程已切换（T117–T120），真实脚本的调用点切换仍是 B 阶段落地步骤（S30） |
| 25 | 成功路径收尾被 return 绕过 | **A8 P0-1，已落实为新控制流**：执行阶段不用 return，结果与异常记入显式变量；`_safe_teardown()` 在执行阶段之后无条件执行一次；普通异常同样进收尾；收尾失败不能伪装成功（T103–T108 证明）；C 阶段静态检查新增 S31（执行阶段内无 return、无 except/else 形态收尾） |
| 26 | 取锁后初始化失败遗留活动锁 | **A8 P0-2，已落实为统一资源管理**：取锁、读 fencing、启动续租全在外层 try/finally 内，任一步失败都走统一 finally 清理；`lock_acquired` / `renewer_started` 显式标志区分已取得的资源（T109–T110 证明）；C 阶段静态检查新增 S32 |
| 27 | 续租线程未真正退出就释放锁、旧线程覆盖新锁 | **A8 P0-3，已落实为退出确认**：`stop_renewal()` 返回 `(alive, error)`；线程仍存活时不释放锁、不报告成功，锁留待人工恢复；线程内任何异常由主线程检查上报（T111–T112 证明）；C 阶段静态检查新增 S33。**A9 改写（T113 旧取舍已被 GT 第七轮明确否决）**：A8 的“收尾期间锁被偷时 E 本身已成功仍报告成功、仅记录 `lock_release_failed`”不再成立。A9 新规则：收尾期间失锁即以 `StageRefused`（须人工恢复）拒绝，恢复配置未执行、只读对账记不可信、他人锁完好（T113 新断言、T123–T127 证明）；C 阶段静态检查新增 S38 |
| 28 | 续租与接管仍有竞态窗口、意向清理删错他人意向 | **A8 P0-4/P1-1，已落实为共用互斥锁 + 身份核验；A9 P0-2 再落实为互斥锁身份核验删除**：续租与接管临界区全程在 `claim.lock.mutex` 内串行化，写后检查之外另有写前原子所有权保护（T114–T116 证明）；互斥锁删除只经 `_mutex_unlink_if_identity()`（flock 内重读核对 nonce/pid/at 与 inode，全部一致才删；旧读数不能直接删；T128–T131、T133、T135 证明）；意向清理删前重读核对四项指纹、经改名到唯一垃圾名再删（T121 证明）；C 阶段静态检查新增 S34、S38。**残留限制（如实写出）**：P0-4 竞态在 Linux 下因存活核对几乎不可能发生——接管只打破 expired-dead 锁（持有进程已死亡），死亡进程的续租线程已不存在，能与接管竞争的只剩“持有进程刚死、续租线程尚未感知”的极窄窗口；互斥锁在误判死亡时仍能兜底（互斥锁内的二次确认会发现锁已被换）。身份核验删除只约束协作进程，非协作进程直接 `unlink` 仍可破坏，部署上靠目录 ACL 兜底。`.bak` 交叉核对的残留限制：回滚目标恰好等于 `.bak` 状态时本检查不触发，须靠锚点目录 ACL 兜底（T120 只覆盖“回滚到比 .bak 更早的状态”；T137 证明三重回滚边界行为与文档一致）；锚点目录的 Owner 与 ACL 由 C 阶段静态检查核对（S30、S37） |
| 29 | Linux 模拟结果被误读为 Windows 实际验收 | **必须说清**：138/138 证明模拟逻辑，不是 Windows 命名互斥锁、`OpenProcess`、进程异常退出回收的实际行为；Windows 正式实现须在 B→C 阶段落地后，在目标 Windows 环境上单独验收（D/E 阶段现场验收时核对），不得以模拟通过代替；C 阶段静态检查新增 S35–S36、S39 |
| 30 | 测试钩子被带入真实脚本 | **必须说清**：三个测试钩子（`_pre_replace_barrier` / `_renew_write_hook` / `_intent_cleanup_hook`）与 `renew_interval` 可调属性只在模拟内存在；真实脚本落地时不得带入钩子，`renew_interval` 改为部署参数（B 阶段定）；C 阶段静态检查新增 S34 核对 |
| 31 | T102 断言改写被误读为“偷改测试凑数” | **已如实记录，不是凑数**：T102 旧断言与 T113 旧断言是同一设计（失锁后仍恢复配置），GT 第七轮 P0-1 规则对两者一视同仁；程序比对证实 T01–T102 段除 T102 外逐行未变（见第八节）。改动理由、旧断言、新断言见修订版调查报告第一节（三）P0-1 末尾与 A8→A9 修订 Diff，交 GT 第八轮审查裁定 |
| 32 | `flock` 只在 Linux 模拟环境可用 | **必须说清**：身份核验删除用 `fcntl.flock`（Linux 模拟环境，Python 3.12.3）；Windows 真实脚本须把本函数换成命名互斥锁 + `OpenProcess` 落地，Linux 模拟结果不能冒充 Windows 实际验收（见第六节 Windows 小节） |
| 33 | 跨进程测试耗时与时变内容 | **已实测**：A9 每遍约 3 分 2 秒（A8 约 2 分钟；新增多进程测试所致）。T114、T128、T132、T133 行内嵌墙钟时间戳 / 工作进程 PID / 获胜者身份，是时变内容——两遍输出除时间行与这四行外逐行一致（见第八节）；不变量（恰 1 获胜、锁一致、无残留）四遍均成立 |

**回滚**：恢复 `run_s23_once.py` 修改前原文（Codex 在本机保留备份并记录哈希），重新走 A–C；回滚本身不构成“重跑失败测试”，重跑仍须新批准。

## 十、仍待确认后才能定稿的事项

1. `/api/overview` 成功响应的具体字段（修正后核对授权结果的依据；`overview_stats()` 输出不在已提供文件里）。
2. E 审批签名凭证的真实签发流程：私钥由凯哥、GT 各自在何处离线生成、公钥基线文件由谁在何时写入 `00-审批与基线/` 并登记 SHA-256、签名由批准人在何时以何种方式交付、批准时间与有效窗口由哪份批准文本定、approval_id 的编号规则；签发属 E 阶段批准动作，须凯哥 + GT 另行定，本修订只定凭证字段、规范载荷与验证逻辑。
3. D/E 跨进程传递机制的落地细节：D 标记文件的写权限（仅执行账户与管理员可写）、E 模式不跑前段的执行命令、恢复证据文件 `05-完整性验证/S23恢复结果.json` 的读取链路（E 模式下该文件由 D 运行产生，须确认文件仍在且未被后续运行覆盖）。

4. 公钥信任根的部署传递链路：部署登记摘要（`EXPECTED_DIGEST`）由谁在何时以何种方式写入部署环境、独立受保护基线目录（`PROTECTED_DIR`）的路径与 Owner/ACL 由谁设定、指纹文件由谁在何时生成并登记；须凯哥 + GT 在部署时双人确认，本修订只定指纹格式、加载顺序与验证逻辑。
5. 审批原子认领的部署参数：租约时长（本方案 120 秒）与真实 E 执行时间的匹配、锁文件与认领记录目录的 Owner/ACL、认领记录的保留期限与清理规则；须在 B 阶段按真实 E 执行时间复核、C 阶段静态检查（S24–S25）核对。
6. 锁租约与接管的部署参数：续租周期（本方案 LEASE_SECONDS//3）与真实 E 执行时间的匹配、续租线程的守护与异常上报方式、存活核对的 Windows 实现（`OpenProcess` 替代 `os.kill(pid, 0)`）、接管意向文件的清理时限（本方案 30 秒 / 5 秒未变）与部署目录的 Owner/ACL；Windows 命名互斥锁与 SQLite 原子事务二选一的最终决定（本方案只建模、不替部署定）；须在 B 阶段复核、C 阶段静态检查（S28–S29）核对。**A8 新增**：Windows 正式实现的五项未定事项（见第六节“Windows 正式环境锁机制设计”）：① 命名互斥锁的 `Global\` 与 `Local\` 前缀最终决定（取决于服务账户与会话模型，服务以 SYSTEM 身份运行时 `Global\` 命名空间可用）；② `WaitForSingleObject` 超时值（部署参数，须与真实 E 执行时间匹配）；③ `WAIT_ABANDONED` 后的恢复程序细节（恢复检查清单与人工上报路径）；④ 命名互斥锁与文件锁并行时 fencing 仍以文件锁为准的落地核对；⑤ `OpenProcess` 的权限模型（执行账户须有打开目标进程句柄的权限，否则 fail-closed 视为存活，可能导致死锁须人工恢复）。**A9 改**：T113 的旧取舍（收尾期间锁被偷时 E 已成功仍报告成功、仅记录 `lock_release_failed`）已被 GT 第七轮明确否决，A9 已改写为失锁后以 `StageRefused`（须人工恢复）拒绝，不再是待确认事项；互斥锁超时（本方案 5 秒）与陈旧时限（`MUTEX_STALE_SECONDS` = 10 秒）须在 B 阶段按真实 E 执行时间与部署目录 IO 复核；`_mutex_unlink_if_identity()` 的 `flock` 落地须在 Windows 下换成命名互斥锁 + `OpenProcess`（见第六节）。
7. 水位历史链的部署参数：历史文件与锚点文件的部署路径与 Owner/ACL（锚点目录须独立受保护，与历史文件不在同一可写目录）、历史文件的保留期限与归档规则、`.bak` 的保留期限与清理规则；须在 B 阶段定、C 阶段静态检查（S30）核对。**A8 新增**：`.bak` 交叉核对的残留限制（回滚目标恰好等于 `.bak` 状态时不触发）须靠锚点目录 ACL 兜底，锚点目录的 Owner/ACL 与 `.bak` 的保留期限一并在 B 阶段定。**A9 新增**：`.bak` 三重回滚边界的精确条件（回滚目标状态 == `.bak` 保存的状态）与锚点目录 ACL 最终防护边界已在方案中写明；C 阶段新增 S37 五项核实（锚点目录 Owner、执行账户写入权限、普通业务账户是否能够修改、管理员权限边界、备份和恢复时是否可能同时回滚锚点）；`advance()` 的锚点可写预检只能关闭“锚点确定不可写”这一确定情形，不是 TOCTOU 证明。
8. 异常形态的落地统一：模拟用 `StageRefused`（`FailStop` 子类）建模拒绝，本方案其余参考函数用 `RuntimeError`；真实脚本落地时二选一、全文统一，保持“子类先捕、父类后捕”的顺序；C 阶段静态检查核对（S31）。
9. T102 断言改写与跨进程测试的 Windows 等价边界：T102 的断言按 GT 第七轮 P0-1 规则与 T113 同步改写（改动理由、旧断言、新断言见修订版调查报告第一节（三）P0-1 末尾与 A8→A9 修订 Diff），交 GT 第八轮审查裁定；Linux 测试环境的进程模型（`multiprocessing` 子进程 + 文件互斥锁 + `flock`）与 Windows 命名互斥锁的等价边界是“协作进程间的互斥语义与身份核验逻辑”，不等价的是内核对象语义（命名互斥锁由内核管理、持有者死亡自动 abandoned；文件互斥锁靠过期 + 存活核对 + 回收），Windows 命名互斥锁仍只列为设计，不能冒充已实测（见第六节新增小节，C 阶段静态检查 S39 核对）。

其余事项（Set-Cookie 完整属性、`app.py` 与 `run_s23_once.py` 原文与行号、L65 实际角色、`token=` 头形态、登录失败业务形态、L166–194 E 段范围）均已按快照确认，见修订版调查报告第二节。

---
本方案未修改任何实际项目文件，未启动服务，未连接正式数据库，未重跑 S23，未执行 WAL、备份、恢复。模拟只用假 token `SESSION-TEST-PLACEHOLDER`，未输出任何真实凭据。模拟密钥均由固定测试种子派生，不是真实批准密钥。PROTECTED_DIR 与 EXPECTED_DIGEST 仍是待部署确认的参数（见第十节第 4 项）。`/api/overview` 真实响应字段仍待确认（见第十节第 1 项）。模拟证明的是模拟逻辑，不能升级为真实脚本安全验收通过。
