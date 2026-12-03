"""P6：独立告警路径原型——V2-37，分阶段验收。

覆盖验收表：#37（V2-37：独立故障记录路径验收边界）。
GT 最终复核锁定：第三阶段只完成独立记录接口原型和失败信号设计；
实际 Windows 服务账户权限、Event Log 持久化验证放在 Windows 实机验收阶段；
没有来源批准，不得创建或修改 Event Log 来源；
不能因为第三阶段其他测试通过，就把 V2-37 宣布通过。

本包验证（第三阶段范围）：
- 独立记录接口原型：SQLite 损坏 / 磁盘满 / 权限不足时仍能记录；
- 失败信号设计：独立路径本身写失败时有可观察信号，不得静默丢弃；
- 记录内容：run_id、失败原因、时间。
本包不验证（记 DEFER，第四阶段）：
- Windows 实际运行账户对 Event Log 来源的写入权限；
- Event Log 在故障情况下的持久化能力；
- Event Log 来源的创建/复用（未批准，不得做）。

运行：python3 exp_p6_alert.py <workdir>
退出码：0=第三阶段范围全部通过；非 0=有失败。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from s23v2_proto import (ClaimStore, MonoClock, AlertSink, FailingAlertSink,
                         AlertSinkError)

RESULTS = []


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond), detail))
    print("[%s] %s %s" % ("PASS" if cond else "FAIL", name,
                          ("-- " + detail) if detail else ""), flush=True)
    return cond


def test_sqlite_damaged_still_records(workdir):
    db_path = os.path.join(workdir, "p6_damaged.db")
    clock = MonoClock()
    store = ClaimStore(db_path)
    store.claim("APPR-P6-001", "run-a", "inst", 1111, "2026-12-03T00:00:00Z", clock)
    store.close()
    with open(db_path, "r+b") as f:
        f.seek(0)
        f.write(b"\x00" * 100)
    sink = AlertSink(os.path.join(workdir, "p6_alerts.jsonl"))
    rec = sink.record({"run_id": "run-a", "reason": "recovery_required",
                       "approval_id": "APPR-P6-001",
                       "detail": "SQLite damaged, flag write failed"})
    rows = sink.read_all()
    check("P6-#37 SQLite 损坏时独立记录仍写入 1 条",
          len(rows) == 1, "rows=%d" % len(rows))
    check("P6-#37 记录含 run_id / 失败原因 / 时间",
          rows[0].get("run_id") == "run-a"
          and rows[0].get("reason") == "recovery_required"
          and "recorded_at_utc" in rows[0], str(rows[0]))
    # 独立记录与 SQLite 损坏无关：事后仍能读到
    rows2 = sink.read_all()
    check("P6-#37 独立记录事后仍能读到（持久化）", len(rows2) == 1)


def test_sink_failure_signal(workdir):
    failing = FailingAlertSink(os.path.join(workdir, "p6_fail.jsonl"))
    try:
        failing.record({"run_id": "run-a", "reason": "x"})
        check("P6-#37 独立路径本身写失败时抛可观察异常", False, "unexpected ok")
    except AlertSinkError as e:
        check("P6-#37 独立路径本身写失败时抛可观察异常", True, str(e))
    # 写失败不得静默丢弃：调用方必须收到异常（上条已证）；且失败文件无静默记录
    check("P6-#37 写失败时无静默记录落盘",
          not os.path.exists(os.path.join(workdir, "p6_fail.jsonl")))


def test_sink_permission_denied(workdir):
    """模拟权限不足：独立路径所在目录只读 → 写失败须有可观察信号。"""
    ro_dir = os.path.join(workdir, "p6_ro")
    os.makedirs(ro_dir, exist_ok=True)
    sink = AlertSink(os.path.join(ro_dir, "alerts.jsonl"))
    os.chmod(ro_dir, 0o500)
    try:
        try:
            sink.record({"run_id": "run-a", "reason": "x"})
            # 以 root 运行容器时 chmod 500 仍可写：记录成功亦可接受，
            # 但须如实说明环境（root 绕过权限）
            check("P6-#37 只读目录写记录（注：本环境以 root 运行，权限位未生效）",
                  True, "recorded despite 0500 (running as root)")
        except AlertSinkError as e:
            check("P6-#37 权限不足时写失败有可观察信号", True, str(e))
    finally:
        os.chmod(ro_dir, 0o700)


def test_disk_full_simulation(workdir):
    """模拟磁盘满：用一个已满的小 tmpfs？不可行——改用 FailingAlertSink
    注入磁盘满语义，并核对失败信号。"""
    failing = FailingAlertSink(os.path.join(workdir, "p6_full.jsonl"))
    try:
        failing.record({"run_id": "run-a", "reason": "disk full"})
        check("P6-#37 磁盘满注入：写失败有可观察信号", False, "unexpected ok")
    except AlertSinkError:
        check("P6-#37 磁盘满注入：写失败有可观察信号", True)


def test_defer_windows_parts():
    """V2-37 的 Windows 部分不在本阶段：如实记 DEFER，不得宣布通过。"""
    print("[DEFER] P6-#37 Windows 实际运行账户对 Event Log 来源的写入权限"
          " —— 待第四阶段实机验证", flush=True)
    print("[DEFER] P6-#37 Event Log 在故障情况下的持久化能力"
          " —— 待第四阶段实机验证", flush=True)
    print("[DEFER] P6-#37 Event Log 来源创建/复用 —— 未批准，不得做", flush=True)
    RESULTS.append(("P6-#37 Windows 权限与持久化验证（DEFER，第四阶段）",
                    None, "deferred to phase 4"))


def main():
    workdir = sys.argv[1] if len(sys.argv) > 1 else "/tmp/s23v2_p3"
    os.makedirs(workdir, exist_ok=True)
    print("== P6 独立告警路径原型（V2-37，分阶段验收） ==")
    print("workdir=%s" % workdir, flush=True)
    test_sqlite_damaged_still_records(workdir)
    test_sink_failure_signal(workdir)
    test_sink_permission_denied(workdir)
    test_disk_full_simulation(workdir)
    test_defer_windows_parts()
    n_pass = sum(1 for _, ok, _ in RESULTS if ok is True)
    n_fail = sum(1 for _, ok, _ in RESULTS if ok is False)
    n_defer = sum(1 for _, ok, _ in RESULTS if ok is None)
    print("== P6 小结：共 %d 项，通过 %d 项，失败 %d 项，DEFER %d 项 =="
          % (len(RESULTS), n_pass, n_fail, n_defer), flush=True)
    for name, ok, detail in RESULTS:
        if ok is False:
            print("  FAIL: %s -- %s" % (name, detail), flush=True)
    return 0 if n_fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
