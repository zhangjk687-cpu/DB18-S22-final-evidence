# S23 验收脚本最小修正方案（A4 修订版，GT 审查用）

| 项目 | 内容 |
|---|---|
| 修正对象 | D 盘隔离测试目录中的验收脚本 `run_s23_once.py`（仅此一文件） |
| 修正范围 | 只改登录认证相关行：`request()` L61–74（保留响应头 + `getheaders` 解析 + 统一安全出口 + Cookie 名 `session_token` 改 `session` + Secure 规则）、L161–162（登录取 Set-Cookie 的 session，overview 带 `Cookie: session=<值>`）；新增一个提取 helper（约 45 行，逐条 HttpOnly 检查）；**入口模式重构**：`--auth-only` / `--wal-restore` 双入口，E 代码 L166–194 移入 `run_stage_e()`，无 flag 拒绝运行；**A4 增**：`run_stage_e()` 签名改为显式参数传递（GT P1-2）、D 标记四项逐项核对（GT P1-1）、E 独立审批凭证验证落地（GT P0） |
| 状态 | **未批准**。B 阶段待凯哥批准。本方案只供 GT 审查；落地须凯哥批准后由 Codex 在本机执行。**A4 通过也不等于批准 B，更不等于批准 D 或 E**（GT 第三轮特别强调） |
| 依据 | 快照源码（GitHub 固定提交 724910d8，`S23-stageA2/` 三份文件，MUSE 已独立复算 SHA-256）+ 修订版模拟验证（39/39 通过） |
| 关键变化 | 相对 A3 修订版的三处改动：① P0 E 独立审批凭证（D 通过标记不能代替 E 审批；缺失、过期或不匹配立即拒绝；--wal-restore 参数本身不是审批）；② P1 D 标记四项逐项核对（stage/result/marker/instance，任一不符即拒绝）+ 加固方向；③ P1 MODE 作用域修正（显式参数传递，不依赖隐式全局变量）。其余 diff 仍按快照原文（`run_s23_once.py` 快照 207 行）逐行核对，行号与上下文以快照为准 |

## 一、前提与适用范围

1. **只改隔离验收脚本**，不碰 `app.py`、正式数据库、监督程序、启动安全门、备份脚本、测试流程与验收标准；E 代码只做位置移动（L166–194 移入 `run_stage_e()`），一行逻辑不改。
2. **第一次 S23 仍记 FAIL**。修正后不是“重跑失败的测试”，须按第七节阶段门（B→C→D→E）走新方案、新窗口、新批准。
3. **禁止直接重跑完整脚本**（GT 新增 P0，见第六节）：修正方案不提议重跑完整脚本；认证验证（D）与 WAL/备份/恢复（E）分属两道独立审批门；无 flag 时脚本拒绝运行。

## 二、修正原则

- 最小改动：只动 `request()` L61–74、L161–162 两处 + 一个 helper + 入口模式重构；不改测试流程、不改验收标准、不改函数签名（除必须外）。
- 单一凭据来源：全脚本只用一个凭据变量，其值只能来自登录响应的 `Set-Cookie`。
- 显式行为：不用共享 CookieJar 自动携带，用显式 `Cookie` 请求头（可审计、可 pin 源）。
- 失败即停止：任一步失败以非零退出，不重试、不猜字段、不降级。
- 阶段门：认证验证与 WAL/备份/恢复拆成两个独立入口，各有各的批（见第六节、第七节）。
- 确定性隔离：D/E 的隔离不依赖监督程序的终止时机，只依赖代码结构（`return` 的位置与函数首行自检）。
- 显式参数：模式、标记、审批凭证一律显式传参，不读隐式全局变量（GT P1-2）。
- 审批凭证：D 通过标记只证明 D 跑过且通过，不能代替 E 审批；E 入口必须验证独立的 E 审批凭证（GT P0，见第六节）。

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

def run_stage_e(mode, d, db, marker, expected, e_approval):
    """E 段独立入口（只设计门禁，执行路径须单独批准）。
    A4 改（GT P1-2）：mode 作显式参数，不读 main() 的局部变量 MODE，
    不读任何隐式全局变量。
    纵深防御：函数首行依次自检三项门禁，任一不满足即拒绝：
    ① 模式确为 --wal-restore；② D 通过标记四项逐项核对（A4 P1-1）；
    ③ E 独立审批凭证验证（A4 P0，见下）。"""
    if mode != "wal-restore":
        raise RuntimeError("FAIL: E 入口要求 --wal-restore，停止")
    d_marker = load_d_pass_marker(d)  # 见下
    verify_d_marker(d_marker, marker, INSTANCE)  # 四项逐项核对，见下
    verify_e_approval(e_approval, marker, INSTANCE)  # E 独立审批凭证，见下
    within()
    ...  # WAL TRUNCATE + 断言（原 L169-175，一行逻辑不改）
    within()
    ...  # 复制备份/恢复 + digest 断言（原 L177-184）
    ...  # integrity_check + 样本比对 + 保存证据（原 L185-191）
    pair=start(); stop(pair)  # 再次启动服务（原 L192-193）

INSTANCE = "DB18-S23-ISOLATION-20261201"  # 本次项目实例（与批准文本一致）

def verify_d_marker(d_marker, marker, expected_instance):
    """A4 P1-1：D 通过标记四项逐项核对——stage / result / marker /
    instance，任一不符即拒绝（A3 代码只查了 marker，现予统一）。"""
    if not isinstance(d_marker, dict):
        raise RuntimeError("FAIL: D 通过标记无效，停止")
    if d_marker.get("stage") != "D":
        raise RuntimeError("FAIL: D 通过标记 stage 不是 D，停止")
    if d_marker.get("result") != "pass":
        raise RuntimeError("FAIL: D 通过标记 result 不是 pass，停止")
    if d_marker.get("marker") != marker:
        raise RuntimeError("FAIL: D 通过标记 marker 与本次运行不一致，停止")
    if d_marker.get("instance") != expected_instance:
        raise RuntimeError("FAIL: D 通过标记 instance 与本次项目实例"
                           "不一致，停止")

def verify_e_approval(e_approval, marker, expected_instance):
    """A4 P0：E 独立审批凭证验证。--wal-restore 参数本身不是审批。
    缺失、过期或不匹配立即拒绝执行 WAL、备份、恢复及 integrity_check。
    凭证文件：d/"00-审批与基线"/"S23-E审批.json"，由凯哥 + GT 对 E 阶段
    的明确批准签发（签发属 E 阶段批准动作，B/C 阶段只落地验证逻辑，
    不签发真实凭证）。"""
    if not isinstance(e_approval, dict):
        raise RuntimeError("FAIL: 无 E 审批凭证，拒绝执行 WAL/备份/恢复")
    if e_approval.get("stage") != "E":
        raise RuntimeError("FAIL: E 审批凭证 stage 不是 E，停止")
    if e_approval.get("instance") != expected_instance:
        raise RuntimeError("FAIL: E 审批凭证绑定的实例与本次项目实例"
                           "不一致，停止")
    if e_approval.get("d_marker") != marker:
        raise RuntimeError("FAIL: E 审批凭证绑定的 D 通过标记与本次运行"
                           "不一致，停止")
    approvers = e_approval.get("approvers") or []
    if "凯哥" not in approvers or "GT" not in approvers:
        raise RuntimeError("FAIL: E 审批凭证批准人不全（须凯哥 + GT），停止")
    if not e_approval.get("approval_id"):
        raise RuntimeError("FAIL: E 审批凭证缺少 approval_id，停止")
    now = datetime.now(timezone(timedelta(hours=8)))  # CST
    approved_at = datetime.fromisoformat(e_approval["approved_at"])
    expires_at = datetime.fromisoformat(e_approval["expires_at"])
    if now < approved_at or now >= expires_at:
        raise RuntimeError("FAIL: E 审批凭证不在有效窗口内（过期或未生效）")

def load_e_approval(d):
    """从批准目录读 E 审批凭证文件并解析为 dict；文件缺失返回 None
    （由 verify_e_approval 拒绝，不在此处默认通过）。"""
    path = d / "00-审批与基线" / "S23-E审批.json"
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))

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
    ...
    pair=None
    try:
        config.write_text(...)
        pair=start()
        ...  # 插入隔离样本行（L153-159 不变）
        login_body, login_headers = request("POST","/api/login",...)
        session_cookie = extract_session_cookie(login_headers)
        overview_body, _ov = request("GET","/api/overview",
                                     token=session_cookie)
        print("LIVE OVERVIEW",overview_body,flush=True)
        print("ISOLATED SAMPLE",marker,"company count",count,flush=True)
        # --auth-only：校验通过后即正常退出。return 在 try 内，
        # finally 块仍执行（停实例、恢复配置、正式库基线核对），
        # 但 run_stage_e() 在文本上位于 return 之后，结构上不可达。
        clear_session(session_cookie)
        if MODE == "auth-only":
            save_d_pass_marker(d, marker)  # 见下
            print("S23 AUTH PASS; no WAL/backup/restore executed",
                  flush=True)
            return 0
        # --wal-restore：唯一能到达 E 的路径。A4 改（GT P1-2）：MODE
        # 以显式参数传给 run_stage_e()，不依赖隐式全局变量；
        # E 审批凭证由 main() 从批准目录读入后显式传入。
        e_approval = load_e_approval(d)
        run_stage_e(MODE, d, db, marker, expected, e_approval)
    finally:
        if pair:
            stop(pair)
        config.write_bytes(original)
        end=source_state()
        save(d/"00-审批与基线"/"S23实际正式库后.json",end)
        assert source==end,"Formal database or sidecar changed"
        print("FORMAL BASELINE MATCH",end,flush=True)
    print("S23 CORE PASS; no production release authorized",flush=True)
```

要点：

- **确定性隔离不依赖终止时机**：`--auth-only` 的 `return 0` 在代码文本上位于 E 调用点之前；`return` 执行后控制流直接进 `finally`，E 代码不可达。监督程序的截止时间仍保留（第二层防护），但隔离本身由代码结构保证。
- **`finally` 块仍执行**：Python 的 `try` 内 `return` 仍执行 `finally`——停实例、恢复配置、正式库前后对账三项在两种模式下都做（模拟 T20 证明基线核对已执行）。
- **E 代码只做位置移动**：L166–194 的 WAL/备份/恢复/重启逻辑一行不改，只移入 `run_stage_e()`；原 L166 的 `stop(pair)` 不再需要（实例停在 `finally` 里；E 模式下实例本来就没在跑——D 运行结束时已停）。
- **D 通过标记**（`00-审批与基线/S23认证通过.json`，由 `--auth-only` 成功运行写入，字段：`{"stage": "D", "result": "pass", "marker": "<隔离样本 marker>", "instance": "DB18-S23-ISOLATION-20261201", "date": "2026-12-01"}`）：E 入口四项逐项核对（A4 P1-1：stage/result/marker/instance，任一不符即拒绝）。**标记不是批准**：标记只证明 D 跑过且通过；E 的真实执行仍须单独批准（凯哥 + GT）。
- **E 独立审批凭证**（A4 P0，`00-审批与基线/S23-E审批.json`）：字段 `{"stage": "E", "instance": "DB18-S23-ISOLATION-20261201", "d_marker": "<本次 D 标记值>", "approvers": ["凯哥", "GT"], "approved_at": "<批准时间 ISO>", "expires_at": "<有效期止 ISO>", "approval_id": "E-APPROVAL-20261201-001"}`。`run_stage_e()` 首行验证：缺失、stage 不是 E、实例不匹配、D 标记不匹配、批准人不全、无 approval_id、时间无法解析、不在有效窗口内，任一情形即拒绝。`--wal-restore` 参数本身不是审批。落地时须补 `import json` 与 `from datetime import datetime, timezone, timedelta`，C 阶段静态检查核对。
- **D 标记加固方向（只做方案、不落地实现）**：标记当前只是普通 JSON 文件，可被任何能写该目录的进程复制或改写。加固方向：① 沿用 DB-18 权限模型收紧 `00-审批与基线/` 的 ACL，仅执行账户与管理员可写（C 阶段静态检查 S18 核对 Owner 与 ACL）；② 标记内追加本次运行的正式库基线摘要（`source_state()` 前后对账的 digest）与样本 marker 的绑定关系，复制到其他运行或实例的标记因基线摘要不符而失效；③ 标记内 `date` 须与批准窗口日期一致，过期窗口的标记不得复用；④ 远期：由批准方对标记内容做签名（如 HMAC，密钥由批准方持有），`run_stage_e()` 验签后才认，密钥管理与签发流程须凯哥 + GT 另行定，不在本修订内实现。
- **`within()` 窗口检查保留**：E 段内两处 `within()` 不动；D 模式在登录前同样受批准窗口约束（窗口由批准文本定，不在本方案内改）。

## 七、阶段门与禁止重跑完整脚本（GT 新增 P0）

### 阶段门（与修订版调查报告第四节一致）

| 门 | 内容 | 准入条件 | 通过标准 | 批准方 |
|---|---|---|---|---|
| A | 纯模拟 | GT 任务书；不碰实际文件、不启动服务 | 技术调查报告 + 模拟 26/26 + 最小修正方案，GT 独立审查通过 | GT 独立审查（本交付即 A3 修订） |
| B | 仅隔离验收脚本修正 | A 通过 + 凯哥明确批准 | 按本方案改登录认证相关行 + 入口模式重构；E 代码已移入 `run_stage_e()`；不改其他文件 | 凯哥批准后 Codex 本机执行 |
| C | 静态检查 | B 完成 | 第八节静态检查表全过（S1–S14） | GT 独立审查 |
| D | 认证验证（单独批准） | C 通过 + 单独批准 | 以 `--auth-only` 实际启动隔离实例，验证登录 + overview 授权结果符合预期；通过后即正常退出，不续跑 WAL/备份/恢复；保存 D 通过标记；归档证据 | 单独批准（凯哥 + GT） |
| E | WAL、备份及恢复测试（单独批准） | D 通过 + 单独批准 + D 通过标记存在 + **E 独立审批凭证有效** | 以 `--wal-restore` 执行 WAL TRUNCATE、独立复制、备份、恢复验证、`integrity_check`、再次启动；`run_stage_e()` 首行验证 E 审批凭证（缺失、过期或不匹配即拒绝）；正式库前后对账一致 | 单独批准（凯哥 + GT） |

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
| S15 | E 审批凭证验证（A4 新增） | `run_stage_e()` 首行调用 `verify_e_approval()`；验证含 stage、实例、D 标记绑定、双批准人、approval_id、有效窗口六项；缺失、过期或不匹配即拒绝；`--wal-restore` 不作审批依据 |
| S16 | E 审批凭证文件加载（A4 新增） | `load_e_approval()` 读 `00-审批与基线/S23-E审批.json`；文件缺失返回 None（由验证拒绝，不默认通过）；解析失败即拒绝，不猜字段 |
| S17 | D 标记四项核对（A4 新增） | `verify_d_marker()` 逐项核对 stage/result/marker/instance 四项；全文 grep 确认无“只查 marker”的旧形态 |
| S18 | D 标记文件权限（A4 新增，方案检查） | `00-审批与基线/S23认证通过.json` 的 Owner 与 ACL 符合 DB-18 权限模型（仅执行账户与管理员可写）；标记内容绑定见第六节加固方向 |
| S19 | MODE 显式参数（A4 新增） | `run_stage_e()` 签名含 mode 显式参数；`main()` 显式传参；全文 grep 确认 `run_stage_e` 内无读全局 `MODE`，模块无名为 `MODE` 的全局变量 |

### 模拟测试（修订版模拟 T01–T39，复跑即回归）

`S23-stageA4/s23_stageA4_simulation.py`（`python3 -B` 运行，39/39 通过，退出码 0）已实现修正后逻辑的参考行为；修正案落地后，把修正后的提取/传递逻辑与入口模式代入同一 mock 复跑，须仍为 39/39 通过：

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
| T27–T32 | P0 E 独立审批凭证（无 E 审批拒绝、错误实例拒绝、错误 D 标记拒绝、过期拒绝、双审批有效仅可通过门禁仍不执行 E 操作、auth-only 成功后计数器为零） |
| T33 | P1-2 MODE 作用域（旧形状报 NameError 对照；显式传参 mode=auth-only 拒绝、mode=wal-restore 门禁全开进入） |
| T34–T37 | P1-1 D 标记四项核对（旧标记重复使用、错误实例、标记篡改两种子情形、无效标记两种子情形） |
| T38–T39 | P0 E 审批凭证（批准人不全缺 GT 拒绝、stage 不是 E 拒绝） |

**证据边界**：本模拟建模的是 MockScriptRun，不是实际修改后的 `run_s23_once.py`；39/39 证明模拟逻辑，不能升级为真实脚本安全验收通过。真实脚本的 argparse 分发、finally 执行顺序、E 审批机制、真实 overview 字段均尚未实际验证，须在 B→C→D/E 中逐项验证。

### D 阶段真实验证（须单独批准，当前未批准）

按第七节阶段门：以 `--auth-only` 实际启动验证登录和 overview，核对 overview 授权结果符合测试实例预期（字段形态以真实 `overview_stats()` 输出为准，见第九节）；**只验证认证，通过后即正常退出，不续跑 WAL/备份/恢复**；保存 D 通过标记；E 阶段另行审批。登录未真正成功时 overview 会 401——这是正确的失败信号，不得绕过。

## 九、风险与回滚

| # | 风险 | 对策 |
|---|---|---|
| 1 | diff 按描述重构，行号/上下文可能与源码不符 | 已解决：本次 diff 已按快照原文逐行核对；应用前仍以快照为准复核一次 |
| 2 | `request()` 的 `token=` 可能发为 Bearer 而非 Cookie | 已解决：快照证实发为 `Cookie: session_token=<值>`，改名即可 |
| 3 | Set-Cookie 可能含 `Secure` | 已解决：快照证实无 `Secure`；带 Secure 时拒绝明文发送的规则已写入（P0-2、T17） |
| 4 | 登录未真正成功（GT 假设③） | 已解决：假设③不成立，登录失败是非 200；overview 401 即停止，不得换字段猜测 |
| 5 | 直接重跑完整脚本 | **新增 P0，已落实为代码结构**：`--auth-only` 在 overview 校验后 `return`，E 代码文本上位于 `return` 之后；无 flag 拒绝运行；E 另设独立入口 + D 标记门禁 + E 审批凭证验证 |
| 6 | overview 成功字段待确认 | 仍待确认；D 阶段核对授权结果时以真实字段为准，不得以占位字段代核 |
| 7 | 阶段越级 | B/C/D/E 按门走；任一失败即停，不自动进入下一阶段；A4 通过也不等于批准 B/D/E |
| 8 | 追溯改写 | 第一次 S23 仍记 FAIL；修正后走新方案、新窗口、新批准 |
| 9 | D 通过标记被伪造或错用 | 标记只由 `--auth-only` 成功运行写入，含 stage/result/marker/实例名；`run_stage_e()` 首行四项逐项核对（T34–T37 证明）；标记本身不是批准，E 仍须单独批准；加固方向见第六节 |
| 10 | `--auth-only` 的 `return` 绕过 `finally` 的基线核对 | 不成立：Python 的 `try` 内 `return` 仍执行 `finally` 块；模拟 T20、T32 证明基线核对已执行 |
| 11 | E 审批凭证缺失、过期或被错用 | **A4 P0，已落实为入口验证**：`run_stage_e()` 首行验证六项（stage、实例、D 标记绑定、双批准人、approval_id、有效窗口），任一不符即拒绝（T27–T31、T38、T39 证明）；凭证签发属 E 阶段批准动作，A 阶段不签发真实凭证 |
| 12 | `run_stage_e()` 读全局 `MODE` 报 NameError | **A4 P1-2，已修正**：签名改为显式参数，`main()` 显式传参；旧形状复现 NameError 作对照（T33 证明） |
| 13 | 模拟结果被误读为真实验收 | **必须说清**：39/39 证明模拟逻辑，不是真实脚本；真实 argparse 分发、finally 顺序、E 审批机制、真实 overview 字段均尚未实际验证；不得把模拟通过说成真实验收通过 |

**回滚**：恢复 `run_s23_once.py` 修改前原文（Codex 在本机保留备份并记录哈希），重新走 A–C；回滚本身不构成“重跑失败测试”，重跑仍须新批准。

## 十、仍待确认后才能定稿的事项

1. `/api/overview` 成功响应的具体字段（修正后核对授权结果的依据；`overview_stats()` 输出不在已提供文件里）。
2. E 审批凭证的真实签发流程：批准时间与有效窗口由哪份批准文本定、凭证文件由谁在何时写入 `00-审批与基线/`、approval_id 的编号规则；签发属 E 阶段批准动作，须凯哥 + GT 另行定，本修订只定凭证字段与验证逻辑。

其余事项（Set-Cookie 完整属性、`app.py` 与 `run_s23_once.py` 原文与行号、L65 实际角色、`token=` 头形态、登录失败业务形态、L166–194 E 段范围）均已按快照确认，见修订版调查报告第二节。

---
本方案未修改任何实际项目文件，未启动服务，未连接正式数据库，未重跑 S23，未执行 WAL、备份、恢复。模拟只用假 token `SESSION-TEST-PLACEHOLDER`，未输出任何真实凭据。
