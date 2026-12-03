"""P1：SQLite 认领、租约、Fencing 原型——并发与事务测试。

覆盖验收表：#1（两进程同时认领同一审批恰 1 成功）、#2（认领中途杀进程回滚）、
#4（旧进程恢复后继续写入 fencing 复核失败即停）、#5（接管后旧进程仍运行）、
#7（多进程争抢资源，恰 1 执行）、#12（T112 回归：认领不被续租阻塞）、
#13（等待期间所有权变化，旧进程不能完成认领）、#16（续租最坏等待实测）、
#19/#20/#21（V2-19/20/21 原子提交三态）。

运行：python3 exp_p1_claim_lease_fencing.py <workdir>
退出码：0=全部通过；非 0=有失败（失败证据保留，不覆盖）。
"""
import multiprocessing as mp
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from s23v2_proto import (ClaimStore, MonoClock, ClaimError, FencingError,
                         LEASE_SECONDS, utc_now)

RESULTS = []


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond), detail))
    print("[%s] %s %s" % ("PASS" if cond else "FAIL", name,
                          ("-- " + detail) if detail else ""), flush=True)
    return cond


# ---------------------------------------------------------------------------
# 并发认领 worker（#1）：8 进程同时认领同一审批
# ---------------------------------------------------------------------------
def _claim_worker(db_path, approval_id, run_id, barrier, q):
    try:
        clock = MonoClock()
        store = ClaimStore(db_path)
        barrier.wait(timeout=30)
        try:
            store.claim(approval_id, run_id, "inst", os.getpid(),
                        "2026-12-03T00:00:00Z", clock)
            q.put(("ok", os.getpid()))
        except ClaimError as e:
            q.put(("refused", os.getpid(), str(e)))
        finally:
            store.close()
    except Exception as e:
        q.put(("error", os.getpid(), repr(e)))


def test_concurrent_claim(workdir):
    db = os.path.join(workdir, "p1_claim.db")
    approval = "APPR-P1-001"
    barrier = mp.Barrier(8)
    q = mp.Queue()
    procs = [mp.Process(target=_claim_worker,
                        args=(db, approval, "run-%d" % i, barrier, q))
             for i in range(8)]
    for p in procs:
        p.start()
    for p in procs:
        p.join(timeout=60)
    outs = []
    while not q.empty():
        outs.append(q.get())
    oks = [o for o in outs if o[0] == "ok"]
    refused = [o for o in outs if o[0] == "refused"]
    errs = [o for o in outs if o[0] == "error"]
    for p in procs:
        check("P1-#1 worker exit code 0 (pid %d)" % p.pid, p.exitcode == 0,
              "exitcode=%s" % p.exitcode)
    check("P1-#1 8 进程同时认领恰 1 成功", len(oks) == 1,
          "ok=%d refused=%d error=%d" % (len(oks), len(refused), len(errs)))
    check("P1-#1 其余 7 进程均被拒绝", len(refused) == 7 and not errs,
          "refused=%d" % len(refused))
    store = ClaimStore(db)
    n = store.conn.execute("SELECT COUNT(*) FROM claims").fetchone()[0]
    n2 = store.conn.execute("SELECT COUNT(*) FROM leases").fetchone()[0]
    check("P1-#1 库内只有 1 行认领记录 + 1 行租约", n == 1 and n2 == 1,
          "claims=%d leases=%d" % (n, n2))
    check("P1-#1 consumed 派生视图可见该审批",
          store.conn.execute(
              "SELECT COUNT(*) FROM consumed WHERE approval_id=?",
              (approval,)).fetchone()[0] == 1)
    store.close()
    return db, approval


# ---------------------------------------------------------------------------
# 杀进程注入 worker（#2 / #19 / #20 / #21）
# ---------------------------------------------------------------------------
def _kill_worker(db_path, approval_id, mode, ready, q):
    """mode: crash_after_claims（claims 已插、leases 未插时回滚）/
    crash_before_commit（两条 INSERT 完成、COMMIT 前回滚）/
    commit_then_die（COMMIT 后立即退出）。"""
    try:
        clock = MonoClock()
        store = ClaimStore(db_path)
        if mode == "commit_then_die":
            store.claim(approval_id, "run-kill", "inst", os.getpid(),
                        "2026-12-03T00:00:00Z", clock)
            q.put(("committed", os.getpid()))
            os._exit(0)
        # 前两种：用 claim() 的注入开关模拟“被杀在事务中途”
        try:
            if mode == "crash_after_claims":
                store.claim(approval_id, "run-kill", "inst", os.getpid(),
                            "2026-12-03T00:00:00Z", clock,
                            crash_after_claims=True)
            elif mode == "crash_before_commit":
                # 两条 INSERT 完成、COMMIT 前回滚：直接走事务手动模拟
                cur = store.conn.cursor()
                cur.execute("BEGIN IMMEDIATE")
                cur.execute(
                    "INSERT INTO claims (approval_id, run_id, instance,"
                    " claimant_pid, claimant_created, claimed_at, fencing, status)"
                    " VALUES (?,?,?,?,?,?,1,'claimed')",
                    (approval_id, "run-kill", "inst", os.getpid(),
                     "2026-12-03T00:00:00Z", utc_now()))
                mono = clock.now_ms()
                cur.execute(
                    "INSERT INTO leases (approval_id, owner_pid, owner_created,"
                    " run_id, fencing, lease_expires, renew_nonce, boot_id,"
                    " lease_mono_start, lease_mono_expires)"
                    " VALUES (?,?,?,?,1,?,?,?,?,?)",
                    (approval_id, os.getpid(), "2026-12-03T00:00:00Z",
                     "run-kill", "2036-01-01T00:00:00.000000Z",
                     "nonce", clock.boot_id, mono, mono + 120000))
                cur.execute("ROLLBACK")  # 模拟 COMMIT 前被杀
                raise ClaimError("injected crash before COMMIT (rolled back)")
            q.put(("unexpected-ok", os.getpid()))
        except ClaimError as e:
            q.put(("rolled-back", os.getpid(), str(e)))
        finally:
            store.close()
    except Exception as e:
        q.put(("error", os.getpid(), repr(e)))


def test_kill_mid_claim(workdir):
    for mode, label in [("crash_after_claims", "#19 V2-19"),
                        ("crash_before_commit", "#20 V2-20"),
                        ("commit_then_die", "#21 V2-21")]:
        db = os.path.join(workdir, "p1_kill_%s.db" % mode)
        approval = "APPR-P1-%s" % mode
        ready = mp.Event()
        q = mp.Queue()
        p = mp.Process(target=_kill_worker, args=(db, approval, mode, ready, q))
        p.start()
        p.join(timeout=60)
        outs = []
        while not q.empty():
            outs.append(q.get())
        check("P1-%s worker 退出码 0" % label, p.exitcode == 0,
              "exitcode=%s outs=%s" % (p.exitcode, outs))
        store = ClaimStore(db)
        n = store.conn.execute("SELECT COUNT(*) FROM claims").fetchone()[0]
        n2 = store.conn.execute("SELECT COUNT(*) FROM leases").fetchone()[0]
        if mode == "commit_then_die":
            check("P1-#21 COMMIT 后立即杀进程：两条记录同时存在",
                  n == 1 and n2 == 1, "claims=%d leases=%d" % (n, n2))
            # 恢复后可以继续处理：租约行可续租
            clock = MonoClock()
            try:
                f = store.renew(approval, "run-kill", p.pid,
                                "2026-12-03T00:00:00Z", clock)
                check("P1-#21 COMMIT 后租约行可续租", True, "fencing=%d" % f)
            except Exception as e:
                check("P1-#21 COMMIT 后租约行可续租", False, repr(e))
        else:
            check("P1-%s 两条记录都回滚，库内无半写认领行" % label,
                  n == 0 and n2 == 0, "claims=%d leases=%d" % (n, n2))
            clock = MonoClock()
            try:
                store.claim(approval, "run-retry", "inst", os.getpid(),
                            "2026-12-03T00:00:00Z", clock)
                check("P1-%s 审批可重新认领" % label, True)
            except Exception as e:
                check("P1-%s 审批可重新认领" % label, False, repr(e))
        store.close()


# ---------------------------------------------------------------------------
# 真实 SIGKILL 回滚（#2）：子进程在事务内被 SIGKILL，父进程核对回滚
# ---------------------------------------------------------------------------
def _sigkill_worker(db_path, approval_id, ready):
    clock = MonoClock()
    store = ClaimStore(db_path)
    cur = store.conn.cursor()
    cur.execute("BEGIN IMMEDIATE")
    cur.execute(
        "INSERT INTO claims (approval_id, run_id, instance, claimant_pid,"
        " claimant_created, claimed_at, fencing, status)"
        " VALUES (?,?,?,?,?,?,1,'claimed')",
        (approval_id, "run-sigkill", "inst", os.getpid(),
         "2026-12-03T00:00:00Z", utc_now()))
    ready.set()
    time.sleep(30)  # 等父进程 SIGKILL；事务永不提交
    cur.execute("COMMIT")


def test_sigkill_rollback(workdir):
    db = os.path.join(workdir, "p1_sigkill.db")
    approval = "APPR-P1-SIGKILL"
    ready = mp.Event()
    p = mp.Process(target=_sigkill_worker, args=(db, approval, ready))
    p.start()
    ok = ready.wait(timeout=30)
    check("P1-#2 子进程已进入认领事务", ok)
    if ok:
        p.kill()  # SIGKILL
        p.join(timeout=30)
        check("P1-#2 子进程被 SIGKILL（signal 9）", p.exitcode == -9,
              "exitcode=%s" % p.exitcode)
        store = ClaimStore(db)
        n = store.conn.execute("SELECT COUNT(*) FROM claims").fetchone()[0]
        check("P1-#2 未提交事务回滚，库内无半写认领行", n == 0, "claims=%d" % n)
        clock = MonoClock()
        try:
            store.claim(approval, "run-retry", "inst", os.getpid(),
                        "2026-12-03T00:00:00Z", clock)
            check("P1-#2 审批可重新认领", True)
        except Exception as e:
            check("P1-#2 审批可重新认领", False, repr(e))
        store.close()


# ---------------------------------------------------------------------------
# 续租 / 接管 / Fencing（#4 / #5 / #13 / #16）
# ---------------------------------------------------------------------------
def test_renew_takeover_fencing(workdir):
    db = os.path.join(workdir, "p1_lease.db")
    approval = "APPR-P1-LEASE"
    clock = MonoClock()
    store = ClaimStore(db)
    store.claim(approval, "run-old", "inst", 1111, "2026-12-03T00:00:00Z", clock)
    # 续租：三个租约字段真正读写
    row_before = store.conn.execute(
        "SELECT lease_mono_start, lease_mono_expires, boot_id FROM leases"
        " WHERE approval_id=?", (approval,)).fetchone()
    time.sleep(0.05)
    f = store.renew(approval, "run-old", 1111, "2026-12-03T00:00:00Z", clock)
    row_after = store.conn.execute(
        "SELECT lease_mono_start, lease_mono_expires, boot_id, renew_nonce"
        " FROM leases WHERE approval_id=?", (approval,)).fetchone()
    check("P1 续租成功，fencing 不变", f == 1, "fencing=%d" % f)
    check("P1 续租更新 lease_mono_expires（三个字段真正读写）",
          row_after[1] > row_before[1] and row_after[2] == clock.boot_id,
          "mono_exp %d -> %d" % (row_before[1], row_after[1]))
    # 错误身份续租 → 拒绝
    try:
        store.renew(approval, "run-old", 9999, "2026-12-03T00:00:00Z", clock)
        check("P1 非持有者续租被拒绝", False, "unexpected ok")
    except FencingError:
        check("P1 非持有者续租被拒绝", True)
    # 租约未过期时接管 → 拒绝（#13 / 场景 D）
    try:
        store.takeover(approval, "run-new", 2222, "2026-12-03T00:01:00Z",
                       clock, holder_dead=True, steps_ok=True)
        check("P1 租约未过期接管被拒绝", False, "unexpected ok")
    except FencingError:
        check("P1 租约未过期接管被拒绝", True)
    # 持有者仍存活时接管 → 拒绝
    store.conn.execute(
        "UPDATE leases SET lease_expires='2020-01-01T00:00:00.000000Z'"
        " WHERE approval_id=?", (approval,))
    try:
        store.takeover(approval, "run-new", 2222, "2026-12-03T00:01:00Z",
                       clock, holder_dead=False, steps_ok=True)
        check("P1 持有者存活时接管被拒绝", False, "unexpected ok")
    except FencingError:
        check("P1 持有者存活时接管被拒绝", True)
    # 恢复核验未通过时接管 → 拒绝
    try:
        store.takeover(approval, "run-new", 2222, "2026-12-03T00:01:00Z",
                       clock, holder_dead=True, steps_ok=False)
        check("P1 恢复核验未通过接管被拒绝", False, "unexpected ok")
    except FencingError:
        check("P1 恢复核验未通过接管被拒绝", True)
    # 正常接管：fencing 1 -> 2，三个字段写入新持有者
    f2 = store.takeover(approval, "run-new", 2222, "2026-12-03T00:01:00Z",
                        clock, holder_dead=True, steps_ok=True)
    row = store.conn.execute(
        "SELECT fencing, owner_pid, boot_id, lease_mono_start FROM leases"
        " WHERE approval_id=?", (approval,)).fetchone()
    check("P1 接管成功 fencing 1->2", f2 == 2 and row[0] == 2,
          "fencing=%d" % row[0])
    check("P1 接管写入新持有者 boot_id / lease_mono_start",
          row[1] == 2222 and row[2] == clock.boot_id and 0 <= row[3] <= clock.now_ms(),
          "owner=%d boot=%s mono_start=%d now=%d" % (row[1], row[2], row[3], clock.now_ms()))
    # #4/#5：旧进程恢复后试图继续写入 → fencing 复核失败，零写操作
    try:
        store.assert_fencing(approval, "run-old", 1)
        check("P1-#4 旧进程 fencing 复核失败即停", False, "unexpected ok")
    except FencingError:
        check("P1-#4 旧进程 fencing 复核失败即停", True)
    # 旧持有者续租到达 → WHERE fencing 不符，失败
    try:
        store.renew(approval, "run-old", 1111, "2026-12-03T00:00:00Z", clock)
        check("P1-#5 旧进程续租因 fencing 不符失败", False, "unexpected ok")
    except FencingError:
        check("P1-#5 旧进程续租因 fencing 不符失败", True)
    # 新持有者写操作前复核通过
    try:
        store.assert_fencing(approval, "run-new", 2)
        check("P1 新持有者 fencing 复核通过", True)
    except FencingError as e:
        check("P1 新持有者 fencing 复核通过", False, str(e))
    store.close()


def _takeover_worker(db_path, approval_id, run_id, barrier, q):
    try:
        clock = MonoClock()
        store = ClaimStore(db_path)
        barrier.wait(timeout=30)
        try:
            f = store.takeover(approval_id, run_id, os.getpid(),
                               "2026-12-03T00:02:00Z", clock,
                               holder_dead=True, steps_ok=True)
            q.put(("ok", os.getpid(), f))
        except (ClaimError, FencingError) as e:
            q.put(("refused", os.getpid(), str(e)))
        finally:
            store.close()
    except Exception as e:
        q.put(("error", os.getpid(), repr(e)))


def test_concurrent_takeover(workdir):
    db = os.path.join(workdir, "p1_takeover.db")
    approval = "APPR-P1-TAKEOVER"
    clock = MonoClock()
    store = ClaimStore(db)
    store.claim(approval, "run-old", "inst", 1111, "2026-12-03T00:00:00Z", clock)
    store.conn.execute(
        "UPDATE leases SET lease_expires='2020-01-01T00:00:00.000000Z'"
        " WHERE approval_id=?", (approval,))
    store.close()
    barrier = mp.Barrier(4)
    q = mp.Queue()
    procs = [mp.Process(target=_takeover_worker,
                        args=(db, approval, "run-new-%d" % i, barrier, q))
             for i in range(4)]
    for p in procs:
        p.start()
    for p in procs:
        p.join(timeout=60)
    outs = []
    while not q.empty():
        outs.append(q.get())
    oks = [o for o in outs if o[0] == "ok"]
    refused = [o for o in outs if o[0] == "refused"]
    check("P1 两进程并发接管恰 1 成功（4 进程）", len(oks) == 1,
          "ok=%d refused=%d outs=%s" % (len(oks), len(refused), outs))
    check("P1 接管后 fencing 恰为 2", len(oks) == 1 and oks[0][2] == 2,
          "fencing=%s" % ([o[2] for o in oks],))


# ---------------------------------------------------------------------------
# #12 T112 回归 + #16 续租最坏等待实测
# ---------------------------------------------------------------------------
def _renew_blocker(db_path, approval_id, hold_s, ready, done):
    clock = MonoClock()
    store = ClaimStore(db_path)
    cur = store.conn.cursor()
    cur.execute("BEGIN IMMEDIATE")
    cur.execute("UPDATE leases SET renew_nonce=? WHERE approval_id=?",
                ("blocker", approval_id))
    ready.set()
    time.sleep(hold_s)
    cur.execute("COMMIT")
    store.close()
    done.set()


def test_renew_worst_wait(workdir):
    db = os.path.join(workdir, "p1_block.db")
    approval = "APPR-P1-BLOCK"
    clock = MonoClock()
    store = ClaimStore(db)
    store.claim(approval, "run-old", "inst", 1111, "2026-12-03T00:00:00Z", clock)
    # 写事务持有 3 秒，续租到达：实测最坏等待
    ready = mp.Event()
    done = mp.Event()
    p = mp.Process(target=_renew_blocker, args=(db, approval, 3.0, ready, done))
    p.start()
    ready.wait(timeout=30)
    t0 = time.monotonic()
    try:
        store.renew(approval, "run-old", 1111, "2026-12-03T00:00:00Z", clock)
        waited = time.monotonic() - t0
        check("P1-#16 续租最坏等待 < 40 秒（续租间隔）", waited < 40,
              "waited=%.3fs (busy_timeout=5000ms, blocker held 3s)" % waited)
    except Exception as e:
        waited = time.monotonic() - t0
        check("P1-#16 续租最坏等待 < 40 秒", False,
              "waited=%.3fs err=%r" % (waited, e))
    p.join(timeout=30)
    store.close()
    # #12：认领事务不被续租阻塞——认领另一审批在续租写事务持有期间仍能完成
    db2 = os.path.join(workdir, "p1_t112.db")
    store2 = ClaimStore(db2)
    store2.claim("APPR-P1-T112-A", "run-a", "inst", 1111,
                 "2026-12-03T00:00:00Z", clock)
    ready2 = mp.Event()
    done2 = mp.Event()
    p2 = mp.Process(target=_renew_blocker,
                    args=(db2, "APPR-P1-T112-A", 2.0, ready2, done2))
    p2.start()
    ready2.wait(timeout=30)
    t0 = time.monotonic()
    try:
        store2.claim("APPR-P1-T112-B", "run-b", "inst", 2222,
                     "2026-12-03T00:00:00Z", clock)
        waited = time.monotonic() - t0
        check("P1-#12 认领不被续租写事务无限阻塞（T112 回归）",
              waited < 40, "claim waited=%.3fs" % waited)
    except Exception as e:
        check("P1-#12 认领不被续租写事务无限阻塞", False, repr(e))
    p2.join(timeout=30)
    store2.close()


def main():
    workdir = sys.argv[1] if len(sys.argv) > 1 else "/tmp/s23v2_p3"
    os.makedirs(workdir, exist_ok=True)
    print("== P1 SQLite 认领、租约、Fencing 原型 ==")
    print("workdir=%s" % workdir, flush=True)
    test_concurrent_claim(workdir)
    test_kill_mid_claim(workdir)
    test_sigkill_rollback(workdir)
    test_renew_takeover_fencing(workdir)
    test_concurrent_takeover(workdir)
    test_renew_worst_wait(workdir)
    n_pass = sum(1 for _, ok, _ in RESULTS if ok)
    n_fail = len(RESULTS) - n_pass
    print("== P1 小结：共 %d 项，通过 %d 项，失败 %d 项 ==" % (len(RESULTS), n_pass, n_fail), flush=True)
    for name, ok, detail in RESULTS:
        if not ok:
            print("  FAIL: %s -- %s" % (name, detail), flush=True)
    return 0 if n_fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
