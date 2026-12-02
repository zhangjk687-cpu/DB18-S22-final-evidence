# S23 A13 最小修正方案（修订版）

- 针对：GT 第十一轮 A12 独立审查的两项 P1 补充（A12 六份交付物全部核实，SHA-256 独立复算 6/6 一致，153/153 模拟结果接受；P1-1 残留清理主体通过、P1-2 统一释放封装主体通过、renew_lease 与 _takeover_lock 通过；但发现两个新问题，整体暂缓签署，增加 A13 两项 P1 补充，不批准 B/C/D/E）。
- 性质：只改模拟代码（`MockScriptRun`）与模拟测试；不改真实项目文件、不启动服务、不连正式数据库、不执行 WAL/备份/恢复。真实脚本的对应修改须另行出方案、另行审批（B 阶段）。
- 原则：最小改动——只修两项 P1 指出的互斥锁短写检测与 `recover()` 安全门；T01–T152 全部保留；T153 按 GT 明令修订断言（旧断言/新断言/改动理由见调查报告第一节（三））；T102/T113 断言保留；不扩大范围，不重构无关代码。

## 第一节 目标

1. 互斥锁创建写入的静默短写不得宣称成功：`_mutex_acquire()` 的 `os.write()` 后立即检查实际写入字节数，短写一律按写入失败处理，走现有身份核验清理流程；无法确认身份时保留现场、报告人工恢复；绝不返回 token。
2. `recover()` 不得在未取得互斥锁、或互斥锁释放失败的情况下继续恢复：设前置安全门，两条失败路径立即停止，不得删除 `claim.lock`；只有取得互斥锁且成功释放，才允许继续后续恢复。
3. 失败不得被错误标记为成功：释放/获取失败须记入动作清单，原始 `claim.lock` 与互斥锁现场保留；原有恢复动作（`"broke-expired-lock"`）不得在未完成的恢复里出现。
4. 检查全部 `recover()` 分支，不能存在绕过安全门的路径。
5. 新增测试只针对上述真实问题（T154、T155），修订测试只针对 GT 明令纠正的错误预期（T153），不凑数。

## 第二节 P1-1 修法：`_mutex_acquire()` 短写检测

### 2.1 改前（A12 L2323 起，写块 L2368–2402）

```python
written = os.write(fd, payload)
if self.fail_mutex_write_mode == "fsync":
    raise OSError("模拟互斥锁文件 fsync 失败")
os.fsync(fd)
```

全文件 `grep` 证实：A12 没有任何 `written == len(payload)` 检查（0 命中）。`os.write()` 返回实际写入字节数，不保证等于请求长度；静默短写时函数照常 fsync、关 fd、返回 token，锁文件实为截断 JSON（见调查报告第一节（一））。

### 2.2 改后（A13 L2347–2444，写块 L2396–2430，检查 L2417–2425）

```python
if self.fail_mutex_write_mode == "write-short":
    # A13 测试注入（仅测试用）：只写前 10 字节且不抛异常，
    # 模拟 os.write() 静默短写；随后长度检查须捕获，不得
    # 走到 fsync / 返回 token。
    written = os.write(fd, payload[:10])
else:
    written = os.write(fd, payload)
if written != len(payload):
    # A13 P1-1：短写一律按写入失败处理——抛 OSError，走
    # 现有 except OSError → _cleanup_residual_mutex()
    # 身份核验清理流程；不 fsync、不返回 token。
    raise OSError(
        "互斥锁文件短写：实际写入 %d 字节，请求 %d 字节"
        % (written, len(payload)))
if self.fail_mutex_write_mode == "fsync":
    raise OSError("模拟互斥锁文件 fsync 失败")
os.fsync(fd)
```

- 检查点在 `fsync` 注入分支之前：短写不走到 `fsync`，更不返回 token。
- 短写抛出的 `OSError` 走现有 `except OSError` 分支（A13 L2431–2449）：调 `_cleanup_residual_mutex(fd, token, written)` 身份核验清理；截断内容无法解析时清理返回 `False`，拒绝消息为“互斥锁写入失败：…；残留互斥锁身份无法确认，已保留现场，须人工恢复（失败即停止）”；内容完整且归属本进程本次创建时清理返回 `True`，拒绝消息为“已清理”。不重试。
- `_cleanup_residual_mutex()` 本身未改（A13 L2463–2510，A12 身份核实规则继续适用）。
- `_mutex_acquire()` docstring 追加 A13 P1-1 说明（A13 L2357–2361）。

### 2.3 测试注入

- `DiskClaimStore` 的 `fail_mutex_write_mode` 新增一档 `"write-short"`（A13 L2233–2236）：只写前 10 字节且不抛异常。原有三档（`"write-empty"` / `"write-partial"` / `"fsync"`）行为未变。
- 新增 T154（见第五节）。

## 第三节 P1-2 修法：`recover()` 互斥锁安全门

### 3.1 改前（A12 L3131 起，意向清理 L3146–3151）

```python
cleanup_result = self._cleanup_stale_intent()
if cleanup_result.get("mutex_release_failed"):
    actions.append("intent-cleanup-mutex-release-failed")
# ——无 acquired 检查、无 return、无阻断——
intent_path = self.lock_path + ".takeover"
...
os.unlink(self.lock_path)
actions.append("broke-expired-lock")
```

`_cleanup_stale_intent()` 返回 `{"acquired": False, "mutex_release_failed": False}`（互斥锁获取失败）与 `{"acquired": True, "mutex_release_failed": True}`（释放失败）两种危险结果时，`recover()` 均继续创建意向并删除 `claim.lock`（见调查报告第一节（二））。

### 3.2 改后（A13 L3172–3235，安全门 L3193–3208）

```python
cleanup_result = self._cleanup_stale_intent()
if not cleanup_result.get("acquired"):
    actions.append("recover-refused-mutex-not-acquired")
    return actions
if cleanup_result.get("mutex_release_failed"):
    actions.append("intent-cleanup-mutex-release-failed")
    actions.append("recover-refused-mutex-release-failed")
    return actions
# 只有 acquired=True 且 mutex_release_failed=False 才继续后续恢复。
```

- `acquired=False`：动作清单追加 `"recover-refused-mutex-not-acquired"`，立即返回。不得创建接管意向、不得删除 `claim.lock`、不得清理 `.tmp`；保留原始 `claim.lock`、意向文件及互斥锁现场。
- `mutex_release_failed=True`：原有失败记录 `"intent-cleanup-mutex-release-failed"` 保留（不得静默），追加 `"recover-refused-mutex-release-failed"`，立即返回。不得删除 `claim.lock`。
- 安全门之后的主路径逐行未变：意向创建、二次确认、`os.unlink(self.lock_path)` 记 `"broke-expired-lock"`、`.tmp` 清理；唯一 `os.unlink(self.lock_path)` 在安全门之后（A13 L3218），门前无任何删锁路径。
- `recover()` docstring 追加 A13 P1-2 安全门说明（A13 L3183–3191）。

### 3.3 全部 `recover()` 分支排查（无绕过路径）

| 定义 | 位置 | 是否受安全门约束 / 是否绕过 |
|---|---|---|
| `DiskClaimStore.recover()` | A13 L3172 | 受门约束；唯一调用 `_cleanup_stale_intent()` 并删除 `claim.lock` 的恢复入口；门前无删锁路径 |
| `WatermarkHistory.recover()` | A13 L3898 | 不调用 `_cleanup_stale_intent()`、不碰 `claim.lock`、不碰互斥锁（水位历史链 `.bak` 恢复）；不是绕过路径 |
| `WatermarkStore.recover_temp()` | A13 L3652 | 只删水位 `.tmp`；不碰 `claim.lock` 与互斥锁；不是绕过路径 |

### 3.4 设计说明（交 GT 第十二轮裁定）

- 安全门拒绝时 `.tmp` 清理也被一并停止：`recover()` 的 `.tmp` 清理在函数末尾、与删锁同一返回路径上，GT 要求“立即停止恢复”，本轮按最严的 fail-closed 解读执行；`.tmp` 留待下次成功取得互斥锁后的恢复处理。若 GT 认为 `.tmp` 清理可继续，本轮设计须调整。
- 拒绝时动作清单记专用拒绝标记，`recover()` 本身不直接打印“人工恢复”字面文本，调用方凭拒绝标记转人工恢复（短写路径的拒绝消息字面含“人工恢复”，T154 已断言）。是否须在动作清单里另加字面标记，由 GT 第十二轮裁定（见调查报告第七节）。

## 第四节 T153 断言修订（GT 明令）

旧断言、新断言、改动理由单列于调查报告第一节（三），此处只列改后断言要点：

- (a) 直接清理：未变——返回值恰为 `{"acquired": True, "mutex_release_failed": True}`，`last_intent_cleanup_release_failed` 为真，互斥锁文件仍在，台账 `== ["intent-cleanup"]`。
- (b) `recover()` 释放失败路径：动作清单须同时含 `"intent-cleanup-mutex-release-failed"` 与 `"recover-refused-mutex-release-failed"`，不得含 `"broke-expired-lock"`；`claim.lock` 前后逐字节相同、文件仍在。
- (c) `recover()` 获取失败路径（新增子情形）：动作清单含 `"recover-refused-mutex-not-acquired"`，不得含 `"broke-expired-lock"`；`claim.lock` 与互斥锁文件前后逐字节相同、均仍在。

## 第五节 新增测试 T154–T155

| 测试 | 手法 | 关键断言 |
|---|---|---|
| T154 | (a) `"write-short"` 注入；(b) 无注入正常写全对照 | (a) 拒绝消息含“短写”与“人工恢复”，互斥锁文件仍在，残留恰 10 字节且无法解析，无 token 返回；(b) 返回 token，锁文件内容可解析且 `owner_pid`/`nonce` 与 token 一致，释放后无残留 |
| T155 | 真实子进程（fork，`_a9_mutex_holder_worker`）持互斥锁，父进程对 expired-dead 锁调 `recover()` | 动作清单含 `"recover-refused-mutex-not-acquired"`、不含 `"broke-expired-lock"`；原始 `claim.lock` 与互斥锁文件前后逐字节相同，互斥锁内容 `owner_pid`/`nonce` 为持有者身份；持有者放行后释放消息为 `("released", pid, True)` |

## 第六节 保留项

- T01–T152 全部保留（333 处 `check()` 调用行逐行未变、顺序未变）；T102/T113 断言未变（本体逐行一致，仅行号后移 58 行）；T137 三重回滚边界继续如实披露；Windows 五项待定事项全部保留；Linux flock 不得冒充 Windows 命名互斥锁验收；首次 S23 FAIL 永久保留；A9/A10/A11/A12 原始证据未动。
- 未修项：认领锁写入（A12 L2589）与接管意向写入（A12 L2814）的短写检查（见调查报告第一节（一）附带发现）；真实脚本落地、Windows 命名互斥锁验收、现场 ACL 核对均不在本轮范围内（B/C/D/E 冻结）。

## 第七节 证据边界

- 模拟证明的是模拟逻辑，不能升级为真实脚本安全验收；模拟密钥均由固定测试种子派生，不是真实批准密钥；PROTECTED_DIR 与 EXPECTED_DIGEST 仍是待部署确认的参数；`/api/overview` 真实响应字段仍待确认；Windows 五项待定事项仍待实施验收；flock 只在 Linux 模拟环境可用；身份核验删除只约束协作进程；替换前复核与 `os.replace` 之间仍只隔一个系统调用，写后复核能检出但只能报人工恢复。
- 短写检查只约束 `_mutex_acquire()` 这一处写点；安全门只约束 `DiskClaimStore.recover()` 这一入口；真实脚本落地时须以静态检查强制执行这两项约定，模拟本身不能保证真实代码不绕开它们。
- 新增注入档 `"write-short"` 与拒绝标记 `"recover-refused-mutex-not-acquired"` / `"recover-refused-mutex-release-failed"` 仅模拟/方案用，真实脚本里不存在同名注入；真实脚本的拒绝报告形式须另行定。
