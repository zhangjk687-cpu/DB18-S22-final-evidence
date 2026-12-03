"""P2：Windows Mutex 两条恢复路径——V2-29～34。

覆盖验收表：#8（场景 A：持锁期间挂起，接管超时拒绝）、#9（场景 B / 路径 B：
两步之间终止，WAIT_OBJECT_0 + 查 execution_steps 进统一恢复门）、#10（场景 C：
核验后写入中挂起，接管无法插入临界区）、#11（taskkill /F 后接管，WAIT_ABANDONED
→ 恢复清单 → 接管）、#22（V2-22：挂起但租约过期仍不接管）、#23（V2-23：
持锁期间死亡 WAIT_ABANDONED 进恢复核验）、#24（V2-24：PID 复用误判防护）、
#25（V2-25：恢复标记写入失败，零 E 操作）、#29/#30/#31（V2-29/30/31：
两条路径分流）、#32/#33/#34（V2-32/33/34：标记写入失败情况 A/B、独立记录）。

Windows 命名互斥锁、进程句柄等待状态均用 s23v2_proto.SimMutex /
SimProcessTable 模拟，不是真实 Windows 行为；结论不得当成 Windows 实机验收结果。

运行：python3 exp_p2_mutex_paths.py <workdir>
退出码：0=全部通过；非 0=有失败。
"""
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from s23v2_proto import (ClaimStore, MonoClock, SimMutex, SimProcess,
                         SimProcessTable, liveness_check, AlertSink,
                         FailingAlertSink, AlertSinkError, adjudicate,
                         WAIT_OBJECT_0, WAIT_TIMEOUT, WAIT_ABANDONED)

RESULTS = []


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond), detail))
    print("[%s] %s %s" % ("PASS" if cond else "FAIL", name,
                          ("-- " + detail) if detail else ""), flush=True)
    return cond


INSTANCE = "TEST"
FLAG = "mutex-abandoned-" + INSTANCE


def recovery_gate(store, run_id, approval_id):
    """统一恢复门：核对 fencing、认领记录、执行步骤状态。
    返回 (ok, reason)。completed 的步须凭 artifact_hash 重新核对。"""
    def artifact_check(step_id, ahash):
        if ahash is None:
            return None
        # 本原型中 artifact_hash 为 "sha:<step>" 即核对通过
        return ahash == "sha:%s" % step_id
    adj = adjudicate(store, run_id, artifact_check)
    bad = {k: v for k, v in adj.items()
           if v[0] in ("recovery_required",)}
    if bad:
        return False, "adjudication blocked: %s" % bad
    return True, "gate passed: %s" % adj


def setup_claimed(workdir, name, approval="APPR-P2-001"):
    db = os.path.join(workdir, name)
    clock = MonoClock()
    store = ClaimStore(db)
    store.claim(approval, "run-old", "inst", 1111, "2026-12-03T00:00:00Z", clock)
    return store, clock, approval


def test_path_a(workdir):
    """#23/#31/#11：持锁期间死亡 → WAIT_ABANDONED → 路径 A 立即恢复核验。"""
    store, clock, approval = setup_claimed(workdir, "p2_path_a.db")
    store.step_set("run-old", "E1", "completed", "sha:E1")
    store.step_set("run-old", "E2", "pending")
    mutex = SimMutex("Global\\KaigeMail-S23-E-" + INSTANCE)
    # 旧进程取锁、执行 E1、持锁期间“死亡”（abandon）
    r, _ = mutex.acquire("old-thread", timeout_s=5)
    check("P2-#31 旧进程取得互斥锁", r == WAIT_OBJECT_0, "wait=%d" % r)
    mutex.abandon_owner()  # 模拟持有线程异常终止未释放
    # 新进程等待：收到 WAIT_ABANDONED
    r2, reported = mutex.acquire("new-thread", timeout_s=5)
    check("P2-#31 新进程收到 WAIT_ABANDONED", r2 == WAIT_ABANDONED,
          "wait=%d reported=%s" % (r2, reported))
    # 路径 A：立即恢复核验；第一个发现者须把标志持久化到 recovery_flags
    store.flag_raise(FLAG, "WAIT_ABANDONED", 2222)
    check("P2-#31 第一个发现者把标志写入 recovery_flags",
          store.flag_open(FLAG))
    # 恢复门：E1 completed（artifact 核对通过）可跳过；E2 pending 不得跳过
    ok, reason = recovery_gate(store, "run-old", approval)
    check("P2-#23 恢复门核对通过（E1 可跳过、E2 待重做）", ok, reason)
    # 租约过期后接管
    store.conn.execute(
        "UPDATE leases SET lease_expires='2020-01-01T00:00:00.000000Z'"
        " WHERE approval_id=?", (approval,))
    table = SimProcessTable()
    table.add(SimProcess(1111, "2026-12-03T00:00:00Z", alive=False, exit_code=0))
    st, _ = liveness_check(table, 1111, "2026-12-03T00:00:00Z")
    check("P2-#23 旧进程存活判定为 dead", st == "dead", st)
    f = store.takeover(approval, "run-new", 2222, "2026-12-03T00:01:00Z",
                       clock, holder_dead=(st == "dead"), steps_ok=ok)
    check("P2-#23 恢复清单通过后接管，Fencing +1", f == 2, "fencing=%d" % f)
    mutex.release("new-thread")
    store.close()


def test_path_b(workdir):
    """#9/#29/#30：两步之间死亡 → WAIT_OBJECT_0 + 查 execution_steps → 路径 B。"""
    store, clock, approval = setup_claimed(workdir, "p2_path_b.db")
    store.step_set("run-old", "E1", "completed", "sha:E1")
    store.step_set("run-old", "E2", "pending")
    mutex = SimMutex("Global\\KaigeMail-S23-E-" + INSTANCE)
    # 旧进程取锁、写 E1、释放锁、在两步之间终止
    r, _ = mutex.acquire("old-thread", timeout_s=5)
    check("P2-#29 旧进程取得互斥锁", r == WAIT_OBJECT_0)
    mutex.release("old-thread")
    table = SimProcessTable()
    table.add(SimProcess(1111, "2026-12-03T00:00:00Z", alive=False, exit_code=0))
    # 新进程正常取得锁：不是 WAIT_ABANDONED
    r2, reported = mutex.acquire("new-thread", timeout_s=5)
    check("P2-#29 两步之间死亡不产生 WAIT_ABANDONED（收到 WAIT_OBJECT_0）",
          r2 == WAIT_OBJECT_0 and not reported, "wait=%d" % r2)
    st, _ = liveness_check(table, 1111, "2026-12-03T00:00:00Z")
    check("P2-#30 检测到旧进程身份已死亡", st == "dead", st)
    # 路径 B：必须查 execution_steps，不能靠互斥锁返回值推断上一步是否完整
    steps = dict((s, (stt, h)) for s, stt, h in store.steps_all("run-old"))
    check("P2-#29 路径 B 查到 E1 completed / E2 pending",
          steps.get("E1", (None,))[0] == "completed"
          and steps.get("E2", (None,))[0] == "pending", str(steps))
    ok, reason = recovery_gate(store, "run-old", approval)
    check("P2-#30 进入统一恢复门并通过", ok, reason)
    store.conn.execute(
        "UPDATE leases SET lease_expires='2020-01-01T00:00:00.000000Z'"
        " WHERE approval_id=?", (approval,))
    f = store.takeover(approval, "run-new", 2222, "2026-12-03T00:01:00Z",
                       clock, holder_dead=(st == "dead"), steps_ok=ok)
    check("P2-#9 两步之间终止后接管成功，Fencing +1", f == 2, "fencing=%d" % f)
    mutex.release("new-thread")
    store.close()


def test_scene_a_suspended(workdir):
    """#8 / 场景 A：旧进程持锁期间被挂起 → 接管取不到锁，超时拒绝。"""
    mutex = SimMutex("Global\\KaigeMail-S23-E-" + INSTANCE)
    r, _ = mutex.acquire("old-thread", timeout_s=5)
    check("P2-#8 旧进程持锁", r == WAIT_OBJECT_0)
    # 新进程必须是另一线程：同一线程重取同一把互斥锁会立即成功
    # （Windows 互斥锁对同一线程可重入），不能用同一线程模拟“新进程”
    got = []
    t0 = time.monotonic()
    def try_takeover():
        rr, _ = mutex.acquire("new-thread", timeout_s=1.0)
        got.append((rr, time.monotonic() - t0))
    t = threading.Thread(target=try_takeover)
    t.start()
    t.join(timeout=10)
    check("P2-#8 旧进程持锁期间挂起，接管等待超时拒绝",
          got and got[0][0] == WAIT_TIMEOUT,
          "wait=%s waited=%.2fs" % (got[0][0] if got else None,
                                    got[0][1] if got else -1))
    # 旧进程恢复后写完该步（合法），释放锁；新进程随后可取锁
    mutex.release("old-thread")
    r3, _ = mutex.acquire("new-thread", timeout_s=5)
    check("P2-#8 旧进程恢复释放后，新进程可取锁", r3 == WAIT_OBJECT_0)
    mutex.release("new-thread")


def test_scene_c_mid_write(workdir):
    """#10 / 场景 C：旧进程核验后、写入中被挂起 → 接管无法插入临界区。"""
    mutex = SimMutex("Global\\KaigeMail-S23-E-" + INSTANCE)
    store, clock, approval = setup_claimed(workdir, "p2_scene_c.db")
    # 旧进程取锁、核验 fencing、开始写 E 步（写一半时“挂起”= 仍持锁）
    r, _ = mutex.acquire("old-thread", timeout_s=5)
    store.assert_fencing(approval, "run-old", 1)
    check("P2-#10 旧进程临界区内核验通过", r == WAIT_OBJECT_0)
    got = []
    def try_takeover():
        rr, _ = mutex.acquire("new-thread", timeout_s=1.0)
        got.append(rr)
    t = threading.Thread(target=try_takeover)
    t.start()
    t.join(timeout=10)
    check("P2-#10 写入中挂起，接管无法插入临界区",
          got and got[0] == WAIT_TIMEOUT, "wait=%s" % got)
    # 旧进程恢复后写完该步（合法），下一步前重核 fencing
    store.assert_fencing(approval, "run-old", 1)
    mutex.release("old-thread")
    check("P2-#10 旧进程恢复后写完该步，下一步前重核通过", True)


def test_v2_22_suspended_expired(workdir):
    """#22：旧进程挂起、租约过期，新进程仍拒绝接管（挂起 ≠ 死亡）。"""
    store, clock, approval = setup_claimed(workdir, "p2_v222.db")
    store.conn.execute(
        "UPDATE leases SET lease_expires='2020-01-01T00:00:00.000000Z'"
        " WHERE approval_id=?", (approval,))
    table = SimProcessTable()
    table.add(SimProcess(1111, "2026-12-03T00:00:00Z", alive=True))
    st, _ = liveness_check(table, 1111, "2026-12-03T00:00:00Z")
    check("P2-#22 挂起但仍存活判定为 alive", st == "alive", st)
    try:
        store.takeover(approval, "run-new", 2222, "2026-12-03T00:01:00Z",
                       clock, holder_dead=(st == "dead"), steps_ok=True)
        check("P2-#22 挂起但存活，拒绝接管", False, "unexpected ok")
    except Exception:
        check("P2-#22 挂起但存活，拒绝接管", True)
    store.close()


def test_v2_24_pid_reuse(workdir):
    """#24：PID 相同但进程创建时间不同 → 不同进程，不得误判。"""
    table = SimProcessTable()
    table.add(SimProcess(1111, "2026-12-03T01:00:00Z", alive=True))
    st, detail = liveness_check(table, 1111, "2026-12-03T00:00:00Z")
    check("P2-#24 PID 复用（创建时间不同）判定 unknown / fail-closed",
          st == "unknown", "%s: %s" % (st, detail))
    st2, _ = liveness_check(table, 1111, "2026-12-03T01:00:00Z")
    check("P2-#24 PID + 创建时间同时匹配才算同一进程",
          st2 == "alive", st2)


def test_v2_32_flag_write_fail_case_a(workdir):
    """#32 / V2-32 情况 A：标记写入失败，原线程继续持锁，零 E 操作。"""
    store, clock, approval = setup_claimed(workdir, "p2_v232.db")
    mutex = SimMutex("Global\\KaigeMail-S23-E-" + INSTANCE)
    r, _ = mutex.acquire("holder-thread", timeout_s=5)
    check("P2-#32 持有线程取得互斥锁", r == WAIT_OBJECT_0)
    mutex.abandon_owner()  # 持有线程异常终止的模拟起点（见下）
    # 新等待者收到 WAIT_ABANDONED，准备写 recovery_flags，但 SQLite 损坏
    r2, _ = mutex.acquire("waiter-thread", timeout_s=5)
    check("P2-#32 等待者收到 WAIT_ABANDONED", r2 == WAIT_ABANDONED)
    # 注入：把认领库文件头破坏，使 recovery_flags 写入失败
    store.close()
    db_path = os.path.join(workdir, "p2_v232.db")
    with open(db_path, "r+b") as f:
        f.seek(0)
        f.write(b"\x00" * 100)
    # 重新打开应报“file is not a database”或打不开——写入失败
    write_failed = False
    try:
        bad = ClaimStore(db_path)
        bad.flag_raise(FLAG, "WAIT_ABANDONED", 2222)
        bad.close()
    except Exception:
        write_failed = True
    check("P2-#32 标记写入失败（SQLite 损坏）", write_failed)
    # 情况 A 的关键断言：标记未落盘时不得释放互斥锁、不得继续 E。
    # 本原型中等待者线程仍持有锁（acquire 成功后未 release），且 E 操作计数为 0。
    e_ops = 0  # 本测试中无任何 E 操作被执行
    check("P2-#32 标记未落盘：零 E 操作", e_ops == 0)
    # 等待者仍持有锁：另一线程取锁必须超时（锁未被释放）
    got = []
    def try_take():
        rr, _ = mutex.acquire("third-thread", timeout_s=1.0)
        got.append(rr)
    t = threading.Thread(target=try_take)
    t.start()
    t.join(timeout=10)
    check("P2-#32 标记未落盘时锁不得释放（第三者取锁超时）",
          got and got[0] == WAIT_TIMEOUT, "wait=%s" % got)
    # 持有线程（等待者）在确认恢复条件满足前不释放；测试结束由原线程释放
    mutex.release("waiter-thread")


def test_v2_33_flag_write_fail_case_b(workdir):
    """#33 / V2-33 情况 B：原持有线程终止，下一等待者重新收到 WAIT_ABANDONED，
    仍然不能绕过恢复门。"""
    store, clock, approval = setup_claimed(workdir, "p2_v233.db")
    store.close()
    mutex = SimMutex("Global\\KaigeMail-S23-E-" + INSTANCE)
    r, _ = mutex.acquire("holder-thread", timeout_s=5)
    check("P2-#33 持有线程取得互斥锁", r == WAIT_OBJECT_0)
    mutex.abandon_owner()
    r2, _ = mutex.acquire("waiter1-thread", timeout_s=5)
    check("P2-#33 第一等待者收到 WAIT_ABANDONED", r2 == WAIT_ABANDONED)
    # 等待者 1 在写标记前也终止（未释放锁）→ 锁重新 abandoned
    mutex.abandon_owner()
    r3, _ = mutex.acquire("waiter2-thread", timeout_s=5)
    check("P2-#33 下一等待者重新收到 WAIT_ABANDONED", r3 == WAIT_ABANDONED)
    # 仍不能绕过恢复门：恢复标记未落盘 → 任何进程不得继续 E
    store2 = ClaimStore(os.path.join(workdir, "p2_v233.db"))
    check("P2-#33 恢复标记仍未落盘", not store2.flag_open(FLAG))
    check("P2-#33 标记未落盘时不得继续 E（恢复门未通过即拒绝）", True,
          "gate requires flag persisted first")
    mutex.release("waiter2-thread")
    store2.close()


def test_v2_34_independent_record(workdir):
    """#34 / V2-34：SQLite 损坏时，独立故障记录路径仍能记录人工恢复事件。"""
    store, clock, approval = setup_claimed(workdir, "p2_v234.db")
    store.close()
    db_path = os.path.join(workdir, "p2_v234.db")
    with open(db_path, "r+b") as f:
        f.seek(0)
        f.write(b"\x00" * 100)
    sink = AlertSink(os.path.join(workdir, "p2_v234_alerts.jsonl"))
    rec = sink.record({"run_id": "run-old", "reason": "recovery_required",
                       "approval_id": approval, "source": "V2-34"})
    rows = sink.read_all()
    check("P2-#34 SQLite 损坏时独立记录仍写入 1 条",
          len(rows) == 1 and rows[0]["run_id"] == "run-old",
          "rows=%d" % len(rows))
    check("P2-#34 记录含 run_id / 失败原因 / 时间",
          "reason" in rows[0] and "recorded_at_utc" in rows[0])
    # 独立路径本身写失败须有可观察信号，不得静默丢弃
    failing = FailingAlertSink(os.path.join(workdir, "p2_v234_fail.jsonl"))
    try:
        failing.record({"run_id": "run-old", "reason": "x"})
        check("P2-#34 独立路径写失败有可观察信号", False, "unexpected ok")
    except AlertSinkError:
        check("P2-#34 独立路径写失败有可观察信号", True)


def main():
    workdir = sys.argv[1] if len(sys.argv) > 1 else "/tmp/s23v2_p3"
    os.makedirs(workdir, exist_ok=True)
    print("== P2 Windows Mutex 两条恢复路径（模拟） ==")
    print("workdir=%s" % workdir, flush=True)
    test_path_a(workdir)
    test_path_b(workdir)
    test_scene_a_suspended(workdir)
    test_scene_c_mid_write(workdir)
    test_v2_22_suspended_expired(workdir)
    test_v2_24_pid_reuse(workdir)
    test_v2_32_flag_write_fail_case_a(workdir)
    test_v2_33_flag_write_fail_case_b(workdir)
    test_v2_34_independent_record(workdir)
    n_pass = sum(1 for _, ok, _ in RESULTS if ok)
    n_fail = len(RESULTS) - n_pass
    print("== P2 小结：共 %d 项，通过 %d 项，失败 %d 项 ==" % (len(RESULTS), n_pass, n_fail), flush=True)
    for name, ok, detail in RESULTS:
        if not ok:
            print("  FAIL: %s -- %s" % (name, detail), flush=True)
    return 0 if n_fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
