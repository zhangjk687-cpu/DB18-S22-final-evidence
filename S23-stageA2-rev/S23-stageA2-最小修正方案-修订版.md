# S23 验收脚本最小修正方案（A2 修订版，GT 审查用）

| 项目 | 内容 |
|---|---|
| 修正对象 | D 盘隔离测试目录中的验收脚本 `run_s23_once.py`（仅此一文件） |
| 修正范围 | 只改登录认证相关行：`request()` L61–74（保留响应头 + `getheaders` 解析 + 统一安全出口 + Cookie 名 `session_token` 改 `session` + Secure 规则）、L161–162（登录取 Set-Cookie 的 session，overview 带 `Cookie: session=<值>`）；新增一个提取 helper（约 40 行） |
| 状态 | **未批准**。B 阶段待凯哥批准。本方案只供 GT 审查；落地须凯哥批准后由 Codex 在本机执行 |
| 依据 | 快照源码（GitHub 固定提交 724910d8，`S23-stageA2/` 三份文件，MUSE 已独立复算 SHA-256）+ 修订版模拟验证（19/19 通过） |
| 关键变化 | 本次 diff **不再是示意 diff**：已按快照原文（`run_s23_once.py` 快照 207 行）逐行核对，行号与上下文以快照为准；L65 的实际角色已确认（`request()` 定义内的使用处）；`request()` 的 `token=` 发为 `Cookie: session_token=<值>` 已确认（不是 Bearer）；Set-Cookie 无 `Secure` 已确认 |

## 一、前提与适用范围

1. **只改隔离验收脚本的登录认证相关行**，不碰 `app.py`、正式数据库、监督程序、启动安全门、备份脚本、测试流程与验收标准，不碰 WAL/备份/恢复代码（L166–190）。
2. **第一次 S23 仍记 FAIL**。修正后不是“重跑失败的测试”，须按第四节阶段门（B→C→D→E）走新方案、新窗口、新批准。
3. **禁止直接重跑完整脚本**（GT 新增 P0，见第五节）：修正方案不提议重跑完整脚本；认证验证（D）与 WAL/备份/恢复（E）分属两道独立审批门。

## 二、修正原则

- 最小改动：只动 `request()` L61–74、L161–162 两处 + 一个 helper；不改测试流程、不改验收标准、不改函数签名（除必须外）。
- 单一凭据来源：全脚本只用一个凭据变量，其值只能来自登录响应的 `Set-Cookie`。
- 显式行为：不用共享 CookieJar 自动携带，用显式 `Cookie` 请求头（可审计、可 pin 源）。
- 失败即停止：任一步失败以非零退出，不重试、不猜字段、不降级。
- 阶段门：认证验证与 WAL/备份/恢复拆成两个独立步骤，各有各的批（见第五节）。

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

- 返回值改为 `(body, headers)` 二元组（登录调用方须取 headers；其余调用方按第四节适配，见下）。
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

## 四、新增 helper（约 40 行，只用标准库）

```python
from http.cookies import SimpleCookie

class _FailStop(RuntimeError):
    """失败即停止：任一步骤失败即中止，不继续、不重试、不猜字段。"""

def _split_merged_set_cookie(value):
    """把一个可能含逗号合并的 Set-Cookie 头值拆成单条 Cookie 串。
    只在逗号后紧跟“Cookie 名=”时才拆分（Expires 日期里的逗号不误拆）。"""
    import re
    parts = re.split(r",\s*(?=[A-Za-z0-9_\-]+\s*=)", value)
    return [p.strip() for p in parts if p.strip()]

def extract_session_cookie(headers_list):
    """从登录响应头列表提取 session Cookie；任一不满足即失败即停止。
    入参是 r.getheaders() 形态的列表 [(name, value), ...]，逐条解析，
    不用 getheader() 取单个合并串（getheader 只返回第一个值，会漏值）。"""
    raw_values = [v for (k, v) in headers_list
                  if k.lower() == "set-cookie"]
    if not raw_values:
        raise _FailStop("FAIL: 登录响应缺少 Set-Cookie，停止")
    session_values = []
    session_secure = False
    session_httponly = False
    for raw in raw_values:
        for piece in _split_merged_set_cookie(raw):
            jar = SimpleCookie()
            jar.load(piece)
            morsel = jar.get("session")
            if morsel is None:
                continue
            session_values.append(morsel.value)
            if morsel.get("secure"):
                session_secure = True
            if morsel.get("httponly"):
                session_httponly = True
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
    if not session_httponly:
        raise _FailStop("FAIL: session 未标记 HttpOnly，停止")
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
# 见第七节）；占位字段不得代核。
# 校验通过后：清理内存凭据、对账正式库、归档脱敏证据，停实例。
# 注意：此处即停，不续跑 WAL/备份/恢复（见第六节）。
```

**必须同时满足的配套要求**（不在 diff 里，但修正无效即未完成）：

- 发 overview 前校验目标源为 `http://127.0.0.1:18767`，否则发前拒绝（Cookie 不区分端口；`localhost` 也不行）。
- 关闭自动重定向；收到 3xx 即停止，不向 `Location` 转发凭据。
- 凭据只放内存变量；测试结束清理（同长度覆写后删引用、置空）；不记日志、不写文件；日志只记元数据。
- 任一步失败以非零退出，不重试、不猜字段。

**返回值适配说明**：`request()` 返回值改为 `(body, headers)` 后，脚本内其余调用点（首页 `"/"` 探测等）须同步适配——只改返回值的解包形式，不改其逻辑；适配点在 C 阶段静态检查时逐项核对（见第六节 S9）。

## 六、阶段门与禁止重跑完整脚本（GT 新增 P0）

### 为什么必须拆门

**快照证实**（`run_s23_once.py` L166–190）：overview 成功后，脚本自动继续执行：`stop(pair)` → `PRAGMA wal_checkpoint(TRUNCATE)` + 断言 → 复制备份 db→备份→恢复验证 → `PRAGMA integrity_check` + 断言 → `pair=start(); stop(pair)`（再次启动服务）。即该脚本是一次跑完认证 + WAL + 备份 + 恢复 + 重启的完整链条，不存在“只跑认证”的开关。直接重跑完整脚本，等于未经批准执行 WAL、备份、恢复——这是 GT 新增 P0 禁止的行为。

### 阶段门（与修订版调查报告第四节一致）

| 门 | 内容 | 准入条件 | 通过标准 | 批准方 |
|---|---|---|---|---|
| A | 纯模拟 | GT 任务书；不碰实际文件、不启动服务 | 技术调查报告 + 模拟 19/19 + 最小修正方案，GT 独立审查通过 | GT 独立审查（本交付即 A2 修订） |
| B | 仅隔离验收脚本修正 | A 通过 + 凯哥明确批准 | 按本方案改登录认证相关行；不改 L166–190；不改其他文件 | 凯哥批准后 Codex 本机执行 |
| C | 静态检查 | B 完成 | 第七节静态检查表全过 | GT 独立审查 |
| D | 认证验证（单独批准） | C 通过 + 单独批准 | 实际启动隔离实例，验证登录 + overview 授权结果符合预期；**只验证认证，验证通过后即停，不续跑 WAL/备份/恢复**；归档证据 | 单独批准（凯哥 + GT） |
| E | WAL、备份及恢复测试（单独批准） | D 通过 + 单独批准 | WAL TRUNCATE、独立复制、备份、恢复验证、`integrity_check` 按验收表执行；正式库前后对账一致 | 单独批准（凯哥 + GT） |

**硬规则**：任何阶段不得自动跨越下一阶段；D 通过不自动进入 E；任一阶段失败即停；失败后重跑须新方案、新窗口、新批准；第一次 S23 仍记 FAIL，不得追溯改写。

**执行层面的拆分办法**：D 阶段验证认证时，Codex 在本机以受控方式只执行到 overview 校验通过即停（监督程序截止时间强制终止实例；L166–190 不执行）；E 阶段另行批准后，再按验收表执行 WAL/备份/恢复。拆分的具体执行命令与监督配置由 Codex 在 D 阶段方案中写明，交 GT 审查——本方案不预设执行命令，不替 Codex 写本机操作。

## 七、测试用例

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
| S11 | 阶段门 | L166–190 的 WAL/备份/恢复代码未被改动；方案中无“重跑完整脚本”的表述 |

### 模拟测试（修订版模拟 T01–T19，复跑即回归）

`S23-stageA2-rev/s23_stageA2_simulation.py`（`python3 -B` 运行，19/19 通过，退出码 0）已实现修正后逻辑的参考行为；修正案落地后，把修正后的提取/传递逻辑代入同一 mock 复跑，须仍为 19/19 通过：

| 用例 | 覆盖的修正点 |
|---|---|
| T01–T03 | 登录契约、Set-Cookie 提取、全链路（统一出口） |
| T04–T07 | 源 pin、端口无关、跨 host、重定向不跟随 |
| T08 | 无 Set-Cookie 即停止 |
| T09 | 旧逻辑复现（`KeyError: 'token'`、L65 `session_token` 错名 401） |
| T10–T13 | 日志、落盘、内存清理、输出脱敏 |
| T14–T19 | P1-2 六类异常（登录 302、缺 session、缺 HttpOnly、带 Secure、重复设置、overview 200 但授权不符预期） |

### D 阶段真实验证（须单独批准，当前未批准）

按第六节阶段门：实际启动验证登录和 overview，核对 overview 授权结果符合测试实例预期（字段形态以真实 `overview_stats()` 输出为准，见第八节）；**只验证认证，通过后即停，不续跑 WAL/备份/恢复**；E 阶段另行审批。登录未真正成功时 overview 会 401——这是正确的失败信号，不得绕过。

## 八、风险与回滚

| # | 风险 | 对策 |
|---|---|---|
| 1 | diff 按描述重构，行号/上下文可能与源码不符 | 已解决：本次 diff 已按快照原文逐行核对；应用前仍以快照为准复核一次 |
| 2 | `request()` 的 `token=` 可能发为 Bearer 而非 Cookie | 已解决：快照证实发为 `Cookie: session_token=<值>`，改名即可 |
| 3 | Set-Cookie 可能含 `Secure` | 已解决：快照证实无 `Secure`；带 Secure 时拒绝明文发送的规则已写入（P0-2、T17） |
| 4 | 登录未真正成功（GT 假设③） | 已解决：假设③不成立，登录失败是非 200；overview 401 即停止，不得换字段猜测 |
| 5 | 直接重跑完整脚本 | **新增 P0**：按第六节阶段门拆 D/E 各自审批；本方案不提议重跑完整脚本 |
| 6 | overview 成功字段待确认 | 仍待确认；D 阶段核对授权结果时以真实字段为准，不得以占位字段代核 |
| 7 | 阶段越级 | B/C/D/E 按门走；任一失败即停，不自动进入下一阶段 |
| 8 | 追溯改写 | 第一次 S23 仍记 FAIL；修正后走新方案、新窗口、新批准 |

**回滚**：恢复 `run_s23_once.py` 修改前原文（Codex 在本机保留备份并记录哈希），重新走 A–C；回滚本身不构成“重跑失败测试”，重跑仍须新批准。

## 九、仍待确认后才能定稿的事项

1. `/api/overview` 成功响应的具体字段（修正后核对授权结果的依据；`overview_stats()` 输出不在已提供文件里）。

其余事项（Set-Cookie 完整属性、`app.py` 与 `run_s23_once.py` 原文与行号、L65 实际角色、`token=` 头形态、登录失败业务形态）均已按快照确认，见修订版调查报告第二节。

---
本方案未修改任何实际项目文件，未启动服务，未连接正式数据库，未重跑 S23，未执行 WAL、备份、恢复。模拟只用假 token `SESSION-TEST-PLACEHOLDER`，未输出任何真实凭据。
