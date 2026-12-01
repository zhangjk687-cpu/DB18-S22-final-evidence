# S23 A4 技术调查报告（修订版）

| 项目 | 内容 |
|---|---|
| 任务 | DB-18 / S23 登录认证故障技术调查（A4 修订：按 GT 第三轮复审意见修 3 项） |
| 修订依据 | GT 第三轮 A3 独立复审（2026-12-01 22:27，A3 暂缓签署，A3 三项原定修订基本通过，但审批门禁和代码实现仍有缺口） |
| 源码依据 | Codex 提交的真实脱敏源码快照（GitHub 固定提交 724910d8a19a631dba3872bf6b3c6c347cbd9fa2；本地 `~/workspace/v1.3-phase2/S23-stageA2/`，MUSE 已独立复算 SHA-256，见第五节） |
| 执行方 | MUSE（主责：技术调查与代码审查） |
| 审查方 | GT（独立审查）；Codex（提供源码、本机落地） |
| 日期 | 2026-12-01 |
| 阶段状态 | A4 修订（只读模拟）。B（改隔离脚本）未批准；C/D/E 按阶段门另行审批；**禁止直接重跑完整脚本**（GT 新增 P0，见第三节）；**A4 通过也不等于批准 B，更不等于批准 D 或 E**（GT 第三轮特别强调） |
| 结论总览 | 根因由真实源码证实：双 bug——`login["token"]` KeyError 与 `session_token` 错名；只修 JSON 读取，后续仍 401。A4 修三项：① P0 E 独立审批凭证（D 通过标记不能代替 E 审批；缺失、过期或不匹配立即拒绝；--wal-restore 参数本身不是审批）；② P1 D 标记四项逐项核对（stage/result/marker/instance，任一不符即拒绝；补旧标记重复使用、错误实例、标记篡改、无效标记测试）；③ P1 MODE 作用域修正（显式参数传递，不依赖隐式全局变量）。修订版模拟 39/39 通过。**证据边界**：模拟建模的是 MockScriptRun，不是真实修改后的脚本；39/39 不能升级为真实脚本安全验收通过（见第三节第四项与第七节对照表） |

## 事实分层声明（本报告的证据纪律）

本报告严格区分三类内容，绝不混淆：

**① 快照源码证实**：来自 `S23-stageA2/` 三份快照文件（MUSE 已独立复算 SHA-256，与 manifest 一致），行号引用逐行核对过原文。快照共 `app.py` 322 行、`run_s23_once.py` 207 行；Codex 的行号引用全部准确。

**② 工作区副本参考**：`07-工作台/backend/routes/api.py`（338 行）与 `07-工作台/backend/app.py`（295 行）是旧版本工作台副本，**非权威**，仅作机制参考；凡引自副本的结论均明确标注“副本参考”，不与快照证实混用。

**③ 推断**：明确标注“推断”的内容，未经源码证实，不得当作事实引用。

另：manifest 声明的原件 SHA-256（见第五节）是 manifest 的声明值；MUSE 未持有原件，无法对原件逐字节核验，此点已明确标注。

**④ 标准库实测**：本修订新增一类依据——CPython 3.12.3 标准库源码实测（本机 Python 3.12.3，与 A2 运行环境同一版本）。`http.client.HTTPResponse.getheader()` 的语义以实测源码为准，见第三节第二项。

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
| 3 | `run_s23_once.py` 原文；L65 的实际角色；`request()` 的 `token=` 参数最终发出的头形态 | **已确认**：快照共 207 行；L65 在 `request()` 定义内，是**使用处**（构造 `Cookie` 请求头），发为 `Cookie: session_token=<值>`，**不是** `Authorization: Bearer`；L66–74 全程不读响应头；L161–162 如第一节所引；L166–194 为 WAL/备份/恢复/重启段（见第三节第一项） | 快照证实 |
| 4 | `/api/overview` 成功响应的具体字段 | **仍待确认**：成功字段是 `db_service.overview_stats()` 的输出，不在已提供文件里。模拟用 `{"status": "ok"}` 占位并明确标注，不许把占位字段当成真实字段引用 | 副本参考：`routes/api.py` L153–157，`overview(token)` = `require_session` + `require_permission("01","view")` + `db_service.overview_stats()`；字段本身待确认 |
| 5 | 登录失败时的业务响应形态（GT 假设③：HTTP 200 + 错误内容？） | **已解决，假设③不成立**：登录失败是非 200。快照证实错误按状态码返回（`app.py` L159，`ApiError` 分支 `_send_json(e.status, payload)`）；副本参考：`routes/api.py` L95–97，登录失败 `raise ApiError(401, "用户名或密码错误")`；`run_s23_once.py` L70–71 非 200 即抛错。登录失败走非 200 分支，提取步骤因状态码失败而停止，是正确的失败信号 | 快照证实（错误按状态码返回）+ 副本参考（具体 401） |

## 三、GT 第三轮复审三项修复的逐项落实

### 第一项（P0）——E 独立审批凭证：D 通过标记不能代替 E 审批

- **GT 要求**：A3 方案第六节规定 E 的真实执行仍须单独批准（凯哥 + GT），但 `run_stage_e()` 实际展示的检查只有模式是否为 wal-restore、D 通过标记是否存在、标记中的 marker 是否与本次运行一致，随后就进入 WAL TRUNCATE、备份复制、恢复验证、integrity_check、再次启动。代码没有展示独立审批凭证的验证。D 通过标记只能证明 D 曾经通过，不能证明凯哥已经批准 E。必须增加独立的 E 审批凭证，缺失、过期或不匹配立即拒绝；不能把 `--wal-restore` 参数本身当作审批。
- **修订设计**（详见最小修正方案第七节）：
  - 凭证文件：`00-审批与基线/S23-E审批.json`（方案设计，A 阶段不落地实现、不签发；签发属 E 阶段批准动作，须凯哥 + GT 另行批准后才产生真实凭证文件）。
  - 凭证字段（缺一不可，任一不符即拒绝）：`stage` 必须为 `"E"`；`instance` 必须绑定本次项目实例 `DB18-S23-ISOLATION-20261201`；`d_marker` 必须绑定本次运行的 D 通过标记值；`approvers` 必须同时含凯哥与 GT（缺一即拒绝）；`approved_at` 与 `expires_at` 明确批准时间与有效窗口，当前时间不在窗口内（过期或未生效）即拒绝；`approval_id` 唯一编号，便于审计追溯。
  - 验证位置：`run_stage_e()` 函数首行，在模式检查与 D 标记四项核对之后、任何 E 操作之前验证；验证失败即 `RuntimeError` 失败即停止，不执行 WAL、备份、恢复及 integrity_check 的任何一项。
  - `--wal-restore` 参数本身不是审批：只决定进入哪个入口，不代表任何批准；无凭证、凭证过期、凭证绑定错误时，即使 flag 正确也拒绝。
- **证明**：模拟 T27（有 D 标记、无 E 审批：拒绝，计数器全 0）、T28（E 审批绑定错误实例：拒绝）、T29（E 审批绑定错误 D 标记：拒绝）、T30（审批凭证过期：拒绝）、T31（D 和 E 审批全部有效：仅证明可以通过门禁，入口记录 1 次，E 操作计数器仍全 0——仍不执行真实 E 操作）、T38（批准人不全、缺 GT：拒绝）、T39（凭证 stage 不是 E：拒绝）。
- **对应修正方案**：第七节（E 审批凭证设计与 diff）+ 第八节静态检查新增 S15–S17。

### 第二项（P1-1）——D 标记四项逐项核对 + 加固方向

- **GT 要求**：方案文字要求检查 stage=D、result=pass、marker 一致、instance 一致，但展示的 `run_stage_e()` 代码实际只检查 `d_marker.get("marker") != marker`。需要统一，四项全部逐项核对；并补充标记文件是否来自当前项目实例、是否为当前有效运行产生、是否存在旧标记被重复使用的可能、标记文件是否可以被非授权进程修改。D 标记不应只是一个可随意复制的普通 JSON 文件。
- **修订做法**（详见最小修正方案第七节）：
  - `verify_d_marker()`（模拟）/ `run_stage_e()` 首行（方案）四项逐项核对：`stage == "D"`、`result == "pass"`、`marker` 与本次运行一致、`instance` 与本次项目实例一致；任一不符即拒绝。A3 的“只查 marker”现予统一。
  - 旧标记重复使用：marker 值按运行唯一（隔离样本 marker 每次运行不同）；上一轮运行的旧 marker 与本次期望值不一致即拒绝。模拟 T34 证明。
  - 标记篡改：`result` 被改为非 pass 或 `stage` 被改，均在四项核对中被拒绝。模拟 T36 证明（两种子情形）。
  - 无效标记：`None` 或缺字段的空对象即拒绝。模拟 T37 证明。
  - 错误实例：`instance` 与本次项目实例不一致即拒绝。模拟 T35 证明。
- **D 标记加固方向（只做方案、不落地实现）**：D 标记当前只是一个普通 JSON 文件，可被任何能写该目录的进程复制或改写，A4 不把这一点当作已解决，只提出加固方向供 B/C 阶段定稿：
  1. 目录与文件权限：标记文件置于 `00-审批与基线/`，沿用 DB-18 权限模型收紧 ACL——仅执行账户与管理员可写，其余只读；C 阶段静态检查核对该文件 Owner 与 ACL（新增 S18）。
  2. 内容绑定：标记内除四项外，追加本次运行的正式库基线摘要（`source_state()` 前后对账的 digest）与样本 marker 的绑定关系；复制到其他运行或实例的标记因基线摘要不符而失效。
  3. 时效绑定：标记内 `date` 须与批准窗口日期一致；过期窗口的标记不得复用（T34 的 marker 值核对已覆盖此情形，`date` 字段作为审计辅助）。
  4. 远期（不在本次方案内）：由批准方对标记内容做签名（如 HMAC，密钥由批准方持有），`run_stage_e()` 验签后才认；密钥管理与签发流程须凯哥 + GT 另行定，不在本修订内实现。
- **证明**：模拟 T34（旧标记重复使用：拒绝）、T35（错误实例：拒绝）、T36（标记篡改两种子情形：均拒绝）、T37（无效标记两种子情形：均拒绝）；T22（无 D 标记：拒绝）仍通过。
- **对应修正方案**：第七节（四项核对 diff + 加固方向）+ 第八节静态检查新增 S18。

### 第三项（P1-2）——MODE 作用域修正：显式参数传递

- **GT 要求**：A3 方案代码中 `main()` 内赋值 `MODE = "auth-only" if ns.auth_only else "wal-restore"`，而 `run_stage_e()` 内读 `if MODE != "wal-restore"`。Python 中 `main()` 内部赋值的 MODE 是局部变量，不会自动成为 `run_stage_e()` 可以读取的全局变量；直接照示例落地，E 入口可能出现 `NameError`。建议将模式作为显式参数传递。
- **修订做法**（详见最小修正方案第六节）：`run_stage_e()` 签名改为 `run_stage_e(mode, d, db, marker, expected, e_approval)`，模式作显式参数；`main()` 调用时传 `run_stage_e(MODE, d, db, marker, expected, e_approval)`；函数内不再读取任何名为 `MODE` 的全局变量；`main()` 内仍可用局部变量 `MODE` 做分支，但不得被其他函数读取。
- **对照证明**：模拟 T33——(a) 旧形状复现：本模块无全局 `MODE`，调用旧形状即报 `NameError`（GT 的判断成立）；(b) 新形状显式传 `mode="auth-only"` 即拒绝；(c) 显式传 `mode="wal-restore"` 且门禁全开即进入（仍不执行 E 操作，计数器全 0）。另断言 `"MODE" not in globals()`。
- **对应修正方案**：第六节（签名 diff）+ 第八节静态检查新增 S19（grep 全文件不得有 `run_stage_e` 内读全局 `MODE`）。

### 第四项——39/39 的证据边界（GT 第三轮复审第五节，必须说清）

A3 的模拟确实增加了 D/E 隔离测试，但它模拟的是 MockScriptRun，而不是实际修改后的 `run_s23_once.py`。A4 同样如此。因此：

| 结论 | 当前证据 |
|---|---|
| Cookie 解析逻辑 | 模拟通过（T01、T02、T18、T24、T25） |
| 重复 HttpOnly 检查 | 模拟通过（T16、T24、T25） |
| D 成功后不调用 E | 模拟通过（T20、T32） |
| 无 D 标记拒绝 E | 模拟通过（T22） |
| 无 E 审批拒绝 E | 模拟通过（T27–T30、T38、T39） |
| D 标记四项逐项核对 | 模拟通过（T34–T37） |
| MODE 显式参数 | 模拟通过（T33，含旧形状 NameError 对照） |
| 无参数拒绝运行 | 模拟通过（T26） |
| 真实脚本的 argparse 分发 | 尚未实际验证 |
| 真实脚本的 finally 执行顺序 | 尚未实际验证 |
| E 独立审批机制 | 尚未实现并验证（A4 只做了方案 + 模拟） |
| 真实 overview 字段 | 仍待确认（第二节第 4 项） |

**39/39 不能直接升级为真实脚本安全验收通过。** 本修订的模拟证明的是模拟客户端逻辑与入口门禁逻辑；真实脚本的 argparse 分发、finally 执行顺序、E 审批凭证的签发与验证、真实 overview 字段，均须在 B（改脚本）→ C（静态检查）→ D/E（单独批准的真实验证）中逐项验证。本报告与修正方案不把模拟结果说成真实验收。

### A3 三项的持续状态（A4 未改动的部分，仍有效）

- P0 D/E 确定性隔离：`--auth-only` 认证专用入口（overview 校验成功后立即正常退出，代码结构上绝不进入 L166–194）；E 另设独立入口 `--wal-restore`；无 flag 拒绝运行。证明：T20、T21、T22、T23、T26（A4 改：T23 门禁全开现须 D 标记 + E 审批双全；T21/T22 已按显式参数改写，仍通过）。
- P1 T02：`getheader()` 标准库合并语义已纠正（A2“只取首值”是错的）；合并串有损性证明保留；提取与属性检查走 `getheaders()` 列表。证明：T02。
- P1 重复 Cookie HttpOnly 逐条检查：每一条 session 都必须有 HttpOnly，任意一条不满足即停止。证明：T24、T25；T16、T18 仍通过。
- P0-1 登录统一安全请求出口：login 与 overview 共用 `_request()`，固定协议 http、主机 127.0.0.1、端口 18767 三项全等才发，3xx 一律拒绝，每次发凭据前重验源。证明：T03、T04、T06、T07、T14。
- P0-2 Secure 闭环：提取时校验 Secure 标志；带 Secure 的 Cookie 一律拒绝经明文 HTTP 发送；不为通过测试忽略 Secure；不擅自给生产源码加 Secure。真实服务端 Cookie 无 Secure（快照证实）。证明：T17。
- P1-1 多 Set-Cookie 解析：`getheaders()` 列表逐条解析；单个头值内含逗号合并时按“逗号后紧跟 Cookie 名=”拆分；重复设置且值不一致时歧义停止。证明：T02、T18。
- P1-2 六类异常模拟用例：T14–T19 全部通过（登录 302、缺 session、缺 HttpOnly、带 Secure、重复设置、overview 200 但授权不符预期）。
- 新增 P0（禁止直接重跑完整脚本）：本修订以 --auth-only / --wal-restore 双入口 + E 独立审批凭证落实（见本节第一项）；模拟只建模登录 + overview 与 D/E 入口门禁，不建模 WAL/备份/恢复的真实执行。


## 四、阶段审批门 A / B / C / D / E 的设计

| 门 | 内容 | 准入条件 | 通过标准 | 批准方 | 越级规则 |
|---|---|---|---|---|---|
| A | 纯模拟 | GT 任务书；不碰实际文件、不启动服务 | 技术调查报告 + 模拟 39/39 + 最小修正方案，GT 独立审查通过 | GT 独立审查（本交付即 A4 修订） | 不通过则停，不进入 B |
| B | 仅隔离验收脚本修正 | A 通过 + 凯哥明确批准 | 按修正方案改 `run_s23_once.py` 登录认证相关行 + 入口模式重构；L166–194 移入 `run_stage_e()`；E 审批凭证验证落地；不改其他文件 | 凯哥批准后 Codex 本机执行 | 未批不得改；改完不自动进入 C |
| C | 静态检查 | B 完成 | 修正方案第八节的静态检查表全过（S1–S19，含新增 S12–S14 入口检查、S15–S17 E 审批检查、S18 D 标记权限检查、S19 MODE 作用域检查） | GT 独立审查 | 不通过则停，不进入 D |
| D | 认证验证（单独批准） | C 通过 + 单独批准 | 以 `--auth-only` 实际启动隔离实例，验证登录 + overview 授权结果符合预期；通过后即正常退出，不续跑 WAL/备份/恢复；保存 D 通过标记；归档证据 | 单独批准（凯哥 + GT） | D 通过不自动进入 E；D 失败即停 |
| E | WAL、备份及恢复测试（单独批准） | D 通过 + 单独批准 + D 通过标记存在 + **E 独立审批凭证有效** | 以 `--wal-restore` 执行 WAL TRUNCATE、独立复制、备份、恢复验证、`integrity_check`、再次启动；`run_stage_e()` 首行验证 E 审批凭证（缺失、过期或不匹配即拒绝）；正式库前后对账一致 | 单独批准（凯哥 + GT） | E 通过后仍须生产上线单独批准 |

**硬规则**：任何阶段不得自动跨越下一阶段；任一阶段失败即停，不重试、不降级、不猜字段；失败后重跑须新方案、新窗口、新批准；第一次 S23 仍记 FAIL，不得追溯改写。**A4 通过也不等于批准 B，更不等于批准 D 或 E**（GT 第三轮特别强调）。

**时间标注**：模拟运行时间统一用 Asia/Shanghai（UTC+8）并明确标注 `CST`（A3 起已统一；A2 输出 `13:51:55` 是未标注的 UTC，与清单 `21:51 CST` 是同一时刻）。本轮输出时间见第七节。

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

### 修订交付物（五份，均在 `S23-stageA4/`）

完整清单（含本报告与修正方案的字节数与 SHA-256）见同目录 `SHA-256清单-A4-2026-12-01.txt`。

## 六、修改文件范围与风险

### 修改范围

- **只改**：D 盘隔离测试目录中的验收脚本 `run_s23_once.py`（新增提取 helper + 改 `request()` L61–74、L161–162 + 入口模式重构：`--auth-only` / `--wal-restore` 双入口，E 代码 L166–194 移入 `run_stage_e()`；A4 增：`run_stage_e()` 签名改为显式参数 + D 标记四项核对 + E 审批凭证验证落地）。详见 `S23-stageA4-最小修正方案-修订版.md`。
- **不碰**：`app.py`（正式代码）、正式数据库、监督程序 `s23_supervisor.py`、启动安全门 `s23_guard.py`、备份脚本、测试流程与验收标准（15 项验收表不变）、D 通过标记以外的任何新增文件。
- **当前状态**：修正**未批准**（B 待凯哥批准）。本报告与修正方案只供 GT 审查；落地须凯哥批准后由 Codex 在本机执行。

### 风险清单

| # | 风险 | 说明与对策 |
|---|---|---|
| 1 | diff 曾按描述重构 | 已解决：本次 diff 已按快照原文逐行核对，行号与上下文以快照为准（快照 207 行）；入口重构的 diff 以 L150–203 原文为准，见修正方案第六节 |
| 2 | `request()` 的 `token=` 可能发为 Bearer 而非 Cookie | 已解决：快照证实发为 `Cookie: session_token=<值>`（L65），改 Cookie 名即可 |
| 3 | Set-Cookie 可能含 `Secure` | 已解决：快照证实无 `Secure`；带 Secure 时拒绝明文发送的规则已写入提取逻辑（P0-2、T17） |
| 4 | 登录未真正成功（GT 假设③） | 已解决：假设③不成立，登录失败是非 200（见第二节第 5 项） |
| 5 | 直接重跑完整脚本 | **新增 P0，已落实为代码结构**：`--auth-only` 在 overview 校验后 `return`，E 代码文本上位于 `return` 之后，不可达；无 flag 拒绝运行；E 另设独立入口 + D 标记门禁 + E 审批凭证验证（T20–T23、T26、T27–T32 证明） |
| 6 | overview 成功字段待确认 | 仍待确认（第二节第 4 项）；模拟用占位契约，D 阶段核对授权结果时须以真实字段为准，不得以占位字段代核 |
| 7 | 阶段越级 | A/B/C/D/E 按门走；任一失败即停，不自动进入下一阶段；A4 通过也不等于批准 B/D/E |
| 8 | 追溯改写 | 第一次 S23 仍记 FAIL；修正后走新方案、新窗口、新批准 |
| 9 | D 通过标记被伪造或错用 | 对策：标记文件只由 `--auth-only` 成功运行写入，含 stage/result/marker/实例名四项；`run_stage_e()` 首行四项逐项核对，不匹配即拒绝（T34–T37 证明）；标记本身不是批准，E 仍须单独批准；加固方向见第三节第二项（权限收紧、内容绑定、时效绑定、远期验签），只做方案、不落地 |
| 10 | `--auth-only` 的 `return` 绕过 `finally` 的基线核对 | 不成立：Python 的 `try` 内 `return` 仍执行 `finally` 块（停实例、恢复配置、正式库基线核对）；模拟 T20、T32 证明基线核对已执行 |
| 11 | E 审批凭证缺失、过期或被错用 | **A4 P0，已落实为入口验证**：`run_stage_e()` 首行验证 E 审批凭证——stage、实例、D 标记绑定、双批准人、有效窗口、approval_id，任一不符即拒绝（T27–T31、T38、T39 证明）；凭证签发属 E 阶段批准动作，A 阶段不签发真实凭证 |
| 12 | `run_stage_e()` 读全局 `MODE` 报 NameError | **A4 P1-2，已修正**：签名改为显式参数 `run_stage_e(mode, ...)`，`main()` 显式传参；旧形状复现 NameError 作对照（T33 证明） |
| 13 | 模拟结果被误读为真实验收 | **必须说清**：39/39 证明的是模拟逻辑，不是真实脚本；真实 argparse 分发、finally 顺序、E 审批机制、真实 overview 字段均尚未实际验证（见第三节第四项对照表）；不得把模拟通过说成真实验收通过 |

## 七、模拟测试说明与结果

模拟文件：`s23_stageA4_simulation.py`（标准库 only，mock 传输层，零真实网络）。运行：`python3 -B s23_stageA4_simulation.py`。输出记录：`模拟运行输出-修订版-2026-12-01.txt`。

| 用例 | 内容 | 结果 |
|---|---|---|
| T01 | 登录 JSON 只有三字段，无顶层 token（快照 L189-193 证实） | PASS |
| T02 | Set-Cookie 提取覆盖单头/多头/合并串；`getheader()` 按标准库语义以 `", "` 合并返回（A2“只取首值”是错的，现纠正）；合并串有损（值含逗号时错切） | PASS |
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
| T19 | overview 返回 200 但授权信息不符合预期：即停止（占位契约，真实字段待确认） | PASS |
| T20 | --auth-only：D 成功后正常退出；E 入口调用 0 次；E 操作计数器全 0；正式库基线核对已执行 | PASS |
| T21 | --auth-only 下直接调用 E 入口：函数首行自检即拒绝；计数器全 0 | PASS |
| T22 | --wal-restore 无 D 通过标记：E 入口拒绝；计数器全 0 | PASS |
| T23 | --wal-restore + D 标记：门禁全开、入口记录 1 次；E 操作计数器仍全 0（模拟只建模门禁，不执行） | PASS |
| T24 | 重复 Cookie 属性不一致（一条有 HttpOnly、一条没有）：逐条检查即停止；overview 尝试 0 次 | PASS |
| T25 | 重复 Cookie 两条都有 HttpOnly、同值：接受，全链路通过 | PASS |
| T26 | 无 flag：拒绝运行；已发送 0 条 | PASS |
| T27 | 有 D 标记、无 E 审批：拒绝；--wal-restore 参数本身不是审批；E 操作计数器全 0 | PASS |
| T28 | E 审批绑定错误实例：拒绝；E 操作计数器全 0 | PASS |
| T29 | E 审批绑定错误 D 标记：拒绝；E 操作计数器全 0 | PASS |
| T30 | 审批凭证过期（23:30 已过 23:00 有效期）：拒绝；E 操作计数器全 0 | PASS |
| T31 | D 和 E 审批全部有效：仅证明可以通过门禁；E 操作计数器仍全 0，仍不执行真实 E 操作 | PASS |
| T32 | auth-only 成功后 E 操作计数器为零；auth-only 不查 E 审批；正式库基线核对已执行 | PASS |
| T33 | 旧形状调用报 NameError（本模块无全局 MODE）；新形状显式传参：mode=auth-only 即拒绝，mode=wal-restore 门禁全开即进入、E 操作计数器仍全 0 | PASS |
| T34 | 旧标记重复使用：marker 与本次运行不一致，拒绝 | PASS |
| T35 | D 标记 instance 与本次项目实例不一致，拒绝 | PASS |
| T36 | 标记篡改：result=fail 与 stage=X 两种子情形均拒绝 | PASS |
| T37 | 无效标记：None 与缺字段空对象均拒绝 | PASS |
| T38 | E 审批批准人不全（缺 GT）：拒绝；E 操作计数器全 0 | PASS |
| T39 | E 审批 stage 不是 E：拒绝；E 操作计数器全 0 | PASS |

**汇总：39/39 通过，退出码 0。** 运行环境：Python 3.12.3，2026-12-01 22:30:20 CST，时间统一标注 CST（见第四节）。输出记录 8,800 字节；shell grep 复核：假 token 在输出记录中 0 命中；运行目录内无 `__pycache__`（以 `-B` 运行）；复跑除时间行外输出逐行一致。

**模拟的证明边界（必须说清，GT 第三轮复审第五节）**：模拟证明的是**模拟客户端逻辑与入口门禁逻辑**（提取、pin 源、失败即停止、凭据不外泄、D/E 入口门禁、E 审批凭证验证、D 标记四项核对、MODE 显式参数），不是真实服务的行为，也不是真实修改后脚本的行为——模拟建模的是 MockScriptRun，不是实际修改后的 `run_s23_once.py`。它不连接真实服务、不验证真实登录、不验证真实 overview、不执行 WAL/备份/恢复。真实脚本的 argparse 分发、finally 执行顺序、E 审批机制、真实 overview 字段均尚未实际验证，须在 B→C→D/E 中逐项验证。**39/39 不能直接升级为真实脚本安全验收通过。**

## 八、凭据安全核对（逐项对照修订版模拟代码）

| 风险点 | 模拟中的对照 | 结论 |
|---|---|---|
| 凭据落盘 | 流程本身不写文件（T11：临时目录 0 文件）；凭据只放内存变量；`clear()` 后为 `None`（T12）；输出记录不含凭据（T13 + shell grep 0 命中）；以 `-B` 运行，无字节码 | 不落盘（模拟内已证明；真实运行须同样以 `-B` 且证据提交前 grep 复核） |
| 凭据进日志 | 只记元数据（状态码、字段名、长度）；脱敏过滤器纵深防御（T10：捕获日志 0 含凭据；误记值被替换）；不记请求体、不打印响应头 | 不进日志（模拟内已证明） |
| 凭据转发到其他地址 | 源 pin + 传输层二次把关（T04/T06：异端口与 localhost 发前被拒，0 条发送）；302 不跟随（T07/T14：异端口 0 条）；无 Set-Cookie 即停止（T08/T15：overview 0 次）；Secure 拒绝明文发送（T17）；T05 证明 Cookie 本身不区分端口，故客户端 pin 不可少 | 不转发（模拟内已证明） |
| 旧逻辑复现 | T09：`login["token"]` 报 `KeyError: 'token'`（与 14:35 一致）；L65 的 `session_token` 错名被服务端 401 拒绝 | 修正针对的正是双 bug |
| 内存清理限度 | `clear()` 同长度覆写 + 删引用；CPython 字符串不可变，物理覆写无法保证；凭据生命以进程退出为终点 | 已尽力清理；局限已明示，不夸大 |
| D/E 越级 | T20：--auth-only 成功后 E 入口 0 次、计数器全 0；T21：E 函数首行自检拒绝；T22：无 D 标记拒绝；T26：无 flag 拒绝运行；T27–T31、T38、T39：E 审批缺失、过期、错绑、批准人不全均拒绝，仅双审批有效时可通过门禁（仍不执行 E 操作）；T32：auth-only 成功后计数器为零 | 不越级（模拟内已证明；真实落地须 C 阶段静态检查 S12–S17 再核） |
| D 标记错用 | T34：旧标记重复使用拒绝；T35：错误实例拒绝；T36：篡改两种子情形均拒绝；T37：无效标记两种子情形均拒绝；T22：无标记拒绝 | 四项逐项核对已证明（模拟内）；标记文件本身的权限加固见第三节第二项，只做方案、不落地 |
| MODE 作用域 | T33：旧形状报 NameError（对照）；新形状显式传参，mode=auth-only 拒绝、mode=wal-restore 门禁全开进入、计数器全 0 | 已修正（模拟内已证明；真实落地须 C 阶段静态检查 S19 再核） |

## 附录

- 交付文件（均在 `~/workspace/v1.3-phase2/S23-stageA4/`）：本报告；`s23_stageA4_simulation.py`；`模拟运行输出-修订版-2026-12-01.txt`；`S23-stageA4-最小修正方案-修订版.md`；`SHA-256清单-A4-2026-12-01.txt`。
- 引用来源：GT 第三轮 A3 独立复审（2026-12-01 22:27，A3 暂缓签署）；GT 第二轮复审（2026-12-01 22:15）；快照文件 `S23-stageA2/app.py`、`S23-stageA2/run_s23_once.py`、`S23-stageA2/manifest.csv`（提交 724910d8）；A3 修订报告与模拟（`S23-stageA3/`，26/26）；A2 修订报告与模拟（`S23-stageA2-rev/`，19/19）；GT 首次测试 FAIL 复核（`GT-S23首次测试FAIL复核及原因分析-2026-12-01.md`）；工作区副本 `07-工作台/backend/routes/api.py`（仅机制参考，旧版本，非权威）；CPython 3.12.3 `http.client.HTTPResponse.getheader` 源码（本机实测）。
- 本报告未修改任何实际项目文件，未启动服务，未连接正式数据库，未重跑 S23，未执行 WAL、备份、恢复。模拟只用假 token `SESSION-TEST-PLACEHOLDER`，未输出任何真实凭据。
