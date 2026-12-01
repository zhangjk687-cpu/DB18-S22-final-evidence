# S23 A2 技术调查报告（修订版）

| 项目 | 内容 |
|---|---|
| 任务 | DB-18 / S23 登录认证故障技术调查（A2 修订：按真实源码修订 A 阶段方案与模拟） |
| 修订依据 | GT 第二轮 A2 独立审查意见（2026-12-01 21:46） |
| 源码依据 | Codex 提交的真实脱敏源码快照（GitHub 固定提交 724910d8a19a631dba3872bf6b3c6c347cbd9fa2；本地 `~/workspace/v1.3-phase2/S23-stageA2/`，MUSE 已独立复算 SHA-256，见第五节） |
| 执行方 | MUSE（主责：技术调查与代码审查） |
| 审查方 | GT（独立审查）；Codex（提供源码、本机落地） |
| 日期 | 2026-12-01 |
| 阶段状态 | A2 修订（只读模拟）。B（改隔离脚本）未批准；C/D/E 按阶段门另行审批；**禁止直接重跑完整脚本**（GT 新增 P0，见第三节） |
| 结论总览 | 根因由真实源码证实：双 bug——`login["token"]` KeyError 与 `session_token` 错名；只修 JSON 读取，后续仍 401。修正方向为解析 Set-Cookie 的 session、login 与 overview 共用统一安全出口、凭据不落盘；修订版模拟 19/19 通过 |

## 事实分层声明（本报告的证据纪律）

本报告严格区分三类内容，绝不混淆：

**① 快照源码证实**：来自 `S23-stageA2/` 三份快照文件（MUSE 已独立复算 SHA-256，与 manifest 一致），行号引用逐行核对过原文。快照共 `app.py` 322 行、`run_s23_once.py` 207 行；Codex 的行号引用全部准确。

**② 工作区副本参考**：`07-工作台/backend/routes/api.py`（338 行）与 `07-工作台/backend/app.py`（295 行）是旧版本工作台副本，**非权威**，仅作机制参考；凡引自副本的结论均明确标注“副本参考”，不与快照证实混用。

**③ 推断**：明确标注“推断”的内容，未经源码证实，不得当作事实引用。

另：manifest 声明的原件 SHA-256（见第五节）是 manifest 的声明值；MUSE 未持有原件，无法对原件逐字节核验，此点已明确标注。

### 快照文件清单（MUSE 独立复算，与 manifest 一致）

| 文件 | 字节 | SHA-256（MUSE 复算） | 来源（manifest 声明） | 脱敏行 |
|---|---|---|---|---|
| `app.py`（快照） | 15,222 | `f8d8065c66d428e3783a60746f9da276dfa390bae3b75895cc93938928dfa776` | `02-测试实例\07-工作台\backend\app.py`（原件 15,242 字节） | 3、310（仅项目名称） |
| `run_s23_once.py`（快照） | 8,276 | `59be34516366da0ba0839e78cc75f6212294f9596a27c85b3131aba1927565d6` | `02-测试实例\run_s23_once.py`（原件 8,310 字节） | 23、25（生产库文件名与期望 SHA） |
| `manifest.csv` | 533 | `58e98fd762c98ff72362b0c8ee89e610f24fd1b039d33952820bbb56b5d37ac6` | — | — |

## 一、根因：双 bug 的源码证据

2026-12-01 14:35 首次 S23 隔离测试执行过程（GT 独立复核意见，存档 `GT-S23首次测试FAIL复核及原因分析-2026-12-01.md`）：登录 HTTP 200，但验收脚本 `run_s23_once.py` 第 162 行 `login["token"]` 报 `KeyError: 'token'`；概要接口未测；脚本 exit=1；GT 裁定 FAIL、不许重跑；第一次 S23 仍记 FAIL，不得追溯改写。

快照源码证实故障是**两个独立 bug**，缺一不可：

### Bug 1——L162 误读 `login["token"]`（14:35 的报错点）

- **快照证实**（`run_s23_once.py` L161–162）：
  ```python
  login=request("POST","/api/login",dict(username=user,password=...))
  overview=request("GET","/api/overview",token=login["token"])
  ```
  其中 `password=...` 处为文件中的测试口令字面值，本报告不复述。
- **快照证实**（`app.py` L189–193）：登录成功返回的 JSON 只含三字段：
  ```python
  self._send_json(200, {
      "username": result["username"],
      "role": result["role"],
      "must_change_password":
          result["must_change_password"],
  }, set_cookie=...)
  ```
  JSON 没有顶层 `token`，故 L162 报 `KeyError: 'token'`。与 14:35 原始日志一致。

### Bug 2——L65 的 Cookie 名错误（只修 Bug 1，后续仍 401）

- **快照证实**（`run_s23_once.py` L61、L65）：`request()` 的 `token=` 参数最终发为
  ```python
  hdr["Cookie"]="session_token="+token
  ```
  即 Cookie 名是 `session_token`。
- **快照证实**（`app.py` L36、L76–79、L113）：服务端只认名为 `session` 的 Cookie：
  - L36：`SESSION_COOKIE = "session"`
  - L76–79：`_session_token()` 以 `SimpleCookie` 解析 `Cookie` 请求头，只取 `cookie.get(SESSION_COOKIE)`，无此 morsel 返回 `None`
  - L113：`/api/overview` 路由用 `self._session_token()` 做认证
- **结论**：即使把 L162 的 `login["token"]` 修掉，overview 发出的 `Cookie: session_token=<值>` 也会被服务端无视（`_session_token()` 返回 `None`），overview 仍 401。两处必须同修。

### 第三处缺陷——L66–74 全程不读响应头

- **快照证实**（`run_s23_once.py` L66–74）：`request()` 内依次是 `getresponse()`、读 body、非 200 抛错、`"/"` 返回长度、否则 `json.loads(b)`；**全程无 `getheader`/`getheaders` 调用**，`Set-Cookie` 从一开始就被丢弃。客户端即使修了 JSON 读取，也没有任何途径拿到 session。
- **快照证实**（`app.py` L184–194）：登录分支 `result = self.api.login(body, source=self.client_address[0])`，随后把 token 放进 `Set-Cookie`（见下），JSON 本身不带 token。响应头是 token 的唯一载体，丢响应头等于丢 token。

### Cookie 属性（快照 grep 证实）

- **快照证实**（`app.py` L187–188）：登录 Cookie 为
  ```python
  cookie = ("%s=%s; HttpOnly; SameSite=Lax; Path=/"
            % (SESSION_COOKIE, result["token"]))
  ```
  即 `session=<token>; HttpOnly; SameSite=Lax; Path=/`。
- **快照证实**：全文件 grep `Secure`/`Max-Age`/`Expires`/`Domain`，登录 Cookie **无 Secure、无 Max-Age、无 Expires、无 Domain**；文件中仅有的另一处 Cookie 属性是登出分支 L200–201（`Max-Age=0` 清除 Cookie），与登录无关。
- **快照证实**（`app.py` L57–63）：`_send_json()` 每次响应只发一个 `Set-Cookie` 头（单次 `send_header("Set-Cookie", ...)` 调用），即服务端当前只展示一个 `Set-Cookie`；但客户端仍必须能处理多个（GT P1-1，见第三节）。

### 根因结论

- 不是登录服务没有生成 Token，而是验收脚本错误地理解了登录认证机制（GT 16:00 原话；快照证实）。
- 2026-12-01 14:35 的 FAIL 记录保持不变；修正后须走新方案、新窗口、新批准，不得把失败测试说成通过。

## 二、五项待源码确认事项的逐项结论

（A 阶段报告第七节的 5 项，现按快照逐项闭环；仅第 4 项仍待确认。）

| # | 待确认项 | 结论 | 依据分层 |
|---|---|---|---|
| 1 | Set-Cookie 完整属性（`Secure`/`Max-Age`/`Expires`/`Domain`） | **已确认**：`HttpOnly; SameSite=Lax; Path=/`，无 `Secure`、无 `Max-Age`、无 `Expires`、无 `Domain` | 快照证实（`app.py` L187–188，全文件 grep） |
| 2 | `app.py` 原文与行号 | **已确认**：快照共 322 行；Codex 的行号引用全部准确（L36、L180、L184–194、L76–79、L113）。工作区副本（295 行）对应逻辑约在 L179–186，数行出入是因为副本是旧版本，非权威 | 快照证实；副本出入已解释 |
| 3 | `run_s23_once.py` 原文；L65 的实际角色；`request()` 的 `token=` 参数最终发出的头形态 | **已确认**：快照共 207 行；L65 在 `request()` 定义内，是**使用处**（构造 `Cookie` 请求头），发为 `Cookie: session_token=<值>`，**不是** `Authorization: Bearer`；L66–74 全程不读响应头；L161–162 如第一节所引 | 快照证实 |
| 4 | `/api/overview` 成功响应的具体字段 | **仍待确认**：成功字段是 `db_service.overview_stats()` 的输出，不在已提供文件里。模拟用 `{"status": "ok"}` 占位并明确标注，不许把占位字段当成真实字段引用 | 副本参考：`routes/api.py` L153–157，`overview(token)` = `require_session` + `require_permission("01","view")` + `db_service.overview_stats()`；字段本身待确认 |
| 5 | 登录失败时的业务响应形态（GT 假设③：HTTP 200 + 错误内容？） | **已解决，假设③不成立**：登录失败是非 200。快照证实错误按状态码返回（`app.py` L159，`ApiError` 分支 `_send_json(e.status, payload)`）；副本参考：`routes/api.py` L95–97，登录失败 `raise ApiError(401, "用户名或密码错误")`；`run_s23_once.py` L70–71 非 200 即抛错。登录失败走非 200 分支，提取步骤因状态码失败而停止，是正确的失败信号 | 快照证实（错误按状态码返回）+ 副本参考（具体 401） |

## 三、GT 四项问题 + 新增 P0 的逐项落实

### P0-1——登录统一安全请求出口

- **GT 要求**：`http.client` 不自动跟随重定向，但缺明确的统一安全策略；修订的模拟客户端 login 和 overview 必须共用同一个安全请求出口：固定协议 http、主机 127.0.0.1、端口 18767 三项全等才发；3xx 一律拒绝（不跟随）；每次发凭据前重验源。
- **修订做法**：模拟客户端 `LoopbackClient._request(method, url, with_cookie, json_body)` 为唯一出口；`login()` 与 `get_overview()`、`probe_redirect()` 全部走 `_request()`（A 阶段 `login()` 直接调传输层、绕过统一源检查与 3xx 拦截，本修订版已改）；出口内先验源、再构造请求头、发后遇 3xx 即 `RedirectRefused` 失败即停止。
- **证明**：T03（全链路共用统一出口）、T04（异端口发前被拒）、T06（localhost 被拒）、T07（302 不跟随）、T14（登录 302 不跟随、无凭据存入）。
- **对应修正方案**：`request()` L61–74 内建源 pin 与 3xx 显式拒绝（见修正方案第三节）。

### P0-2——Secure 闭环

- **GT 要求**：服务端实际没有 Secure；规则必须写明：按实际 Cookie 属性处理，不虚构 Secure；若 Cookie 带 Secure，一律拒绝经明文 HTTP 发送；不许为通过测试忽略 Secure；不许擅自给生产源码加 Secure。
- **事实**：服务端登录 Cookie 无 Secure（快照证实，第一节）。快乐路径不受影响；以下规则为防护性约束。
- **修订做法**：提取函数校验 Secure 标志；session 带 Secure 即 `SecureRefused` 失败即停止，凭据不存入内存、后续请求不发送；模拟代码与修正方案均不向生产源码加 Secure。
- **证明**：T17（带 Secure 的 Cookie 拒绝明文发送；已发送请求均不带 Cookie）。

### P1-1——多 Set-Cookie 解析

- **GT 要求**：服务端当前只展示一个 Set-Cookie，但客户端必须能处理多个；解析必须用 `getheaders()` 返回的列表逐条解析，不许只用 `getheader()` 取单个合并串；要覆盖多头、合并串、重复设置三种形态。
- **修订做法**：提取函数入参为 `getheaders()` 形态的列表 `[(name, value), ...]`，逐条解析；单个头值内含逗号合并时按“逗号后紧跟 Cookie 名=”拆分（Expires 日期里的逗号不误拆）；重复设置且值不一致时 `AmbiguousCookie` 失败即停止（歧义凭据不可猜）；值相同则接受。
- **证明**：T02（单头/多头/合并串三形态均提取成功；对照证明 `getheader()` 只取首值、会漏其余头）、T18（重复设置值相同可接受、值不同即歧义停止）。

### P1-2——六类异常模拟用例

| # | 用例 | 做法与证明 |
|---|---|---|
| 1 | 登录接口返回 302 | T14：统一出口拒绝，不跟随；凭据未存入内存；overview 尝试 0 次 |
| 2 | 登录响应缺少 session | T15：有 Set-Cookie 但无 session morsel，`MissingCookie` 停止；overview 尝试 0 次（T08 覆盖完全无 Set-Cookie 的情形） |
| 3 | Cookie 缺少 HttpOnly | T16：`MissingCookie` 停止；凭据未存入内存 |
| 4 | Cookie 带 Secure | T17：`SecureRefused` 停止；已发送请求均不带 Cookie（见 P0-2） |
| 5 | Cookie 被重复设置 | T18：值相同可接受（全链路通过）；值不同即 `AmbiguousCookie` 停止 |
| 6 | overview 返回 200 但授权信息不符合预期 | T19：`AuthRejected` 停止；HTTP 200 ≠ 认证成功（占位契约，真实字段待确认，见第二节第 4 项） |

### 新增 P0——禁止直接重跑完整脚本（最重要）

- **GT 要求**：`run_s23_once.py` 在 overview 成功后会自动执行 WAL TRUNCATE、备份、恢复、`integrity_check`、再次启动服务；修订方案必须设计明确的独立阶段审批门：A 纯模拟；B 仅隔离验收脚本修正；C 静态检查；D 单独批准后进行认证验证；E 单独批准后进行 WAL、备份及恢复测试；任何阶段不得自动跨越下一阶段；最小修正方案只改登录认证相关行，不许提议重跑完整脚本；认证验证与 WAL/备份/恢复必须拆成两个独立步骤，各有各的批。
- **事实（快照证实）**：`run_s23_once.py` L166–190，overview 成功后依次执行：`stop(pair)` → `PRAGMA wal_checkpoint(TRUNCATE)` + 断言 → 复制备份 db→备份→恢复验证 → `PRAGMA integrity_check` + 断言 → `pair=start(); stop(pair)`（再次启动服务）。即该脚本是一次跑完认证 + WAL + 备份 + 恢复 + 重启的完整链条，不存在“只跑认证”的开关。
- **修订做法**：
  - 本模拟只建模登录 + overview，不建模 WAL、备份、恢复、完整性检查、重启服务；mock 传输层对上述路径一律无对应端点（404），从结构上无法跨越。
  - 最小修正方案只改登录认证相关行（`request()` L61–74、L161–162、新增提取 helper）；L166–190 的 WAL/备份/恢复代码一行不碰、不运行。
  - 阶段门设计见第四节；D 与 E 各有各的批，D 通过不自动进入 E。
- **证明**：模拟代码头部的范围声明 + 第四节的阶段门；模拟用例 T01–T19 均不触及 WAL/备份/恢复。

## 四、阶段审批门 A / B / C / D / E 的设计

| 门 | 内容 | 准入条件 | 通过标准 | 批准方 | 越级规则 |
|---|---|---|---|---|---|
| A | 纯模拟 | GT 任务书；不碰实际文件、不启动服务 | 技术调查报告 + 模拟 19/19 + 最小修正方案，GT 独立审查通过 | GT 独立审查（本交付即 A2 修订） | 不通过则停，不进入 B |
| B | 仅隔离验收脚本修正 | A 通过 + 凯哥明确批准 | 按修正方案改 `run_s23_once.py` 登录认证相关行；不改 L166–190；不改其他文件 | 凯哥批准后 Codex 本机执行 | 未批不得改；改完不自动进入 C |
| C | 静态检查 | B 完成 | 修正方案第六节的静态检查表全过（grep 无 `login["token"]`、无 `session_token` 凭据来源、`getheaders` 解析、`Cookie: session=<值>`、源 pin、3xx 显式拒绝、Secure 规则、日志/落盘、失败分支） | GT 独立审查 | 不通过则停，不进入 D |
| D | 认证验证（单独批准） | C 通过 + 单独批准 | 实际启动隔离实例，验证登录 + overview 授权结果符合预期；**只验证认证，不续跑 WAL/备份/恢复**；通过后停实例、归档证据 | 单独批准（凯哥 + GT） | D 通过不自动进入 E；D 失败即停 |
| E | WAL、备份及恢复测试（单独批准） | D 通过 + 单独批准 | WAL TRUNCATE、独立复制、备份、恢复验证、`integrity_check` 按验收表执行；正式库前后对账一致 | 单独批准（凯哥 + GT） | E 通过后仍须生产上线单独批准 |

**硬规则**：任何阶段不得自动跨越下一阶段；任一阶段失败即停，不重试、不降级、不猜字段；失败后重跑须新方案、新窗口、新批准；第一次 S23 仍记 FAIL，不得追溯改写。

## 五、SHA-256 清单

### 快照文件（MUSE 独立复算，与 manifest 一致）

| 文件 | 字节 | SHA-256 |
|---|---|---|
| `S23-stageA2/app.py`（快照） | 15,222 | `f8d8065c66d428e3783a60746f9da276dfa390bae3b75895cc93938928dfa776` |
| `S23-stageA2/run_s23_once.py`（快照） | 8,276 | `59be34516366da0ba0839e78cc75f6212294f9596a27c85b3131aba1927565d6` |
| `S23-stageA2/manifest.csv` | 533 | `58e98fd762c98ff72362b0c8ee89e610f24fd1b039d33952820bbb56b5d37ac6` |

### 原件值（manifest 声明值，MUSE 未持有原件、无法逐字节核验）

| 文件 | 原件字节（manifest 声明） | 原件 SHA-256（manifest 声明，未独立核验） |
|---|---|---|
| `02-测试实例\07-工作台\backend\app.py` | 15,242 | `0215BE6FFE0A284EDBA4FC39D8ADE76DCE30C979B8A2ADA75A8985D5AC4F14B2` |
| `02-测试实例\run_s23_once.py` | 8,310 | `0561E8361ADB2600AEC04E15C6BA453BE8C18BA654E8FF72FD94724BAC0CB076` |

说明：GT 未能独立复算三份文件的 SHA-256（她只拿到 Git Blob SHA），本节即为补齐的证据链；原件值以 manifest 为准，MUSE 未持有原件，不得声称已核验原件。

### 修订交付物（四份，均在 `S23-stageA2-rev/`）

| 文件 | 字节 | SHA-256 |
|---|---|---|
| `s23_stageA2_simulation.py` | 34,787 | `8322cf242922707b2c45ada73531627ec6f050be167f88c6611ab721f001d41a` |
| `模拟运行输出-修订版-2026-12-01.txt` | 4,763 | `e4f8ef7d25e65e6b281637345d752b806e3907d2b84a40c35bfff48190b6c805` |
| `S23-stageA2-最小修正方案-修订版.md` | 17,479 | `af8a920a6c66b1917f8c2b42a430c2643d19bf247a67b32b651378653d888348` |
| 本报告 `S23-stageA2-技术调查报告-修订版.md` | 见 `SHA-256清单-2026-12-01.txt` | 见 `SHA-256清单-2026-12-01.txt` |

完整清单（含本报告与修正方案的字节数与 SHA-256）见同目录 `SHA-256清单-2026-12-01.txt`。

## 六、修改文件范围与风险

### 修改范围（只改一处）

- **只改**：D 盘隔离测试目录中的验收脚本 `run_s23_once.py`（新增提取 helper + 改 `request()` L61–74、L161–162）。详见 `S23-stageA2-最小修正方案-修订版.md`。
- **不碰**：`app.py`（正式代码）、正式数据库、监督程序 `s23_supervisor.py`、启动安全门 `s23_guard.py`、备份脚本、测试流程与验收标准（15 项验收表不变）、WAL/备份/恢复代码（L166–190）。
- **当前状态**：修正**未批准**（B 待凯哥批准）。本报告与修正方案只供 GT 审查；落地须凯哥批准后由 Codex 在本机执行。

### 风险清单

| # | 风险 | 说明与对策 |
|---|---|---|
| 1 | diff 曾按描述重构 | 已解决：本次 diff 已按快照原文逐行核对，行号与上下文以快照为准（快照 207 行） |
| 2 | `request()` 的 `token=` 可能发为 Bearer 而非 Cookie | 已解决：快照证实发为 `Cookie: session_token=<值>`（L65），改 Cookie 名即可 |
| 3 | Set-Cookie 可能含 `Secure` | 已解决：快照证实无 `Secure`；带 Secure 时拒绝明文发送的规则已写入提取逻辑（P0-2、T17） |
| 4 | 登录未真正成功（GT 假设③） | 已解决：假设③不成立，登录失败是非 200（见第二节第 5 项） |
| 5 | 直接重跑完整脚本 | **新增 P0**：`run_s23_once.py` 一跑就是完整链条（L166–190 自动续跑 WAL/备份/恢复/重启）；必须按第四节阶段门拆 D/E 各自审批，修正方案不提议重跑完整脚本 |
| 6 | overview 成功字段待确认 | 仍待确认（第二节第 4 项）；模拟用占位契约，D 阶段核对授权结果时须以真实字段为准，不得以占位字段代核 |
| 7 | 阶段越级 | A/B/C/D/E 按门走；任一失败即停，不自动进入下一阶段 |
| 8 | 追溯改写 | 第一次 S23 仍记 FAIL；修正后走新方案、新窗口、新批准 |

## 七、模拟测试说明与结果

模拟文件：`s23_stageA2_simulation.py`（标准库 only，mock 传输层，零真实网络）。运行：`python3 -B s23_stageA2_simulation.py`。输出记录：`模拟运行输出-修订版-2026-12-01.txt`。

| 用例 | 内容 | 结果 |
|---|---|---|
| T01 | 登录 JSON 只有三字段，无顶层 token（快照 L189–193 证实） | PASS |
| T02 | Set-Cookie 提取覆盖单头/多头/合并串；`getheader()` 只取首值、会漏其余头 | PASS |
| T03 | 登录→提取→overview 全链路，共用统一出口，带 Cookie 的请求只发往回环实例 | PASS |
| T04 | 异端口（18768）请求发前被拒，0 条发送 | PASS |
| T05 | 标准 CookieJar 对异端口仍附加 Cookie（证明 Cookie 不区分端口） | PASS |
| T06 | `localhost` 被拒（与 127.0.0.1 是不同 host） | PASS |
| T07 | 302 到异端口不跟随，异端口请求 0 条 | PASS |
| T08 | 无 Set-Cookie 即停止，overview 尝试 0 次 | PASS |
| T09 | 旧逻辑复现：`login["token"]` 报 `KeyError: 'token'`；L65 的 `session_token` 错名被服务端 401 拒绝 | PASS |
| T10 | 捕获日志均不含凭据；误记值会被过滤器替换 | PASS |
| T11 | 临时工作目录内新建文件 0 个 | PASS |
| T12 | `clear()` 后内存凭据为 `None`，无残留 | PASS |
| T13 | 运行输出全文不含凭据原文 | PASS |
| T14 | 登录接口返回 302：不跟随，凭据未存入内存，overview 尝试 0 次 | PASS |
| T15 | 登录响应有 Set-Cookie 但无 session：即停止，overview 尝试 0 次 | PASS |
| T16 | Cookie 缺少 HttpOnly：即停止，凭据未存入内存 | PASS |
| T17 | Cookie 带 Secure：拒绝明文发送，已发送请求均不带 Cookie | PASS |
| T18 | Cookie 重复设置：值相同可接受（全链路通过）；值不同即歧义凭据、停止 | PASS |
| T19 | overview 返回 200 但授权信息不符预期：即停止（占位契约，真实字段待确认） | PASS |

**汇总：19/19 通过，退出码 0。** 运行环境：Python 3.12.3，2026-12-01 21:51 CST。输出记录 4,763 字节；shell grep 复核：假 token 在输出记录中 0 命中；运行目录内无 `__pycache__`（以 `-B` 运行）。

**模拟的证明边界（必须说清）**：模拟证明的是**客户端逻辑**（提取、pin 源、失败即停止、凭据不外泄），不是真实服务的行为；它不连接真实服务、不验证真实登录、不验证真实 overview。真实验证属 D 阶段，须单独批准。

## 八、凭据安全核对（逐项对照修订版模拟代码）

| 风险点 | 模拟中的对照 | 结论 |
|---|---|---|
| 凭据落盘 | 流程本身不写文件（T11：临时目录 0 文件）；凭据只放内存变量；`clear()` 后为 `None`（T12）；输出记录不含凭据（T13 + shell grep 0 命中）；以 `-B` 运行，无字节码 | 不落盘（模拟内已证明；真实运行须同样以 `-B` 且证据提交前 grep 复核） |
| 凭据进日志 | 只记元数据（状态码、字段名、长度）；脱敏过滤器纵深防御（T10：捕获日志 0 含凭据；误记值被替换）；不记请求体、不打印响应头 | 不进日志（模拟内已证明） |
| 凭据转发到其他地址 | 源 pin + 传输层二次把关（T04/T06：异端口与 localhost 发前被拒，0 条发送）；302 不跟随（T07/T14：异端口 0 条）；无 Set-Cookie 即停止（T08/T15：overview 0 次）；Secure 拒绝明文发送（T17）；T05 证明 Cookie 本身不区分端口，故客户端 pin 不可少 | 不转发（模拟内已证明） |
| 旧逻辑复现 | T09：`login["token"]` 报 `KeyError: 'token'`（与 14:35 一致）；L65 的 `session_token` 错名被服务端 401 拒绝 | 修正针对的正是双 bug |
| 内存清理限度 | `clear()` 同长度覆写 + 删引用；CPython 字符串不可变，物理覆写无法保证；凭据生命以进程退出为终点 | 已尽力清理；局限已明示，不夸大 |

## 附录

- 交付文件（均在 `~/workspace/v1.3-phase2/S23-stageA2-rev/`）：本报告；`s23_stageA2_simulation.py`；`模拟运行输出-修订版-2026-12-01.txt`；`S23-stageA2-最小修正方案-修订版.md`；`SHA-256清单-2026-12-01.txt`。
- 引用来源：GT 第二轮 A2 独立审查意见（2026-12-01 21:46）；快照文件 `S23-stageA2/app.py`、`S23-stageA2/run_s23_once.py`、`S23-stageA2/manifest.csv`（提交 724910d8）；A 阶段报告与模拟（`S23-stageA/`，13/13）；GT 首次测试 FAIL 复核（`GT-S23首次测试FAIL复核及原因分析-2026-12-01.md`）；工作区副本 `07-工作台/backend/routes/api.py`（仅机制参考，旧版本，非权威）。
- 本报告未修改任何实际项目文件，未启动服务，未连接正式数据库，未重跑 S23，未执行 WAL、备份、恢复。模拟只用假 token `SESSION-TEST-PLACEHOLDER`，未输出任何真实凭据。
