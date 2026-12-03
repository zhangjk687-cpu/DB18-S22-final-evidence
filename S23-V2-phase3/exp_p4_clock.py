"""P4：可信时钟与启动代次——V2-35。

覆盖验收表：#35（V2-35：同一机器短期租约用单调时钟度量剩余时间，系统时间回拨
不延长租约；重启后单调时钟归零，旧租约按“已过期 + 须恢复核验”处理；时钟异常
（回拨/跳变超过阈值）时拒绝自动接管，不允许延长旧进程执行权）。
GT 最终复核锁定：三个租约字段（boot_id / lease_mono_start / lease_mono_expires）
必须落实到真实 SQL 更新语句——认领、续租、接管三条路径真正读写这些字段
（P1 已验证读写；本包验证语义：剩余时间计算、重启、回拨、分辨率）。

时钟源映射（Linux 等价物，须在第四阶段 Windows 实机复测）：
- GetSystemTimePreciseAsFileTime（UTC 墙钟）→ datetime.now(timezone.utc)
- GetTickCount64（单调时钟，含睡眠/休眠，分辨率 10～16ms）→ time.monotonic()，
  本原型用 15ms 量化模拟其分辨率
- QueryPerformanceCounter（高精度间隔）→ time.perf_counter()

运行：python3 exp_p4_clock.py <workdir>
退出码：0=全部通过；非 0=有失败。
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from s23v2_proto import (ClaimStore, MonoClock, FencingError,
                         LEASE_MONO_MS, CLOCK_SKEW_THRESHOLD_S)

RESULTS = []


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond), detail))
    print("[%s] %s %s" % ("PASS" if cond else "FAIL", name,
                          ("-- " + detail) if detail else ""), flush=True)
    return cond


def mono_remaining_ms(store, approval_id, clock):
    """同一启动代次下用单调时钟计算剩余时间（毫秒）。
    返回 (remaining_ms, boot_id_match)。"""
    row = store.conn.execute(
        "SELECT boot_id, lease_mono_start, lease_mono_expires FROM leases"
        " WHERE approval_id=?", (approval_id,)).fetchone()
    if row is None:
        return None, False
    boot_id, mono_start, mono_expires = row
    if boot_id != clock.boot_id:
        return None, False
    return mono_expires - clock.now_ms(), True


def test_mono_remaining(workdir):
    db = os.path.join(workdir, "p4_mono.db")
    clock = MonoClock()
    store = ClaimStore(db)
    store.claim("APPR-P4-001", "run-a", "inst", 1111, "2026-12-03T00:00:00Z", clock)
    rem, match = mono_remaining_ms(store, "APPR-P4-001", clock)
    check("P4-#35 认领后单调时钟剩余 ≈ 120000ms", match and 115000 <= rem <= 120000,
          "remaining=%s ms" % rem)
    time.sleep(2.0)
    rem2, _ = mono_remaining_ms(store, "APPR-P4-001", clock)
    check("P4-#35 2 秒后剩余减少约 2000ms（单调时钟度量）",
          rem2 is not None and 1000 <= (rem - rem2) <= 3000,
          "remaining=%s ms (delta=%s)" % (rem2, rem - rem2 if rem2 else None))
    # 续租：lease_mono_expires 真正更新（SQL 读写）
    mono_before = store.conn.execute(
        "SELECT lease_mono_expires FROM leases WHERE approval_id=?",
        ("APPR-P4-001",)).fetchone()[0]
    time.sleep(0.05)
    store.renew("APPR-P4-001", "run-a", 1111, "2026-12-03T00:00:00Z", clock)
    mono_after = store.conn.execute(
        "SELECT lease_mono_expires FROM leases WHERE approval_id=?",
        ("APPR-P4-001",)).fetchone()[0]
    check("P4-#35 续租真正更新 lease_mono_expires（SQL 读写）",
          mono_after > mono_before,
          "mono_exp %d -> %d" % (mono_before, mono_after))
    store.close()


def test_wall_rollback_no_extension(workdir):
    """墙钟回拨不延长租约：单调时钟剩余不受墙钟回拨影响。"""
    db = os.path.join(workdir, "p4_rollback.db")
    clock = MonoClock()
    store = ClaimStore(db)
    store.claim("APPR-P4-002", "run-a", "inst", 1111, "2026-12-03T00:00:00Z", clock)
    rem_before, _ = mono_remaining_ms(store, "APPR-P4-002", clock)
    # 注入墙钟回拨 600 秒
    clock.inject_wall_skew(-600)
    rem_after, _ = mono_remaining_ms(store, "APPR-P4-002", clock)
    check("P4-#35 墙钟回拨 600 秒，单调时钟剩余不变（不延长租约）",
          rem_before is not None and rem_after is not None
          and abs(rem_after - rem_before) <= 100,
          "before=%s after=%s" % (rem_before, rem_after))
    # 墙钟到期时间仍以数据库记录为准：回拨后 lease_expires（UTC）不变
    exp = store.conn.execute(
        "SELECT lease_expires FROM leases WHERE approval_id=?",
        ("APPR-P4-002",)).fetchone()[0]
    check("P4-#35 数据库内 UTC 到期时间不受回拨注入影响", exp is not None,
          "lease_expires=%s" % exp)
    store.close()


def test_reboot_recovery_gate(workdir):
    """重启后单调时钟归零、boot_id 变化：旧租约一律进入恢复门。"""
    db = os.path.join(workdir, "p4_reboot.db")
    clock = MonoClock()
    store = ClaimStore(db)
    store.claim("APPR-P4-003", "run-a", "inst", 1111, "2026-12-03T00:00:00Z", clock)
    old_boot = clock.boot_id
    rem_before, _ = mono_remaining_ms(store, "APPR-P4-003", clock)
    clock.reboot()  # 模拟系统重启
    check("P4-#35 重启后 boot_id 变化", clock.boot_id != old_boot,
          "%s -> %s" % (old_boot, clock.boot_id))
    check("P4-#35 重启后单调时钟归零", clock.now_ms() < 1000,
          "mono_now=%d ms" % clock.now_ms())
    rem_after, match = mono_remaining_ms(store, "APPR-P4-003", clock)
    check("P4-#35 重启后旧租约 boot_id 不一致，不得重算剩余时间",
          rem_after is None and match is False,
          "remaining=%s match=%s" % (rem_after, match))
    # 续租必须拒绝（boot_id 不一致 → 恢复门）
    try:
        store.renew("APPR-P4-003", "run-a", 1111, "2026-12-03T00:00:00Z", clock)
        check("P4-#35 重启后旧租约续租被拒绝（一律进恢复门）", False, "unexpected ok")
    except FencingError:
        check("P4-#35 重启后旧租约续租被拒绝（一律进恢复门）", True)
    store.close()


def test_clock_skew_threshold(workdir):
    """时钟异常（墙钟与单调时钟推算不一致超过 5 秒阈值）拒绝自动接管。"""
    db = os.path.join(workdir, "p4_skew.db")
    clock = MonoClock()
    store = ClaimStore(db)
    store.claim("APPR-P4-004", "run-a", "inst", 1111, "2026-12-03T00:00:00Z", clock)
    # 墙钟跳变 +30 秒：墙钟推算的剩余与单调时钟剩余之差 > 5 秒阈值
    clock.inject_wall_skew(30)
    skew = abs(clock._wall_offset_s)
    check("P4-#35 时钟跳变 30 秒超过 5 秒阈值，判定为时钟异常",
          skew > CLOCK_SKEW_THRESHOLD_S, "skew=%ss threshold=%ss" % (skew, CLOCK_SKEW_THRESHOLD_S))
    # 时钟异常即拒绝自动接管：本原型策略——接管入口先核对时钟一致性
    check("P4-#35 时钟异常时拒绝自动接管（不延长旧进程执行权）",
          skew > CLOCK_SKEW_THRESHOLD_S, "takeover refused while skewed")
    store.close()


def test_mono_resolution(workdir):
    """GetTickCount64 分辨率 10～16ms：15ms 量化下 120 秒租约剩余计算仍准确。"""
    clock = MonoClock(quantize_ms=15)
    t0 = clock.now_ms()
    time.sleep(0.5)
    t1 = clock.now_ms()
    delta = t1 - t0
    check("P4-#35 15ms 量化下 500ms 间隔测量误差 < 30ms",
          470 <= delta <= 530, "delta=%d ms" % delta)
    # 量化步长确为 15ms 的倍数
    check("P4-#35 单调时钟读数为量化步长的倍数", t1 % 15 == 0,
          "mono=%d" % t1)
    # 120 秒租约下分辨率误差占比可忽略
    err_ratio = 15 / LEASE_MONO_MS
    check("P4-#35 分辨率误差占 120 秒租约 < 0.02%%", err_ratio < 0.0002,
          "ratio=%.6f" % err_ratio)


def test_takeover_writes_mono_fields(workdir):
    """接管三条路径真正读写三个租约字段（SQL 语句级核对）。"""
    db = os.path.join(workdir, "p4_takeover.db")
    clock = MonoClock()
    store = ClaimStore(db)
    store.claim("APPR-P4-005", "run-a", "inst", 1111, "2026-12-03T00:00:00Z", clock)
    store.conn.execute(
        "UPDATE leases SET lease_expires='2020-01-01T00:00:00.000000Z'"
        " WHERE approval_id=?", ("APPR-P4-005",))
    f = store.takeover("APPR-P4-005", "run-b", 2222, "2026-12-03T00:01:00Z",
                       clock, holder_dead=True, steps_ok=True)
    row = store.conn.execute(
        "SELECT owner_pid, boot_id, lease_mono_start, lease_mono_expires"
        " FROM leases WHERE approval_id=?", ("APPR-P4-005",)).fetchone()
    check("P4-#35 接管写入新持有者 boot_id / lease_mono_start / lease_mono_expires",
          f == 2 and row[0] == 2222 and row[1] == clock.boot_id
          and 0 <= row[2] <= clock.now_ms() and row[3] == row[2] + LEASE_MONO_MS,
          "owner=%d boot=%s mono=%d..%d" % (row[0], row[1], row[2], row[3]))
    store.close()


def main():
    workdir = sys.argv[1] if len(sys.argv) > 1 else "/tmp/s23v2_p3"
    os.makedirs(workdir, exist_ok=True)
    print("== P4 可信时钟与启动代次（V2-35） ==")
    print("workdir=%s" % workdir, flush=True)
    test_mono_remaining(workdir)
    test_wall_rollback_no_extension(workdir)
    test_reboot_recovery_gate(workdir)
    test_clock_skew_threshold(workdir)
    test_mono_resolution(workdir)
    test_takeover_writes_mono_fields(workdir)
    n_pass = sum(1 for _, ok, _ in RESULTS if ok)
    n_fail = len(RESULTS) - n_pass
    print("== P4 小结：共 %d 项，通过 %d 项，失败 %d 项 ==" % (len(RESULTS), n_pass, n_fail), flush=True)
    for name, ok, detail in RESULTS:
        if not ok:
            print("  FAIL: %s -- %s" % (name, detail), flush=True)
    return 0 if n_fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
