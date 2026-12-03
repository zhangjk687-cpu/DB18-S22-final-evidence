"""S23-V2 第三阶段独立原型库（Linux 模拟）。

依据：第二阶段定稿 R2-S1（固定提交 878465e7）——设计书②《最小数据库结构》、
设计书③《Windows 安全执行机制》、设计书④《最小验收表》（37 项）。

范围：只做独立原型与故障注入验证。隔离目录中的模拟数据库。
不写生产代码、不启动生产服务、不操作真实数据库、不改 A9～A14、
不创建/修改 Windows Event Log 来源。

证据边界：
- Windows 命名互斥锁、进程句柄等待状态、GetExitCodeProcess、GetTickCount64、
  Windows Event Log 均用 Python 类模拟，不是真实 Windows 行为；
  结论不得当成 Windows 实机验收结果（第四阶段）。
- 断电测试不能用 kill -9 替代；本阶段不做断电验收（验收表 #3 记 DEFER）。
- V2-37 的 Windows 服务账户权限与 Event Log 持久化验证不在本阶段（记 DEFER）。
"""

import hashlib
import json
import os
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone

# ---------------------------------------------------------------------------
# 常量（设计值）
# ---------------------------------------------------------------------------
LEASE_SECONDS = 120            # 租约 120 秒（设计书③第三节）
RENEW_INTERVAL = 40            # 续租间隔 40 秒
BUSY_TIMEOUT_MS = 5000         # busy_timeout 初值（设计书②第四节）
LEASE_MONO_MS = 120_000        # 租约时长（单调时钟，毫秒）
CLOCK_SKEW_THRESHOLD_S = 5     # 时钟异常阈值初值 5 秒（设计书② §2.4）

# Windows 等待返回值（模拟）
WAIT_OBJECT_0 = 0
WAIT_TIMEOUT = 258
WAIT_ABANDONED = 0x80
STILL_ACTIVE = 259

SCHEMA = """
CREATE TABLE IF NOT EXISTS claims (
    approval_id   TEXT PRIMARY KEY,
    run_id        TEXT NOT NULL,
    instance      TEXT NOT NULL,
    claimant_pid  INTEGER NOT NULL,
    claimant_created TEXT NOT NULL,
    claimed_at    TEXT NOT NULL,
    fencing       INTEGER NOT NULL,
    status        TEXT NOT NULL DEFAULT 'claimed'
                  CHECK (status IN ('claimed', 'used', 'revoked'))
);
CREATE TABLE IF NOT EXISTS leases (
    approval_id   TEXT PRIMARY KEY REFERENCES claims(approval_id),
    owner_pid     INTEGER NOT NULL,
    owner_created TEXT NOT NULL,
    run_id        TEXT NOT NULL,
    fencing       INTEGER NOT NULL,
    lease_expires TEXT NOT NULL,
    renew_nonce   TEXT NOT NULL,
    boot_id       TEXT NOT NULL,
    lease_mono_start   INTEGER NOT NULL,
    lease_mono_expires INTEGER NOT NULL
);
CREATE VIEW IF NOT EXISTS consumed AS
    SELECT approval_id FROM claims WHERE status IN ('claimed', 'used');
CREATE TABLE IF NOT EXISTS recovery_flags (
    flag_id       TEXT PRIMARY KEY,
    reason        TEXT NOT NULL,
    raised_at     TEXT NOT NULL,
    raised_by_pid INTEGER NOT NULL,
    cleared_at    TEXT,
    cleared_by    TEXT
);
CREATE TABLE IF NOT EXISTS execution_steps (
    run_id        TEXT NOT NULL,
    step_id       TEXT NOT NULL,
    step_status   TEXT NOT NULL DEFAULT 'pending'
                  CHECK (step_status IN ('pending', 'running', 'completed',
                                         'failed', 'recovery_required')),
    artifact_hash TEXT,
    updated_at    TEXT NOT NULL,
    PRIMARY KEY (run_id, step_id)
);
"""


def utc_now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def utc_plus(seconds):
    return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).strftime(
        "%Y-%m-%dT%H:%M:%S.%fZ")


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------------------
# 单调时钟（Linux 等价物：time.monotonic() 对应 GetTickCount64；
# GetTickCount64 分辨率 10～16ms、含睡眠/休眠——用 15ms 量化模拟）
# ---------------------------------------------------------------------------
def _system_boot_id():
    """系统启动代次：Linux 下取 /proc/stat 的 btime（系统启动时间戳），
    同一启动代次内的所有进程共享同一 boot_id；读不到时退回随机值。"""
    try:
        with open("/proc/stat", "r") as f:
            for line in f:
                if line.startswith("btime "):
                    return "boot-" + line.split()[1]
    except Exception:
        pass
    return "boot-" + uuid.uuid4().hex[:8]


class MonoClock:
    """单调时钟源。quantize_ms 模拟 GetTickCount64 的 10～16ms 分辨率。"""

    def __init__(self, quantize_ms=15, boot_id=None):
        self.quantize_ms = quantize_ms
        self.boot_id = boot_id or _system_boot_id()
        self._t0 = time.monotonic()
        self._wall_offset_s = 0.0  # 注入用：墙钟回拨/跳变（秒）

    def now_ms(self):
        raw = (time.monotonic() - self._t0) * 1000.0
        if self.quantize_ms:
            raw = int(raw // self.quantize_ms) * self.quantize_ms
        return int(raw)

    def wall_now(self):
        """墙钟（UTC）。可注入回拨：wall_offset_s 为负即回拨。"""
        return datetime.now(timezone.utc) + timedelta(seconds=self._wall_offset_s)

    def inject_wall_skew(self, seconds):
        self._wall_offset_s += seconds

    def reboot(self):
        """模拟系统重启：单调时钟归零、boot_id 变化。"""
        self._t0 = time.monotonic()
        self.boot_id = "boot-" + uuid.uuid4().hex[:8]
        self._wall_offset_s = 0.0


# ---------------------------------------------------------------------------
# 认领库（ClaimStore）
# ---------------------------------------------------------------------------
class ClaimError(Exception):
    pass


class FencingError(Exception):
    pass


class ClaimStore:
    """认领库原型：claims + leases + recovery_flags + execution_steps。"""

    def __init__(self, path, busy_timeout_ms=BUSY_TIMEOUT_MS):
        self.path = path
        self.busy_timeout_ms = busy_timeout_ms
        self.conn = sqlite3.connect(path, timeout=busy_timeout_ms / 1000.0,
                                    isolation_level=None, check_same_thread=False)
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA synchronous=FULL")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.execute("PRAGMA temp_store=MEMORY")
        self.conn.execute(f"PRAGMA busy_timeout={busy_timeout_ms}")
        self.conn.executescript(SCHEMA)

    def close(self):
        try:
            self.conn.close()
        except Exception:
            pass

    # -- 认领：同一 BEGIN IMMEDIATE 事务内同时写 claims + 初始 leases --
    def claim(self, approval_id, run_id, instance, pid, created,
              clock, crash_after_claims=False):
        """crash_after_claims=True：注入——claims 已插、leases 未插时模拟进程死亡
        （用独立连接执行到一半后回滚，等价于 kill -9 的事务回滚语义）。"""
        cur = self.conn.cursor()
        cur.execute("BEGIN IMMEDIATE")
        try:
            row = cur.execute(
                "SELECT approval_id FROM claims WHERE approval_id = ?",
                (approval_id,)).fetchone()
            if row is not None:
                cur.execute("ROLLBACK")
                raise ClaimError("already claimed: %s" % approval_id)
            mono = clock.now_ms()
            cur.execute(
                "INSERT INTO claims (approval_id, run_id, instance, claimant_pid,"
                " claimant_created, claimed_at, fencing, status)"
                " VALUES (?,?,?,?,?,?,1,'claimed')",
                (approval_id, run_id, instance, pid, created, utc_now()))
            if crash_after_claims:
                # 模拟进程在两条 INSERT 之间被杀：事务未提交即回滚
                cur.execute("ROLLBACK")
                raise ClaimError("injected crash after claims insert (rolled back)")
            cur.execute(
                "INSERT INTO leases (approval_id, owner_pid, owner_created, run_id,"
                " fencing, lease_expires, renew_nonce, boot_id,"
                " lease_mono_start, lease_mono_expires)"
                " VALUES (?,?,?,?,1,?,?,?,?,?)",
                (approval_id, pid, created, run_id, utc_plus(LEASE_SECONDS),
                 uuid.uuid4().hex, clock.boot_id, mono, mono + LEASE_MONO_MS))
            cur.execute("COMMIT")
        except ClaimError:
            raise
        except Exception as e:
            try:
                cur.execute("ROLLBACK")
            except Exception:
                pass
            raise ClaimError(str(e))
        return 1

    # -- 续租：独立事务；三个租约字段真正读写 --
    def renew(self, approval_id, run_id, pid, created, clock):
        cur = self.conn.cursor()
        cur.execute("BEGIN IMMEDIATE")
        try:
            row = cur.execute(
                "SELECT owner_pid, owner_created, run_id, fencing, lease_expires,"
                " renew_nonce, boot_id FROM leases WHERE approval_id = ?",
                (approval_id,)).fetchone()
            if row is None:
                cur.execute("ROLLBACK")
                raise ClaimError("no lease: %s" % approval_id)
            (opid, ocreated, orun, fencing, expires, _nonce, boot_id) = row
            if (opid, ocreated, orun) != (pid, created, run_id):
                cur.execute("ROLLBACK")
                raise FencingError("renew identity mismatch (not owner)")
            if boot_id != clock.boot_id:
                cur.execute("ROLLBACK")
                raise FencingError("renew boot_id mismatch -> recovery gate")
            if expires <= utc_now():
                cur.execute("ROLLBACK")
                raise FencingError("renew lease expired")
            mono = clock.now_ms()
            cur.execute(
                "UPDATE leases SET lease_expires = ?, renew_nonce = ?,"
                " lease_mono_expires = ? WHERE approval_id = ? AND fencing = ?"
                " AND owner_pid = ? AND owner_created = ? AND run_id = ?",
                (utc_plus(LEASE_SECONDS), uuid.uuid4().hex, mono + LEASE_MONO_MS,
                 approval_id, fencing, pid, created, run_id))
            if cur.rowcount != 1:
                cur.execute("ROLLBACK")
                raise FencingError("renew lost lock (changes != 1)")
            cur.execute("COMMIT")
        except (ClaimError, FencingError):
            raise
        except Exception as e:
            try:
                cur.execute("ROLLBACK")
            except Exception:
                pass
            raise FencingError(str(e))
        return fencing

    # -- 接管：事务化接管；fencing + 1；三个租约字段真正读写 --
    def takeover(self, approval_id, new_run_id, new_pid, new_created, clock,
                 holder_dead, steps_ok):
        """holder_dead：调用方已在事务外判定旧持有者死亡（OpenProcess + 创建时间）。
        steps_ok：调用方已查 execution_steps，恢复核验通过。"""
        cur = self.conn.cursor()
        cur.execute("BEGIN IMMEDIATE")
        try:
            row = cur.execute(
                "SELECT owner_pid, owner_created, run_id, fencing, lease_expires,"
                " boot_id FROM leases WHERE approval_id = ?",
                (approval_id,)).fetchone()
            if row is None:
                cur.execute("ROLLBACK")
                raise ClaimError("no lease: %s" % approval_id)
            (_opid, _ocreated, _orun, fencing, expires, _boot) = row
            if expires > utc_now():
                cur.execute("ROLLBACK")
                raise FencingError("takeover refused: lease not expired")
            if not holder_dead:
                cur.execute("ROLLBACK")
                raise FencingError("takeover refused: holder alive or unknown")
            if not steps_ok:
                cur.execute("ROLLBACK")
                raise FencingError("takeover refused: recovery gate not passed")
            mono = clock.now_ms()
            cur.execute(
                "UPDATE leases SET owner_pid = ?, owner_created = ?, run_id = ?,"
                " fencing = fencing + 1, lease_expires = ?, renew_nonce = ?,"
                " boot_id = ?, lease_mono_start = ?, lease_mono_expires = ?"
                " WHERE approval_id = ? AND fencing = ?",
                (new_pid, new_created, new_run_id, utc_plus(LEASE_SECONDS),
                 uuid.uuid4().hex, clock.boot_id, mono, mono + LEASE_MONO_MS,
                 approval_id, fencing))
            if cur.rowcount != 1:
                cur.execute("ROLLBACK")
                raise FencingError("takeover race lost (changes != 1)")
            row2 = cur.execute(
                "SELECT fencing FROM leases WHERE approval_id = ?",
                (approval_id,)).fetchone()
            if row2[0] != fencing + 1:
                cur.execute("ROLLBACK")
                raise FencingError("takeover fencing re-read mismatch")
            cur.execute("COMMIT")
        except (ClaimError, FencingError):
            raise
        except Exception as e:
            try:
                cur.execute("ROLLBACK")
            except Exception:
                pass
            raise FencingError(str(e))
        return fencing + 1

    # -- 每步 E 操作前的 fencing 复核 --
    def assert_fencing(self, approval_id, run_id, fencing):
        row = self.conn.execute(
            "SELECT run_id, fencing, lease_expires FROM leases"
            " WHERE approval_id = ?", (approval_id,)).fetchone()
        if row is None:
            raise FencingError("no lease")
        (orun, f, expires) = row
        if orun != run_id or f != fencing:
            raise FencingError("fencing mismatch: want %s/%s got %s/%s"
                               % (run_id, fencing, orun, f))
        if expires <= utc_now():
            raise FencingError("lease expired")
        return True

    # -- execution_steps --
    def step_set(self, run_id, step_id, status, artifact_hash=None):
        self.conn.execute(
            "INSERT INTO execution_steps (run_id, step_id, step_status,"
            " artifact_hash, updated_at) VALUES (?,?,?,?,?)"
            " ON CONFLICT(run_id, step_id) DO UPDATE SET step_status=excluded.step_status,"
            " artifact_hash=excluded.artifact_hash, updated_at=excluded.updated_at",
            (run_id, step_id, status, artifact_hash, utc_now()))

    def step_get(self, run_id, step_id):
        row = self.conn.execute(
            "SELECT step_status, artifact_hash FROM execution_steps"
            " WHERE run_id = ? AND step_id = ?", (run_id, step_id)).fetchone()
        return row

    def steps_all(self, run_id):
        return self.conn.execute(
            "SELECT step_id, step_status, artifact_hash FROM execution_steps"
            " WHERE run_id = ? ORDER BY step_id", (run_id,)).fetchall()

    # -- recovery_flags --
    def flag_raise(self, flag_id, reason, pid):
        self.conn.execute(
            "INSERT INTO recovery_flags (flag_id, reason, raised_at, raised_by_pid)"
            " VALUES (?,?,?,?)", (flag_id, reason, utc_now(), pid))

    def flag_open(self, flag_id):
        row = self.conn.execute(
            "SELECT reason FROM recovery_flags WHERE flag_id = ?"
            " AND cleared_at IS NULL", (flag_id,)).fetchone()
        return row is not None

    # -- 检查点（E1） --
    def checkpoint(self):
        return self.conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()

    def integrity(self):
        return self.conn.execute("PRAGMA integrity_check").fetchone()[0]


# ---------------------------------------------------------------------------
# 模拟 Windows 命名互斥锁（SimMutex）
# 语义（Microsoft Learn《Mutex Objects》+ Old New Thing）：
# - 持有线程终止未释放 → abandoned，只报告给 abandoned 之后第一个等待者
# - 等待者收到 WAIT_ABANDONED 即知共享资源处于未定义状态
# - 锁由取得它的线程拥有，释放须由同一线程完成
# ---------------------------------------------------------------------------
class SimMutex:
    def __init__(self, name):
        self.name = name
        self._lock = threading.Lock()
        self._cond = threading.Condition(self._lock)
        self.owner = None          # (thread_id, owner_label)
        self.abandoned = False     # 本轮 abandoned 是否尚未报告给等待者

    def acquire(self, owner_label, timeout_s=5.0):
        """返回 (wait_result, was_abandoned_reported)。"""
        me = threading.get_ident()
        with self._cond:
            deadline = time.monotonic() + timeout_s
            while True:
                if self.owner is None:
                    if self.abandoned:
                        self.abandoned = False
                        self.owner = (me, owner_label)
                        return WAIT_ABANDONED, True
                    self.owner = (me, owner_label)
                    return WAIT_OBJECT_0, False
                if self.owner[0] == me:
                    return WAIT_OBJECT_0, False
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return WAIT_TIMEOUT, False
                self._cond.wait(timeout=min(remaining, 0.05))

    def release(self, owner_label):
        me = threading.get_ident()
        with self._cond:
            if self.owner is None:
                raise RuntimeError("release of unowned mutex")
            if self.owner[0] != me:
                raise RuntimeError("release by non-owner thread")
            self.owner = None
            self._cond.notify_all()

    def abandon_owner(self):
        """模拟持有线程异常终止未释放：锁进入 abandoned 状态。"""
        with self._cond:
            self.owner = None
            self.abandoned = True
            self._cond.notify_all()


# ---------------------------------------------------------------------------
# 模拟 Windows 进程表（SimProcessTable）+ 存活判断（V2-36）
# 规则（设计书③第五节）：先 WaitForSingleObject(handle, 0) 查句柄等待状态，
# 再读退出码；退出码 259 本身不作存活依据；再核对 PID + 进程创建时间。
# ---------------------------------------------------------------------------
class SimProcess:
    def __init__(self, pid, created, alive=True, exit_code=None):
        self.pid = pid
        self.created = created
        self.alive = alive
        self.exit_code = exit_code  # 进程退出码；本身也可能是 259


class SimProcessTable:
    def __init__(self):
        self._procs = {}

    def add(self, proc):
        self._procs[proc.pid] = proc

    def kill(self, pid, exit_code=0):
        p = self._procs.get(pid)
        if p:
            p.alive = False
            p.exit_code = exit_code

    def wait_for_single_object(self, pid, timeout_ms=0):
        """模拟 WaitForSingleObject(handle, 0)：进程对象已终止即 signaled。"""
        p = self._procs.get(pid)
        if p is None:
            return WAIT_OBJECT_0  # 进程不存在 → 已终止（等价 ERROR_INVALID_PARAMETER 87）
        return WAIT_OBJECT_0 if not p.alive else WAIT_TIMEOUT

    def get_exit_code(self, pid):
        p = self._procs.get(pid)
        if p is None:
            return None
        return STILL_ACTIVE if p.alive else p.exit_code


def liveness_check(table, pid, created):
    """返回 ('alive'|'dead'|'unknown', detail)。
    先查句柄等待状态，再读退出码，最后核对 PID + 创建时间。"""
    p = table._procs.get(pid)
    if p is None:
        return "dead", "process not in table (ERROR_INVALID_PARAMETER 87)"
    if p.created != created:
        return "unknown", "PID reused: created mismatch -> fail-closed"
    wait = table.wait_for_single_object(pid, 0)
    if wait == WAIT_TIMEOUT:
        # 仍在运行；退出码 259 只是辅助核对，不作存活依据
        return "alive", "WAIT_TIMEOUT: still running"
    if wait == WAIT_OBJECT_0:
        return "dead", "WAIT_OBJECT_0: terminated (exit_code=%s, 259 alone is not proof)" % p.exit_code
    return "unknown", "wait returned unexpected value -> fail-closed"


# ---------------------------------------------------------------------------
# 独立于 SQLite 的持久化故障记录接口原型（P6 / V2-37）
# 方案：Windows Event Log 为首选候选（本阶段只做接口原型与失败信号设计，
# 不创建/修改 Event Log 来源）。Linux 模拟用追加式文本日志（fsync 落盘），
# 只能证明“SQLite 损坏时仍有另一条记录路径”，不能当成 Windows 实际验证。
# ---------------------------------------------------------------------------
class AlertSinkError(Exception):
    """独立记录路径本身写失败时的可观察失败信号（不得静默丢弃）。"""


class AlertSink:
    """独立故障记录接口：追加写 + fsync；写失败抛 AlertSinkError。"""

    def __init__(self, path):
        self.path = path

    def record(self, event):
        rec = dict(event)
        rec["recorded_at_utc"] = utc_now()
        line = json.dumps(rec, ensure_ascii=False, sort_keys=True) + "\n"
        try:
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(line)
                f.flush()
                os.fsync(f.fileno())
        except OSError as e:
            raise AlertSinkError("independent alert sink write failed: %s" % e)
        return rec

    def read_all(self):
        if not os.path.exists(self.path):
            return []
        with open(self.path, "r", encoding="utf-8") as f:
            return [json.loads(l) for l in f if l.strip()]


class FailingAlertSink(AlertSink):
    """注入：独立路径本身写失败（模拟磁盘满/权限不足）。"""

    def record(self, event):
        raise AlertSinkError("injected: alert sink unavailable (disk full)")


# ---------------------------------------------------------------------------
# 五步恢复裁定（设计书② §2.5.1）——adjudicate()
# 输入：run_id、步骤状态、产物核对函数；输出：每步裁定（skip/redo/recovery_required）
# ---------------------------------------------------------------------------
def adjudicate(store, run_id, artifact_check):
    """artifact_check(step_id, artifact_hash) -> True/False/None
    （True=产物核对通过；False=不符；None=无法核对）。
    返回 {step_id: (decision, reason)}。"""
    out = {}
    for step_id, status, ahash in store.steps_all(run_id):
        if status == "completed":
            ok = artifact_check(step_id, ahash)
            if ok is True:
                out[step_id] = ("skip", "completed + artifact re-verified")
            elif ok is False:
                out[step_id] = ("recovery_required",
                                "completed but artifact mismatch -> recovery_required")
            else:
                out[step_id] = ("recovery_required",
                                "completed but artifact unverifiable -> recovery_required")
        elif status in ("pending", "running", "failed"):
            # 裁定表（设计书② §2.5.1）：副作用产物可核对的步（如 E2 备份），
            # 产物核对通过即可核对为 completed；不符进 recovery_required；
            # 无法核对的步不得跳过，须按裁定表重做。
            ok = artifact_check(step_id, ahash)
            if ok is True:
                out[step_id] = ("verify-complete",
                                "status=%s but artifact re-verified -> may mark completed" % status)
            elif ok is False:
                out[step_id] = ("recovery_required",
                                "status=%s but artifact mismatch -> recovery_required" % status)
            else:
                out[step_id] = ("redo-or-recovery",
                                "status=%s: must re-check per adjudication table, never skip" % status)
        elif status == "recovery_required":
            out[step_id] = ("recovery_required", "already flagged")
    return out
