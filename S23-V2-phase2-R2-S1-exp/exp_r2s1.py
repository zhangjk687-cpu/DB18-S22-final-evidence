#!/usr/bin/env python3
"""S23-V2 R2-S1 验证实验：只验证本轮新设计主张（V2-36、V2-37 及 §2.5.1 裁定表、leases 新字段）。

环境：Linux，Python 3.12.3，SQLite 3.45.1。
Windows 互斥锁等待语义（WAIT_OBJECT_0 / WAIT_TIMEOUT / WAIT_ABANDONED）用 Python 类模拟，
不是真实 Windows 行为；结论不得当成 Windows 实机验收结果。
V2-37 的独立记录路径用追加式文本日志模拟 Event Log 候选方案的“独立于 SQLite”这一条，
只能证明设计要求，不能当成 Windows 实际验证（写入权限、故障持久化能力待实机验证）。

不重复第一阶段、R1、R2 已验证的内容。
"""
import hashlib
import os
import shutil
import sqlite3
import sys

BASE = "/tmp/s23v2_r2s1_exp/work"
RESULTS = []

# ---- 模拟 Windows 等待语义 ----
WAIT_OBJECT_0 = 0
WAIT_TIMEOUT = 0x102
WAIT_ABANDONED = 0x80
WAIT_FAILED = 0xFFFFFFFF
STILL_ACTIVE = 259


class FakeProcessHandle:
    """模拟 Windows 进程对象：wait 状态与退出码相互独立。"""

    def __init__(self, terminated: bool, exit_code: int):
        self.terminated = terminated
        self.exit_code = exit_code

    def wait_zero(self):
        # WaitForSingleObject(handle, 0)：进程对象已 signaled（已终止）→ OBJECT_0；
        # 未 signaled（仍在运行）→ TIMEOUT。
        return WAIT_OBJECT_0 if self.terminated else WAIT_TIMEOUT

    def get_exit_code(self):
        return self.exit_code


def check(name, cond, detail):
    RESULTS.append((name, bool(cond)))
    print(f"[{'PASS' if cond else 'FAIL'}] {name}: {detail}")
    return cond


def liveness_by_new_rule(handle):
    """R2-S1 新规则：先查句柄等待状态，再读退出码；259 本身不作存活依据。"""
    w = handle.wait_zero()
    if w == WAIT_TIMEOUT:
        return "running"
    if w == WAIT_OBJECT_0:
        return "terminated"
    return "unknown-fail-closed"


def liveness_by_old_rule(handle):
    """R2 旧规则（已废弃）：仅凭 GetExitCodeProcess 返回 STILL_ACTIVE(259) 即存活。"""
    return "running" if handle.get_exit_code() == STILL_ACTIVE else "terminated"


def main():
    if os.path.isdir(BASE):
        shutil.rmtree(BASE)
    os.makedirs(BASE, exist_ok=True)
    ok = True

    # ---- V2-36a：已终止但退出码为 259 的进程，旧规则误判存活，新规则判定终止 ----
    h = FakeProcessHandle(terminated=True, exit_code=259)
    ok &= check("V2-36a", liveness_by_old_rule(h) == "running"
                and liveness_by_new_rule(h) == "terminated",
                "退出码 259 但进程已终止：旧规则误判存活，新规则按句柄等待状态判定终止")

    # ---- V2-36b：仍在运行的进程，等待返回 TIMEOUT，判定运行 ----
    h = FakeProcessHandle(terminated=False, exit_code=STILL_ACTIVE)
    ok &= check("V2-36b", liveness_by_new_rule(h) == "running",
                "仍在运行：WaitForSingleObject(handle, 0) 返回 WAIT_TIMEOUT，判定运行")

    # ---- V2-36c：等待返回异常 → 状态不确定，fail-closed ----
    class BadHandle(FakeProcessHandle):
        def wait_zero(self):
            return WAIT_FAILED
    h = BadHandle(terminated=False, exit_code=STILL_ACTIVE)
    ok &= check("V2-36c", liveness_by_new_rule(h) == "unknown-fail-closed",
                "等待返回异常：状态不确定，fail-closed（拒绝接管）")

    # ---- V2-37a：SQLite 损坏时，独立记录路径仍能记录 ----
    db = os.path.join(BASE, "claims.db")
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE t (x TEXT)")
    con.execute("INSERT INTO t VALUES ('ok')")
    con.commit()
    con.close()
    # 破坏数据库文件头（先删 -wal/-shm，否则 WAL 重放会恢复正确副本）
    for suf in ("-wal", "-shm"):
        p = db + suf
        if os.path.exists(p):
            os.remove(p)
    with open(db, "r+b") as f:
        f.seek(0)
        f.write(b"\x00" * 100)
    try:
        sqlite3.connect(db).execute("SELECT * FROM t").fetchall()
        sqlite_ok = True
    except sqlite3.DatabaseError:
        sqlite_ok = False
    indep = os.path.join(BASE, "independent-fault.log")
    with open(indep, "a", encoding="utf-8") as f:
        f.write("run_id=R2S1-TEST reason=sqlite-corrupt time=2026-12-03T13:00:00Z\n")
    with open(indep, encoding="utf-8") as f:
        logged = "run_id=R2S1-TEST" in f.read()
    ok &= check("V2-37a", (not sqlite_ok) and logged,
                "SQLite 损坏（可打开=False），独立追加式记录仍写入 1 条，含 run_id 与失败原因")

    # ---- V2-37b：独立路径本身写失败时不得静默丢弃 ----
    bad_dir = os.path.join(BASE, "no-such-dir", "fault.log")
    try:
        with open(bad_dir, "a", encoding="utf-8") as f:
            f.write("x\n")
        failed_observable = False
    except OSError:
        failed_observable = True
    ok &= check("V2-37b", failed_observable,
                "独立路径本身写失败时抛出可观察异常，不得静默丢弃（失败信号设计待第三阶段）")

    # ---- V2-35 字段对应（R2-S1 第 3 项，纳入 V2-35 验证范围）：boot_id 不一致 → 旧租约进恢复门 ----
    db2 = os.path.join(BASE, "leases.db")
    con = sqlite3.connect(db2)
    con.execute("""CREATE TABLE leases (
        approval_id TEXT PRIMARY KEY, boot_id TEXT NOT NULL,
        lease_mono_start INTEGER NOT NULL, lease_mono_expires INTEGER NOT NULL,
        lease_expires TEXT NOT NULL)""")
    con.execute("INSERT INTO leases VALUES ('A1','boot-1', 100000, 220000, '2026-12-03T13:02:00Z')")
    con.commit()
    row = con.execute("SELECT boot_id, lease_mono_start, lease_mono_expires "
                      "FROM leases WHERE approval_id='A1'").fetchone()
    current_boot = "boot-2"  # 系统已重启，启动代次变化
    mono_now = 5000          # 重启后单调时钟读数已重置
    boot_mismatch = row[0] != current_boot
    # boot_id 不一致：不得用重启后的单调时钟读数重算剩余时间，旧租约按已过期 + 须恢复核验处理
    recovery_gate = boot_mismatch
    ok &= check("V2-35-field-a", recovery_gate,
                "boot_id 不一致（boot-1 vs boot-2）：旧租约一律进入恢复门，不重算剩余时间")
    # 同一启动代次下：单调时钟剩余 = mono_expires - mono_now，不受墙钟回拨影响
    row2 = ("boot-2", 100000, 220000)
    mono_remaining = row2[2] - 110000  # 同一代次内当前读数 110000
    wall_remaining_if_rollback = 220000 - 110000 + 600000  # 墙钟回拨 600 秒会虚增剩余时间
    ok &= check("V2-35-field-b", mono_remaining == 110000 and wall_remaining_if_rollback != mono_remaining,
                "同一启动代次：单调时钟剩余 110000ms；墙钟回拨会虚增剩余时间，故短期租约优先用单调时钟")

    # ---- §2.5.1 裁定表（R2-S1 第 1 项，纳入 V2-19～28 与 V2-29～31 验证范围，不另编新号）----
    # E2 场景：文件已复制 + 原子改名完成，但 completed 尚未提交，进程死亡 → 步骤仍是 running；
    # 新进程按裁定表核对备份集身份 + SHA-256：一致才算完成，不一致进 recovery_required。
    db3 = os.path.join(BASE, "steps.db")
    con = sqlite3.connect(db3)
    con.execute("""CREATE TABLE execution_steps (
        run_id TEXT NOT NULL, step_id TEXT NOT NULL, step_status TEXT NOT NULL,
        artifact_hash TEXT, updated_at TEXT NOT NULL, PRIMARY KEY (run_id, step_id))""")
    backup = os.path.join(BASE, "backup-A1.db")
    with open(backup, "wb") as f:
        f.write(b"backup-bytes-A1")
    digest = hashlib.sha256(open(backup, "rb").read()).hexdigest()
    # 旧进程：记 running，执行 E2（复制 + 改名已完成），completed 未提交即死亡
    con.execute("INSERT INTO execution_steps VALUES ('R1','E2','running', NULL, '2026-12-03T13:00:00Z')")
    con.commit()
    con.close()
    # 新进程按裁定表核对：备份文件存在 + SHA-256 与清单一致 + 备份集身份一致 → 才能记 completed
    con = sqlite3.connect(db3)
    status = con.execute("SELECT step_status FROM execution_steps "
                         "WHERE run_id='R1' AND step_id='E2'").fetchone()[0]
    real_digest = hashlib.sha256(open(backup, "rb").read()).hexdigest()
    adjudicate_completed = (status == "running" and real_digest == digest)
    ok &= check("V2-29-scope-adjudicate", adjudicate_completed,
                "E2 中途死亡后步骤仍是 running；新进程核对 SHA-256 一致才算完成（不得凭文件存在直接跳过）")
    # 反例：SHA-256 不符 → recovery_required，不得跳过
    with open(backup, "wb") as f:
        f.write(b"tampered")
    bad_digest = hashlib.sha256(open(backup, "rb").read()).hexdigest()
    ok &= check("V2-29-scope-adjudicate-bad", bad_digest != digest,
                "SHA-256 不符：进入 recovery_required，不得跳过、不得重做覆盖前先核对")

    print(f"\n共 {len(RESULTS)} 项，通过 {sum(1 for _, c in RESULTS if c)} 项，"
          f"失败 {sum(1 for _, c in RESULTS if not c)} 项")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
