# S23 验收脚本最小修正方案（A7 修订版，GT 审查用）

| 项目 | 内容 |
|---|---|
| 修正对象 | D 盘隔离测试目录中的验收脚本 `run_s23_once.py`（仅此一文件） |
| 修正范围 | 只改登录认证相关行：`request()` L61–74（保留响应头 + `getheaders` 解析 + 统一安全出口 + Cookie 名 `session_token` 改 `session` + Secure 规则）、L161–162（登录取 Set-Cookie 的 session，overview 带 `Cookie: session=<值>`）；新增一个提取 helper（约 45 行，逐条 HttpOnly 检查）；**入口模式重构**：`--auth-only` / `--wal-restore` 双入口，E 代码 L166–194 移入 `run_stage_e()`，无 flag 拒绝运行；**A5 增**：`run_stage_e()` 签名改为显式参数传递（mode + expected，GT P1）、D 标记六项逐项核对（GT P1-1 + P0-2，run_id 与基线摘要）、E 审批签名凭证验证落地（GT P0，Ed25519 双人独立签名）、D 标记写入顺序改为全部清理与对账成功之后（GT 第二轮 P0-3）、marker 与 run_id 跨进程传递机制（GT 第二轮 P0-2，E 只加载不自生成）；**A6 增**（已保留）：公钥信任根（两把公钥分别登记可信 SHA-256 指纹，指纹来自独立受保护基线，E 入口先验指纹后验签，GT 第四轮 P0-1）、审批原子认领（独占锁在整个 E 操作期间保持，锁内重读、原子写入，GT 第四轮 P0-2）、撤销清单哈希链 + 双人确认（GT 第四轮 P1-1）、时间水位哈希链 + 原子写（GT 第四轮 P1-2）、run_id 只在 D 分支生成（GT 第四轮 P1-3）；**A7 增**：锁覆盖整个 E 操作（GT 第五轮 P0-1）、租约续租与接管 fencing（GT 第五轮 P0-2）、时间水位追加式历史链（GT 第五轮 P1） |
| 状态 | **未批准**。B 阶段待凯哥批准。本方案只供 GT 审查；落地须凯哥批准后由 Codex 在本机执行。**A7 通过也不等于批准 B，更不等于批准 D 或 E**（GT 多轮审查均特别强调） |
| 依据 | 快照源码（GitHub 固定提交 724910d8，`S23-stageA2/` 三份文件，MUSE 已独立复算 SHA-256）+ 修订版模拟验证（102/102 通过，退出码 0） |
| 关键变化 | 相对 A6 修订版的三处改动（GT 第五轮 A6 独立审查，2026-12-01 23:55 到达，A6 暂缓签署）：① P0-1 锁必须覆盖整个 E 操作（A6 的 `run_stage_e()` 在 `finally` 里先释放锁，然后才执行 WAL TRUNCATE、备份、恢复、integrity_check、再次启动服务，锁在真正执行 E 之前就释放了，与方案声称的“锁在整个 E 操作期间保持”不一致；改为取锁 → 门禁 → 认领 → 全部五步 E 操作 → 安全收尾 → `finally` 里最后释放锁，失败时先执行安全收尾再抛原异常，每步 E 操作前复核 fencing）；② P0-2 锁租约与接管安全（A6 的 `renew_lease()` 只有定义、无调用点；过期判断只看 120 秒 `lease_expires`、不查持锁进程是否存活；过期锁删除是“读状态→`os.unlink`”两步、存在 TOCTOU 竞态；改为续租线程真实调用、过期分“已死亡可接管 / 仍存活不可打破”两态、接管走意向文件串行化 + 原子换锁 + 写后重读核对 fencing、释放同时核对 owner_pid 与 run_id 与 fencing，另建模 SQLite 原子认领作为替代方案；Windows 命名互斥锁只给部署设计，不在 Linux 模拟内伪造）；③ P1 时间水位历史链（A6 的 `WatermarkStore` 只有单条记录，`load()` 只验当前记录自身 SHA-256、不验完整历史链、不与独立保存的最新链头比对，攻击者可重算较早时间的有效记录回滚；`recover_temp()` 只删残留临时文件、不实际恢复 `.bak`；改为追加式历史链 + 独立锚点链 + `.bak` 真实恢复验证）。A6 的五项修复全部保留，86 项测试（T01–T86）全部保留。其余 diff 仍按快照原文（`run_s23_once.py` 快照 207 行）逐行核对，行号与上下文以快照为准 |

## 一、前提与适用范围

1. **只改隔离验收脚本**，不碰 `app.py`、正式数据库、监督程序、启动安全门、备份脚本、测试流程与验收标准；E 代码只做位置移动（L166–194 移入 `run_stage_e()`），一行逻辑不改。
2. **第一次 S23 仍记 FAIL**。修正后不是“重跑失败的测试”，须按第七节阶段门（B→C→D→E）走新方案、新窗口、新批准。
3. **禁止直接重跑完整脚本**（GT 新增 P0，见第六节）：修正方案不提议重跑完整脚本；认证验证（D）与 WAL/备份/恢复（E）分属两道独立审批门；无 flag 时脚本拒绝运行。
4. **A7 新增三项只在 B 阶段落地**：锁覆盖整个 E 操作、租约续租与接管 fencing、时间水位追加式历史链，A 阶段只做技术方案、模拟代码和纯模拟测试（102/102），不落地、不签发真实凭证、不注册真实密钥。A6 新增五项（公钥信任根、审批原子认领、撤销清单哈希链、时间水位哈希链、run_id 分支）全部保留。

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
    旧 WatermarkStore 保留作回归对照，run_stage_e() 内的水位调用点
    在 B 阶段落地时切换为新类（见下“时间水位追加式历史链”末尾）。
    纵深防御：函数首行依次自检五项门禁，任一不满足即拒绝：
    ① 模式确为 --wal-restore；② 信任根（指纹验证）；③ D 通过标记
    六项逐项核对（A5 P0-2，见下）；④ E 审批签名凭证验证（A5 P0，
    见下）；⑤ 样本绑定。"""
    if mode != "wal-restore":
        raise RuntimeError("FAIL: E 入口要求 --wal-restore，停止")
    # A6 P0-2：独占锁在整个 E 操作期间保持（finally 释放）；锁内才
    # 能认领，锁外任何路径不得写已用记录。
    # A7 P0-1：锁覆盖整个 E 操作。顺序固定：取锁 → 启动续租 → 门禁 →
    # 认领 → 全部五步 E 操作 → 安全收尾 → finally 里最后释放锁。
    # A6 的顺序（finally 先释放、然后才执行 E 操作）是本轮修正的缺陷。
    claim_lock = acquire_claim_lock(d, expected["run_id"])  # 见下
    fencing = claim_lock["fencing"]
    renewer = start_renewal(d, expected["run_id"], fencing)  # 见下
    try:
        try:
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
            advance_watermark_history(d, datetime.now(  # A7 P1，见下
                timezone(timedelta(hours=8))))
            # 五步 E 操作全部在锁内执行；每步前复核 fencing（A7 P0-1/P0-2）：
            # 锁已易主或租约已过期即立即停止，不再执行剩余步骤。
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
        except Exception:
            # 失败时先执行安全收尾（停实例、恢复配置、正式库前后对账），
            # 再把原异常抛出去；收尾本身失败记入清单，不掩盖原异常。
            teardown_e(d, db)  # 见下
            raise
        else:
            teardown_errors = teardown_e(d, db)  # 成功路径同样收尾
            if teardown_errors:
                raise RuntimeError("E 安全收尾失败：%s"
                                   % ("；".join(teardown_errors),))
    finally:
        # 锁最后释放：所有 E 操作与安全收尾完成之后。先停续租线程，
        # 再释放；释放同时核对 owner_pid 与 run_id 与 fencing。
        stop_renewal(d, renewer)  # 先停续租线程，再释放锁
        release_claim_lock(d, claim_lock)  # 仅锁的持有者可释放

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
    - watermark：d/"00-审批与基线"/"S23-时间水位.json"（哈希链，见下）。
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
    os.unlink”两步、存在 TOCTOU 竞态。存活核对用 os.kill(pid, 0)
    （Windows 真实脚本改走 OpenProcess，见下）。锁时序用真实墙钟。"""
    lock_path = d / "00-审批与基线" / "claim.lock"
    ...  # 见模拟 DiskClaimStore.acquire_lock

def release_claim_lock(d, claim_lock):
    """A7 P0-2（GT 第五轮）：仅锁的持有者可释放——释放前同时核对
    owner_pid == 本进程、run_id 一致、fencing 一致（传入时）；任一
    不符即不动（不删别人的锁）。删除前用 open+fstat 与 os.stat 比对
    inode，防止读到删之间锁已被接管换新。A6 缺口（已核实）：修正方案
    声称“仅锁的持有者（owner_pid 与 run_id 一致）可释放”，但模拟
    release_lock 只核对 run_id、不核对 owner_pid——代码与注释不一
    致，A7 修齐。"""
    ...  # 见模拟 DiskClaimStore.release_lock

def claim_approval(d, approval_id, run_id, instance):
    """A6 P0-2：锁内原子认领——核对锁归属 → 锁内重读认领记录
    （fresh read）→ 原子写认领记录（临时文件 + fsync + os.replace）
    → 锁内更新已用镜像。认领写入失败即停止，不带未记录的已用状态
    执行 E。授权判断只读 claims/<approval_id>.json，不读镜像。"""
    ...  # 见模拟 DiskClaimStore.claim_approval

def advance_watermark(d, now):
    """A6 P1-2：水位前进（哈希链原子写）——只进不退；先备份旧记录
    再原子写入新记录；写失败即拒绝。A7 保留本函数作回归对照
    （T81–T84），run_stage_e() 内的水位调用点在 B 阶段落地时切换
    为 advance_watermark_history()（见下），切换本身须 C 阶段静态
    检查核对（新增 S30）。"""
    ...  # 见模拟 WatermarkStore.advance

def load_watermark(path):
    """A6 P1-2：水位加载 fail-closed——缺失、解析失败、链哈希不符
    一律拒绝（须双批准重建基线，不猜旧值）。A7 保留本函数作回归对照
    （T81–T84），新加载路径为 load_watermark_history()（见下）。"""
    ...  # 见模拟 WatermarkStore.load

def advance_watermark_history(d, now):
    """A7 P1（GT 第五轮）：时间水位追加式历史链前进——只进不退；
    先刷新 .bak（当前完整历史的副本），再依次追加历史行与锚点行；
    每行 seq 连续、value 严格递增、哈希链逐条链接；写失败即拒绝，
    不留半条记录。历史文件与锚点文件分别位于工作目录与独立受保护
    目录（见下）。"""
    ...  # 见模拟 WatermarkHistory.advance

def load_watermark_history(d, protected_dir):
    """A7 P1：水位历史链加载 fail-closed——历史链逐条重算、锚点链
    逐条重算、两头 seq/head_hash/value_iso 逐项一致；任一不符即拒绝
    （须双批准重建基线，不猜旧值）。"""
    ...  # 见模拟 WatermarkHistory.load

def recover_watermark_history(d, protected_dir):
    """A7 P1：水位历史链恢复——先清残留 .tmp；load() 通过即无事；
    load() 失败时 .bak 须自身链完整且链头与锚点一致才原子恢复，
    否则拒绝回滚（过期 .bak 不得冒充当前水位）。"""
    ...  # 见模拟 WatermarkHistory.recover

def renew_lease(d, run_id, fencing=None):
    """A7 P0-2：续租——仅锁 owner 可续；续租前先复核 fencing（锁已
    易主即拒绝，不替别人续）；新租约写唯一临时文件 + fsync +
    os.replace 原子落盘，写后重读核对 renew_nonce——nonce 不符说明
    写后锁又被换过，本次续租作废、立即停止。A6 缺口（已核实）：
    旧 renew_lease 只有定义、全文件无调用点，且旧实现是截断原位写，
    写之间锁被接管换新会被静默覆盖。"""
    ...  # 见模拟 DiskClaimStore.renew_lease

def start_renewal(d, run_id, fencing):
    """A7 P0-2：启动租约续租线程——持有锁期间每 LEASE_SECONDS//3
    调用一次 renew_lease()；续租失败即记错停表，由主流程在下一
    fencing 复核点发现并停止。daemon 线程，须由持有者在释放锁前
    显式 stop_renewal()。每次成功续租记 renew_count + 1（供测试
    断言续租真实发生）。"""
    ...  # 见模拟 DiskClaimStore.start_renewal / LeaseRenewer

def stop_renewal(d, renewer):
    """A7 P0-2：停止续租线程——置停表位并等待线程退出（最多 10 秒）；
    renewer 为 None 时不做任何事。释放锁前须先停表。"""
    ...  # 见模拟 DiskClaimStore.stop_renewal

def assert_fencing(d, run_id, fencing):
    """A7 P0-1/P0-2：E 操作每步前复核——锁文件当前内容须仍是本运行
    的 fencing（owner_pid / run_id / fencing 一致），且租约未过期；
    任一不符即本运行已失锁，立即停止——旧进程不能在失去锁后继续
    执行 E。"""
    ...  # 见模拟 DiskClaimStore._assert_fencing

def teardown_e(d, db):
    """A7 P0-1：E 安全收尾——停实例 → 恢复配置 → 正式库前后对账；
    每步失败记入清单、不中断其余步骤、不掩盖原异常；返回失败清单。
    成功路径与失败路径都执行（见 run_stage_e 的内层 try/except/else）。"""
    ...  # 见模拟 MockScriptRun._safe_teardown

def _takeover_lock(d, run_id):
    """A7 P0-2：接管过期死锁——意向文件 claim.lock.takeover 经
    O_EXCL 串行化 + 读锁摘要二次确认 + 唯一临时文件 + os.replace
    原子换锁 + 写后重读核对 fencing，任一步不符即放弃；新 fencing
    = 旧值 + 1。陈旧意向文件（超 30 秒或 owner 已死亡；解析失败的
    超 5 秒未变）可清理。"""
    ...  # 见模拟 DiskClaimStore._takeover_lock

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
- **证明**：模拟 T87（5 步 E 操作全程持锁、窗口内后来者被拒绝、收尾后才释放）、T88（中途失败即停、收尾三步执行、锁已释放、认领保持已用）、T89（两个不同有效审批同时启动 E：多进程，恰 1 执行 5 步、1 在取锁时被拒绝，共享日志只含一个 run_id）、T102（E 执行中途锁被他人接管 → 下一步 fencing 复核即停、剩余阶段不执行、收尾已执行、认领保持已用、释放未动别人的锁）。

### 租约续租与接管 fencing（A7 P0-2 新增）

**A6 缺口（已核实，见修订版调查报告第一节）**：全文件 grep 证实 `renew_lease` 只有 L1764 一处定义、零调用点；`_lock_status()`（L1681–1705）过期判断只有 `datetime.now(CST) >= lease → ("expired", owner)`，无存活检查；`acquire_lock`（L1707–1743）“读状态→`os.unlink`”两步非原子，`recover()`（L1879–1907）同样模式；`release_lock` 只查 run_id。

- **续租线程**：取锁后立即启动 `LeaseRenewer` 守护线程（`LEASE_SECONDS//3` 周期调用 `renew_lease`，失败记错停表），释放锁前显式停表；成功续租记 `renew_count`。`renew_lease` 本身原子 replace + `renew_nonce` 写后重读核对。
- **过期两态**：`_lock_status()` 增加 `expired-dead`（租约过期且持锁进程已死亡，可接管）与 `expired-live`（租约过期但持有进程仍存活，任何人不得打破）。存活核对用 `os.kill(pid, 0)`（Windows 真实脚本改走 `OpenProcess`，模拟内只建模判定本身）。
- **接管 fencing**：fencing token（单调递增整数，接管时旧值 + 1，新锁无旧值从 1 起）；接管走 `_takeover_lock()`——意向文件 `claim.lock.takeover` 经 `O_EXCL` 串行化 + 读锁摘要二次确认 + 唯一临时文件 + `os.replace` 原子换锁 + 写后重读核对 fencing，任一步不符即放弃；陈旧意向文件（超 30 秒或 owner 已死亡；解析失败的超 5 秒未变）可清理。
- **释放核对**：`release_lock` 核对 owner_pid + run_id + fencing（传入时），删除前用 `open`+`fstat` 与 `os.stat` 比对 inode；`_assert_fencing()` 每步复核（pid/run_id/fencing 一致且租约未过期）。
- **替代方案**：另建 `SQLiteClaimStore`（`BEGIN IMMEDIATE` 事务内认领 + 已用镜像，`approval_id` 主键冲突即拒绝）作为 GT 建议的替代方案并建模测试；Windows 命名互斥锁（`CreateMutex`）只在修正方案中给部署设计，Linux 模拟内不伪造实现。两种方案职责不同：SQLite 管“认领的原子性”，DiskClaimStore 的 fencing 锁管“E 操作期间的执行互斥”，不互相替代。
- **证明**：模拟 T90（续租真实调用、长 E 操作完成；不续租 2.5 秒后 fencing 复核失败）、T91（租约过期但持有进程存活 → 取锁拒绝）、T92（死进程过期锁接管成功、新 fencing = 旧 5 + 1、旧 fencing 复核即停、旧释放不动）、T93（8 个恢复进程同时接管同一过期死锁：恰 1 成功、7 拒绝，锁文件完好归属胜者）、T94（释放核对 owner_pid/run_id/fencing 任一不符即不动）、T95（8 进程 SQLite 原子认领：恰 1 成功、7 拒绝，认领与已用镜像一致）。

### 时间水位追加式历史链（A7 P1 新增）

**A6 缺口（已核实，见修订版调查报告第一节）**：`WatermarkStore` 单条记录；`_verify_record()`（L2052）只验本记录自身 SHA-256；`load()`（L2082）只调 `_verify_record`，不验全链、不比对独立链头；`advance()`（L2098）把旧记录写 `.bak`（普通写），全文件无任何代码读 `.bak`；`recover_temp()`（L2123）只删残留 `.tmp`；哈希是无密钥 SHA-256，攻击者可重算任意较早时间的有效记录。

- **新结构 `WatermarkHistory`**：历史文件 `S23-时间水位-历史.jsonl`（工作目录，只追加，记录 `{seq, value_iso, prev_hash, record_hash}`，seq 从 0 连续、value 严格递增）；锚点文件 `S23-时间水位-链头.jsonl`（独立受保护目录，同样只追加，记录 `{seq, head_hash, value_iso, prev_anchor_hash, anchor_hash}`）。
- **`load()` 全链验证**：历史链逐条重算、锚点链逐条重算、两头 seq/head_hash/value_iso 逐项一致；任一不符即拒绝。
- **`advance()`**：先刷新 `.bak` 再依次追加历史行与锚点行；`recover()` 清 `.tmp`，`load()` 通过即无事，失败时 `.bak` 须自身链完整且链头与锚点一致才原子恢复，否则拒绝。
- **旧类保留**：旧 `WatermarkStore` 类保留不动（T81–T84 回归用）；`run_stage_e()` 内的水位调用点在 B 阶段落地时切换为新类（调用点：`load()` 同步处与 `advance()` 处，见上 `run_stage_e()` 标注；切换本身须 C 阶段静态检查核对，新增 S30）。哈希链是防篡改证据、不是防篡改证明，锚点目录 ACL 仍是最终边界。
- **证明**：模拟 T96（删除最新历史记录 → 链头与锚点不一致拒绝）、T97（重算旧记录回滚：伪造链本身哈希自洽，`_verify_history` 能通过，抓住它的只是锚点）、T98（用旧 `.bak` 恢复成当前水位 → 拒绝）、T99（篡改锚点：改链头值 / 删最新锚点行均被拒绝）、T100（崩溃恢复：`.tmp` 清掉、推进中崩溃且 `.bak` 与锚点一致 → 从 `.bak` 恢复并通过；过期 `.bak` → 拒绝回滚）、T101（推进追加、seq 连续、值严格递增、时间倒退即拒绝）。

### 撤销清单与时间水位（A6 P1-1、P1-2 新增）

**A5 缺口（已核实，见修订版调查报告第一节）**：撤销清单只是普通 JSON（`load_approval_trust()` L461–462 只 `json.loads` 成 set）；时间水位只是普通 JSON（L468–470 只 `json.loads` 一个孤立时间值，`save_trust()` L476–478 只普通 `write_text`）。

- **撤销清单**：哈希链（`prev_hash` + `entry_hash`），每条须凯哥与 GT 双人签名；加载时逐条核对 prev_hash、双人 revoked_by、双签名、entry_hash 重算、链头哈希；任一不符即拒绝。撤销权限为双人确认（A5 方案“任一方撤销”的文字已修正为双人确认，与 E 审批双人签名的权限模型一致）。证明：T77–T80。
- **时间水位（A7 P1 已重构，见新增小节“时间水位追加式历史链”）**：A6 的单条记录哈希链（`value_iso` + `prev_hash` + `record_hash`）只验自身、不验全链、不比对独立链头，可被重算旧记录回滚；A7 改为追加式历史链 + 独立锚点链 + `.bak` 真实恢复验证。旧类保留作回归对照（T81–T84），新类证明为 T96–T101。

## 七、阶段门与禁止重跑完整脚本（GT 新增 P0）

### 阶段门（与修订版调查报告第四节一致）

| 门 | 内容 | 准入条件 | 通过标准 | 批准方 |
|---|---|---|---|---|
| A | 纯模拟 | GT 任务书；不碰实际文件、不启动服务 | 技术调查报告 + 模拟 102/102 + 最小修正方案，GT 独立审查通过 | GT 独立审查（本交付即 A7 修订） |
| B | 仅隔离验收脚本修正 | A 通过 + 凯哥明确批准 | 按本方案改登录认证相关行 + 入口模式重构；E 代码已移入 `run_stage_e()`；E 审批签名凭证验证、公钥信任根、审批原子认领、撤销链、水位链、run_id 分支落地；D 标记写入顺序与跨进程传递落地；**新增：锁覆盖整个 E 操作（释放最后）、续租线程与接管 fencing、WatermarkHistory 切换**；不改其他文件 | 凯哥批准后 Codex 本机执行 |
| C | 静态检查 | B 完成 | 第八节静态检查表全过（S1–S30，含新增 S28–S30 续租/接管/水位历史链检查） | GT 独立审查 |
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
| S29 | 接管无 TOCTOU（A7 新增，P0-2） | 全文 grep 确认接管路径无“读状态→`os.unlink`”两步形态；接管走意向文件（`O_EXCL` 串行化）+ 原子换锁（`os.replace`）+ 写后重读核对 fencing；陈旧意向文件清理有明确时限（30 秒 / 5 秒未变）；`SQLiteClaimStore` 的认领在 `BEGIN IMMEDIATE` 事务内完成（`approval_id` 主键冲突即拒绝） |
| S30 | 水位历史链与锚点（A7 新增，P1） | `run_stage_e()` 内的水位调用点已切换为 `WatermarkHistory`（`load()` 同步处与 `advance()` 处）；历史文件只追加、seq 连续、value 严格递增；`load()` 逐条重算历史链与锚点链、两头逐项比对；`.bak` 恢复须自身链完整且链头与锚点一致；`recover_temp()` 只清 `.tmp`、不碰 `.bak`；历史文件与锚点文件的 Owner 与 ACL 符合 DB-18 权限模型（锚点目录独立受保护） |

### 模拟测试（修订版模拟 T01–T86，复跑即回归）

`S23-stageA7/s23_stageA7_simulation.py`（`python3 -B` 运行，102/102 通过，退出码 0，两遍除时间行外逐行一致）已实现修正后逻辑的参考行为；T01–T86 与 A6 逐段一致（前 1,108 行完全一致、仅段尾结构行不同）；修正案落地后，把修正后的提取/传递逻辑与入口模式代入同一 mock 复跑，须仍为 102/102 通过：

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
| T102 | P0-1/P0-2 失锁即停（E 执行中途锁被他人接管 → 下一步 fencing 复核即停、剩余阶段不执行、收尾已执行、认领保持已用、释放未动别人的锁） |

**证据边界**：本模拟建模的是 MockScriptRun，不是实际修改后的 `run_s23_once.py`；102/102 证明模拟逻辑，不能升级为真实脚本安全验收通过。真实脚本的 argparse 分发、finally 执行顺序、E 审批机制、真实 overview 字段均尚未实际验证，须在 B→C→D/E 中逐项验证。新增建模边界（A6）：多进程并发测试（T69）建模的是真实操作系统进程，但认领存储在临时目录，不是真实部署目录；撤销链与水位链建模的是文件格式与验证逻辑，不是真实部署目录的访问控制；run_id 分支测试（T85–T86）建模的是分发逻辑，不是真实 argparse 执行；指纹加载测试（T64–T65）建模的是指纹文件完整性核对，不是真实部署时登记摘要的传递链路。新增建模边界（A7）：多进程竞争测试（T89、T93、T95）建模的是真实操作系统进程，但锁与认领存储在临时目录，不是真实部署目录；续租线程（T90）的续租次数受线程调度影响，断言只要求不少于 2 次、输出文案不含具体次数（两遍输出除时间行外逐行一致已验证）；`os.kill(pid, 0)` 存活核对建模的是判定本身，Windows 真实脚本改走 `OpenProcess`；水位历史链（T96–T101）建模的是文件格式与验证逻辑，不是真实部署目录的访问控制，锚点目录 ACL 仍是最终边界；`WatermarkHistory` 尚未接入 `run_stage_e()`（旧 `WatermarkStore` 调用点仍在），切换是 B 阶段落地步骤，须 C 阶段静态检查核对（S30）。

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
| 7 | 阶段越级 | B/C/D/E 按门走；任一失败即停，不自动进入下一阶段；A5 通过也不等于批准 B/D/E |
| 8 | 追溯改写 | 第一次 S23 仍记 FAIL；修正后走新方案、新窗口、新批准 |
| 9 | D 通过标记被伪造或错用 | 标记只由 `--auth-only` 成功运行写入，含 stage/result/marker/instance/run_id/基线摘要六项；`run_stage_e()` 首行六项逐项核对（T34–T37、T52、T54 证明）；标记本身不是批准，E 仍须单独批准；加固方向见第六节 |
| 10 | `--auth-only` 的 `return` 绕过 `finally` 的基线核对 | 不成立：Python 的 `try` 内 `return` 仍执行 `finally` 块；A5 已取消 try 内 early return（互斥分支结构），finally 两种模式都执行；模拟 T20、T32 证明基线核对已执行 |
| 11 | E 审批凭证缺失、过期、伪造或被错用 | **A5 P0，已落实为签名验证**：`run_stage_e()` 首行验证签名凭证——stage、approval_id、时间与时区、有效窗口、水位、未撤销、未用过、三方绑定、双人 Ed25519 签名真实验证，任一不符即拒绝（T27–T31、T38、T39、T40–T49 证明）；凭证签发属 E 阶段批准动作，A 阶段不签发真实凭证；私钥永不进项目、永不由待执行脚本生成 |
| 12 | `run_stage_e()` 读全局 `MODE` 报 NameError | **A4 P1-2，已修正**：签名改为显式参数，`main()` 显式传参；旧形状复现 NameError 作对照（T33 证明）；A5 补充 expected 同样显式传参（T49 证明） |
| 13 | 模拟结果被误读为真实验收 | **必须说清**：102/102 证明模拟逻辑，不是真实脚本；真实批准人密钥注册、公钥信任根防篡改、并发审批认领、撤销记录真实持久化、真实脚本 Ed25519 落地、argparse 真实执行、finally 顺序、E 审批机制、真实 overview 字段均尚未实际验证；不得把模拟通过说成真实验收通过 |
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
| 24 | 水位单条记录可被重算旧记录回滚 | **A7 P1，已落实为追加式历史链 + 独立锚点**：历史链与锚点链逐条重算、两头逐项比对；删最新记录、重算旧记录、旧 .bak 冒充、篡改锚点均被拒绝（T96–T99 证明）；崩溃恢复只认与锚点一致的 .bak（T100 证明）；旧 `WatermarkStore` 保留作回归对照，切换是 B 阶段落地步骤（S30） |

**回滚**：恢复 `run_s23_once.py` 修改前原文（Codex 在本机保留备份并记录哈希），重新走 A–C；回滚本身不构成“重跑失败测试”，重跑仍须新批准。

## 十、仍待确认后才能定稿的事项

1. `/api/overview` 成功响应的具体字段（修正后核对授权结果的依据；`overview_stats()` 输出不在已提供文件里）。
2. E 审批签名凭证的真实签发流程：私钥由凯哥、GT 各自在何处离线生成、公钥基线文件由谁在何时写入 `00-审批与基线/` 并登记 SHA-256、签名由批准人在何时以何种方式交付、批准时间与有效窗口由哪份批准文本定、approval_id 的编号规则；签发属 E 阶段批准动作，须凯哥 + GT 另行定，本修订只定凭证字段、规范载荷与验证逻辑。
3. D/E 跨进程传递机制的落地细节：D 标记文件的写权限（仅执行账户与管理员可写）、E 模式不跑前段的执行命令、恢复证据文件 `05-完整性验证/S23恢复结果.json` 的读取链路（E 模式下该文件由 D 运行产生，须确认文件仍在且未被后续运行覆盖）。

4. 公钥信任根的部署传递链路：部署登记摘要（`EXPECTED_DIGEST`）由谁在何时以何种方式写入部署环境、独立受保护基线目录（`PROTECTED_DIR`）的路径与 Owner/ACL 由谁设定、指纹文件由谁在何时生成并登记；须凯哥 + GT 在部署时双人确认，本修订只定指纹格式、加载顺序与验证逻辑。
5. 审批原子认领的部署参数：租约时长（本方案 120 秒）与真实 E 执行时间的匹配、锁文件与认领记录目录的 Owner/ACL、认领记录的保留期限与清理规则；须在 B 阶段按真实 E 执行时间复核、C 阶段静态检查（S24–S25）核对。
6. 锁租约与接管的部署参数：续租周期（本方案 LEASE_SECONDS//3）与真实 E 执行时间的匹配、续租线程的守护与异常上报方式、存活核对的 Windows 实现（`OpenProcess` 替代 `os.kill(pid, 0)`）、接管意向文件的清理时限（本方案 30 秒 / 5 秒未变）与部署目录的 Owner/ACL；Windows 命名互斥锁与 SQLite 原子事务二选一的最终决定（本方案只建模、不替部署定）；须在 B 阶段复核、C 阶段静态检查（S28–S29）核对。
7. 水位历史链的部署参数：历史文件与锚点文件的部署路径与 Owner/ACL（锚点目录须独立受保护，与历史文件不在同一可写目录）、历史文件的保留期限与归档规则、`.bak` 的保留期限与清理规则；须在 B 阶段定、C 阶段静态检查（S30）核对。

其余事项（Set-Cookie 完整属性、`app.py` 与 `run_s23_once.py` 原文与行号、L65 实际角色、`token=` 头形态、登录失败业务形态、L166–194 E 段范围）均已按快照确认，见修订版调查报告第二节。

---
本方案未修改任何实际项目文件，未启动服务，未连接正式数据库，未重跑 S23，未执行 WAL、备份、恢复。模拟只用假 token `SESSION-TEST-PLACEHOLDER`，未输出任何真实凭据。
