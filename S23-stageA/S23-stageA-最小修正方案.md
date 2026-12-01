# S23 验收脚本最小修正方案（A 阶段提交，GT 审查用）

| 项目 | 内容 |
|---|---|
| 修正对象 | D 盘隔离测试目录中的验收脚本 `run_s23_once.py`（仅此一文件） |
| 修正范围 | 只改三处：L69–74（保留响应头）、L162（`login["token"]`）、L65（`session_token`）；新增一个提取 helper（约 20 行） |
| 状态 | **未批准**。GT 16:00 裁定：隔离脚本修改未批准，实际重跑未批准。本方案只供 GT 审查；落地须凯哥批准后由 Codex 在本机执行 |
| 依据 | Codex 只读调查（GT 16:00 复核“根因定位成立”）+ 本报告模拟验证（13/13 通过） |

## 一、前提与适用范围

1. **本方案的 diff 是“示意 diff”**：`run_s23_once.py` 源码尚未到 MUSE 手里（分工里 Codex 负责提供源码）。以下 diff 按 Codex 已核实的描述重构，**不是源码原文**；唯一逐字有据的是 L162 那行（14:35 原始日志原文）。应用前须与源码逐行核对，行号与上下文以实际文件为准；核对不一致时以源码为准，不得硬套本方案的行号。
2. **只改隔离验收脚本**，不碰 `app.py`、正式数据库、监督程序、启动安全门、备份脚本、测试流程与验收标准。
3. **第一次 S23 仍记 FAIL**。修正后不是“重跑失败的测试”，须按 GT 阶段门（B→C→D）走新方案、新窗口、新批准。

## 二、修正原则

- 最小改动：只动三处 + 一个 helper；不改测试流程、不改验收标准、不改函数签名（除必须外）。
- 单一凭据来源：全脚本只用一个凭据变量，其值只能来自登录响应的 `Set-Cookie`。
- 显式行为：不用共享 CookieJar 自动携带，用显式 `Cookie` 请求头（可审计、可 pin 源）。
- 失败即停止：任一步失败以非零退出，不重试、不猜字段、不降级。

## 三、三处修正

### 修正 1——L69–74：保留响应头（根因：Set-Cookie 被丢弃）

**现状（据 Codex 描述）**：登录调用只取了解析后的 JSON，响应头（含 `Set-Cookie`）被丢弃，导致后续步骤根本拿不到 session。

**要求**：登录调用必须保留完整响应对象（或至少保留 `headers`）。

```diff
 # L69-74（现状，据描述重构，非源码原文）：
- resp = request("POST", "/api/login", json=credentials)
- login = resp.json()
+# L69-74（修正后）：
+ resp = request("POST", "/api/login", json=credentials)
+ login_headers = resp.headers          # 新增：保留响应头
+ login = resp.json()
```

**若 `request()` 本身只返回解析后的 JSON**（即 helper 内部已丢弃响应头），则须改 helper 使其返回完整响应对象（或返回 `(body, headers)`），改动点仍在该 helper 一处，不得另起旁路。

### 修正 2——L162：不读 `login["token"]`，改用提取的 session（根因：14:35 报错点）

**现状（14:35 原始日志原文，逐字有据）**：

```python
overview=request("GET","/api/overview",token=login["token"])
```

登录 JSON 没有顶层 `token`，该行报 `KeyError: 'token'`。

**要求**：用登录后从 `Set-Cookie` 提取的 `session_cookie` 作为凭据；`login["token"]` 从全脚本删除。

```diff
 # L162（现状，日志原文）：
-overview=request("GET","/api/overview",token=login["token"])
+# L162（修正后）：
+overview=request("GET","/api/overview",token=session_cookie)
```

其中 `session_cookie` 在登录后立即提取（见第四节参考实现）。

**应用前必查**：确认 `request()` 的 `token=` 参数最终以 **`Cookie: session=<值>`** 形式发出。若其实际发为 `Authorization: Bearer <值>`，则只换变量名不够，必须改 helper 为 Cookie 形式，否则 overview 仍会 401。此为应用前必查项，以源码为准。

### 修正 3——L65：不使用 `session_token`（根因：凭据来源错误）

**现状（据 Codex 描述）**：L65 使用 `session_token`，其取值来源不是登录响应的 `Set-Cookie`。

**推导（以 14:35 日志为据，非源码）**：脚本在 L162 才报 `KeyError`，说明 L65 的 `session_token` 在当时已存在（非未定义变量），其问题在**取值来源错误**而非未定义。另：L65 在行号上先于登录调用，若 L65 处在某 helper 函数内（定义在前、调用在后），则其实际执行在登录之后——最终以源码为准。

**要求**：全脚本统一使用 `session_cookie`；删除一切非 Set-Cookie 来源的凭据赋值；不得保留两个凭据变量。

```diff
 # L65（现状，据描述重构，非源码原文）：
-... token=session_token ...
+# L65（修正后，二选一，按源码实际角色取其一）：
+# (a) 若 L65 是使用处：改为 token=session_cookie
+... token=session_cookie ...
+# (b) 若 L65 是定义/赋值处：改为 session_cookie = extract_session_cookie(login_headers)，
+#     并删除其他凭据来源；全脚本只此一个凭据变量。
```

**应用前必查**：按源码核对 L65 的实际角色（定义 vs 使用），取对应的改法；不得两种都改、不得留重复赋值。

## 四、新增 helper（约 20 行，只用标准库）

```python
from http.cookies import SimpleCookie

def extract_session_cookie(headers):
    """从登录响应头提取 session Cookie；任一不满足即失败即停止。"""
    raw = headers.get("Set-Cookie")
    if not raw:
        raise SystemExit("FAIL: 登录响应缺少 Set-Cookie，停止")
    jar = SimpleCookie()
    jar.load(raw)
    morsel = jar.get("session")
    if morsel is None or not morsel.value:
        raise SystemExit("FAIL: Set-Cookie 中没有有效的 session，停止")
    try:
        httponly = bool(morsel["httponly"])
    except KeyError:
        httponly = False
    if not httponly:
        raise SystemExit("FAIL: session 未标记 HttpOnly，停止")
    return morsel.value
```

## 五、修正后的登录与认证序列（参考实现）

```python
ALLOWED_ORIGIN = ("http", "127.0.0.1", 18767)
BASE_URL = "http://127.0.0.1:18767"

# 登录：保留完整响应（含响应头）——修正 1
login_resp = request("POST", "/api/login", json=credentials)
login = login_resp.json()
session_cookie = extract_session_cookie(login_resp.headers)  # 唯一凭据来源

# overview：用提取的 session_cookie ——修正 2、修正 3
overview = request("GET", "/api/overview", token=session_cookie)
```

**必须同时满足的配套要求**（不在 diff 里，但修正无效即未完成）：

- 发 overview 前校验目标源为 `http://127.0.0.1:18767`，否则发前拒绝（Cookie 不区分端口，见调查报告问 3；`localhost` 也不行）。
- 关闭自动重定向；收到 3xx 即停止，不向 `Location` 转发凭据。
- 凭据只放内存变量；测试结束清理（同长度覆写后删引用、置空）；不记日志、不写文件；日志只记元数据。
- 任一步失败以非零退出，不重试、不猜字段。

## 六、测试用例

### C 阶段静态检查（改完即做，不启动服务）

| # | 检查项 | 通过标准 |
|---|---|---|
| S1 | 全文 grep `login["token"]` | 0 命中（注释说明除外） |
| S2 | 全文 grep `session_token` | 不再作为凭据来源（已删除或只剩注释说明） |
| S3 | `Set-Cookie` 解析存在 | `extract_session_cookie` 被登录后调用，且只此一处提取 |
| S4 | 请求头形态 | `request()` 的 `token=` 最终以 `Cookie: session=<值>` 发出（源码核对，见三、修正 2 必查） |
| S5 | 源 pin | 带凭据请求的目标恒为 `127.0.0.1:18767`；无 `localhost`、无其他 host/port |
| S6 | 重定向 | 自动跟随已关闭，或仅限同源；3xx 分支为失败即停止 |
| S7 | 日志与落盘 | 无 `print`/日志含凭据或响应头原文；无文件写凭据；以 `-B` 运行 |
| S8 | 失败分支 | 每个断言失败均以非零退出，无静默吞错、无重试循环 |

### 模拟测试（本报告 T01–T13，复跑即回归）

`S23-stageA/s23_stageA_simulation.py`（`python3 -B` 运行，13/13 通过，退出码 0）已实现修正后逻辑的参考行为；修正案落地后，把修正后的提取/传递逻辑代入同一 mock 复跑，须仍为 13/13 通过：

| 用例 | 覆盖的修正点 |
|---|---|
| T01–T03 | 登录契约、Set-Cookie 提取、全链路 |
| T04–T07 | 源 pin、端口无关、跨 host、重定向不跟随 |
| T08 | 无 Set-Cookie 即停止 |
| T09 | 旧逻辑复现（`KeyError: 'token'`、错凭据 401） |
| T10–T13 | 日志、落盘、内存清理、输出脱敏 |

### D 阶段真实验证（须单独批准，当前未批准）

按 GT 阶段门：实际启动验证登录和 overview，核对 overview 授权结果符合测试实例预期；通过后才续跑 S23（E 阶段另行审批）。登录未真正成功时 overview 会 401——这是正确的失败信号，不得绕过。

## 七、风险与回滚

| # | 风险 | 对策 |
|---|---|---|
| 1 | diff 按描述重构，行号/上下文可能与源码不符 | 应用前逐行核对源码；不符时以源码为准重写 diff，不得硬套 |
| 2 | `request()` 的 `token=` 可能发为 Bearer 而非 Cookie | 应用前必查；是则改 helper 为 Cookie 形式（见三、修正 2） |
| 3 | Set-Cookie 可能含 `Secure`（待确认） | 修正前确认属性；含 `Secure` 时明文回环无法回传，须另行处理 |
| 4 | 登录未真正成功（GT 假设③） | overview 401 即停止，不得换字段猜测；回 Codex 调查 |
| 5 | 阶段越级 | B/C/D/E 按门走；任一失败即停，不自动进入下一阶段 |
| 6 | 追溯改写 | 第一次 S23 仍记 FAIL；修正后走新方案、新窗口、新批准 |

**回滚**：恢复 `run_s23_once.py` 修改前原文（Codex 在本机保留备份并记录哈希），重新走 A–C；回滚本身不构成“重跑失败测试”，重跑仍须新批准。

## 八、待源码确认后才能定稿的事项

1. `run_s23_once.py` 原文：L65 的实际角色、L69–74 的实际代码、`request()` 的 `token=` 头形态。
2. Set-Cookie 完整属性（`Secure` 等）。
3. `/api/overview` 成功响应的具体字段（修正后核对授权结果的依据）。

---
本方案未修改任何实际项目文件，未启动服务，未连接正式数据库，未重跑 S23。模拟只用假 token `SESSION-TEST-PLACEHOLDER`，未输出任何真实凭据。
