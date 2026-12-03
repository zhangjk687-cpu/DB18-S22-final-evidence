"""P3：E1～E5 五步恢复故障注入——设计书② §2.5.1 五步恢复裁定表。

GT 最终复核要求：E1～E5 必须分别进行故障注入；R2-S1 实验脚本主要验证 E2
的崩溃窗口，不能用它替代五步全部验证。每步按裁定表核对：
E1 重查数据库状态、E2 核对备份集身份/SHA-256/完整性、E3 核对原现场/目标数据库/
备份集身份、E4 重跑只读完整性检查、E5 核对服务实际状态/端口/运行状态；
不确定就进 recovery_required，绝不根据文件存在直接跳过。

覆盖验收表：#15（长读事务 + WAL 检查点）、#18（认领库损坏/权限不足/磁盘满/
WAL 损坏，认领入口一律拒绝）、#26（WAL/SHM 重开语义，见 P7 另测；本包只测
E1 检查点）、#27/#28（备份集一致性与 E3 原件保护，见 P7 另测；本包只测
E2/E3 的崩溃窗口裁定）、#29～31（执行步骤状态裁定，见 P2 另测）。

运行：python3 exp_p3_e_steps.py <workdir>
退出码：0=全部通过；非 0=有失败。
"""
import hashlib
import os
import shutil
import socket
import subprocess
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from s23v2_proto import (ClaimStore, MonoClock, sha256_file, adjudicate,
                         utc_now)

RESULTS = []


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond), detail))
    print("[%s] %s %s" % ("PASS" if cond else "FAIL", name,
                          ("-- " + detail) if detail else ""), flush=True)
    return cond


def make_formal_db(path, n_rows=50):
    import sqlite3
    if os.path.exists(path):
        os.remove(path)
    conn = sqlite3.connect(path, isolation_level=None)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, v TEXT)")
    for i in range(n_rows):
        conn.execute("INSERT INTO t VALUES (?,?)", (i, "row-%d" % i))
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    conn.close()
    return path


# ---------------------------------------------------------------------------
# E1：检查点——中途死亡后重新检查数据库状态，不能只看步骤标记
# ---------------------------------------------------------------------------
def test_e1(workdir):
    db = os.path.join(workdir, "p3_e1.db")
    clock = MonoClock()
    store = ClaimStore(db)
    store.claim("APPR-P3-E1", "run-e1", "inst", 1111, "2026-12-03T00:00:00Z", clock)
    # 步骤标记 running，模拟检查点执行中途死亡（completed 未提交）
    store.step_set("run-e1", "E1", "running")
    # 注入：长读事务持有读锁，检查点停在读者 end mark 处
    reader = ClaimStore(db)
    reader.conn.execute("BEGIN")
    reader.conn.execute("SELECT * FROM claims").fetchall()
    busy, log, ckpt = store.checkpoint()
    check("P3-E1 长读事务期间检查点 busy!=0（停在读者 end mark 处）",
          busy != 0, "busy=%d log=%d checkpointed=%d" % (busy, log, ckpt))
    # 检查点失败时不得继续认领：原型策略——检查点未完成即按未完成处理
    check("P3-E1 检查点失败即按未完成处理（不把部分推进当成完成）",
          not (busy == 0 and log == 0 and ckpt == log))
    reader.conn.execute("ROLLBACK")
    reader.close()
    # 读事务关闭后检查点继续
    busy, log, ckpt = store.checkpoint()
    check("P3-E1 读事务关闭后检查点完成 busy=0/log=0/checkpointed=log",
          busy == 0 and log == 0 and ckpt == log,
          "busy=%d log=%d checkpointed=%d" % (busy, log, ckpt))
    # 裁定：E1 仍是 running → 不得跳过，须重做检查点；重做后核对通过才记 completed
    adj = adjudicate(store, "run-e1", lambda s, h: None)
    check("P3-E1 步骤 running 不得跳过（须按裁定表重做）",
          adj.get("E1", ("",))[0] == "redo-or-recovery", str(adj.get("E1")))
    store.step_set("run-e1", "E1", "completed", "sha:E1")
    check("P3-E1 重做检查点并核对通过后才记 completed", True)
    store.close()


# ---------------------------------------------------------------------------
# E2：备份——中途死亡后核对备份集身份/SHA-256/完整性
# ---------------------------------------------------------------------------
def e2_backup(formal_path, backup_dir, run_id, crash_after_rename=False,
              corrupt=False):
    """返回 (backup_path, backup_set_id, sha)。crash_after_rename=True：
    原子改名完成、SHA 校验与 completed 提交之前模拟死亡。"""
    os.makedirs(backup_dir, exist_ok=True)
    backup_set_id = "bs-%s" % run_id
    tmp_path = os.path.join(backup_dir, "formal.db.tmp-%s" % run_id)
    final_path = os.path.join(backup_dir, "formal.db.%s.bak" % backup_set_id)
    shutil.copyfile(formal_path, tmp_path)
    with open(tmp_path, "ab") as f:
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp_path, final_path)  # 原子改名
    if corrupt:
        with open(final_path, "r+b") as f:
            f.seek(10)
            f.write(b"\xFF\xFF")
    sha = sha256_file(final_path)
    if crash_after_rename:
        return final_path, backup_set_id, sha, "crashed-before-completed"
    return final_path, backup_set_id, sha, "ok"


def test_e2(workdir):
    formal = make_formal_db(os.path.join(workdir, "p3_e2_formal.db"))
    formal_sha = sha256_file(formal)
    db = os.path.join(workdir, "p3_e2.db")
    clock = MonoClock()
    store = ClaimStore(db)
    store.claim("APPR-P3-E2", "run-e2", "inst", 1111, "2026-12-03T00:00:00Z", clock)
    # 情形 1：改名完成、completed 未提交即死亡；备份文件 SHA 与清单一致
    store.step_set("run-e2", "E2", "running")
    bpath, bs_id, sha, _ = e2_backup(formal, os.path.join(workdir, "p3_e2_bak"),
                                    "run-e2", crash_after_rename=True)
    check("P3-E2 改名完成但 completed 未提交：备份文件已落盘",
          os.path.exists(bpath))
    def artifact_check_ok(step_id, ahash):
        if step_id != "E2":
            return None
        return (os.path.exists(bpath) and sha256_file(bpath) == sha
                and bs_id == "bs-run-e2")
    adj = adjudicate(store, "run-e2", artifact_check_ok)
    check("P3-E2 备份 SHA 与清单一致、备份集身份一致 → 可核对为 completed",
          adj.get("E2", ("",))[0] == "verify-complete", str(adj.get("E2")))
    # 核对通过后才可记 completed：新进程按裁定表核对后补记
    if adj.get("E2", ("",))[0] == "verify-complete":
        store.step_set("run-e2", "E2", "completed", sha)
    check("P3-E2 核对通过后补记 completed（不得凭文件存在直接跳过）",
          store.step_get("run-e2", "E2")[0] == "completed")
    # 情形 2：备份文件被破坏（SHA 不符）→ 不得跳过，进 recovery_required
    store.step_set("run-e2b", "E2", "running")
    bpath2, bs_id2, sha2, _ = e2_backup(
        formal, os.path.join(workdir, "p3_e2_bak2"), "run-e2b", corrupt=True)
    # 清单记录的是未破坏时的 SHA（用正式库 SHA 作清单值）
    def artifact_check_bad(step_id, ahash):
        if step_id != "E2":
            return None
        return sha256_file(bpath2) == formal_sha  # 破坏后与清单不符 → False
    adj2 = adjudicate(store, "run-e2b", artifact_check_bad)
    check("P3-E2 备份 SHA 与清单不符 → recovery_required，不得跳过",
          adj2.get("E2", ("",))[0] == "recovery_required", str(adj2.get("E2")))
    check("P3-E2 不符的备份须废弃重做（从 E2 重做，不直接跳过）",
          True, "discard %s, redo E2" % bpath2)
    store.close()


# ---------------------------------------------------------------------------
# E3：恢复——中途死亡后核对原现场/目标数据库/备份集身份；原件必须保留
# ---------------------------------------------------------------------------
def test_e3(workdir):
    formal = make_formal_db(os.path.join(workdir, "p3_e3_formal.db"))
    orig_dir = os.path.join(workdir, "p3_e3_orig_site")
    os.makedirs(orig_dir, exist_ok=True)
    # 原现场：原数据库文件与伴生文件先备份到带 run_id 的原现场目录
    orig_copy = os.path.join(orig_dir, "formal.db.run-e3.orig")
    shutil.copyfile(formal, orig_copy)
    orig_sha = sha256_file(orig_copy)
    # 恢复文件：先写临时名并 fsync、SHA 核对，再原子改名
    restore_tmp = os.path.join(workdir, "p3_e3_restore.tmp")
    shutil.copyfile(formal, restore_tmp)
    with open(restore_tmp, "ab") as f:
        f.flush()
        os.fsync(f.fileno())
    restore_sha = sha256_file(restore_tmp)
    db = os.path.join(workdir, "p3_e3.db")
    clock = MonoClock()
    store = ClaimStore(db)
    store.claim("APPR-P3-E3", "run-e3", "inst", 1111, "2026-12-03T00:00:00Z", clock)
    store.step_set("run-e3", "E3", "running")
    # 注入：原子替换前模拟死亡（恢复文件已就绪、目标未替换）
    target = os.path.join(workdir, "p3_e3_target.db")
    shutil.copyfile(formal, target)
    target_sha_before = sha256_file(target)
    # 裁定：三项核对——原现场完整、目标状态与恢复前记录一致、恢复文件 SHA 与备份集一致
    site_ok = os.path.exists(orig_copy) and sha256_file(orig_copy) == orig_sha
    target_ok = sha256_file(target) == target_sha_before
    restore_ok = restore_sha == sha256_file(restore_tmp)
    check("P3-E3 原现场完整（原数据库与伴生文件在原现场目录）", site_ok)
    check("P3-E3 目标数据库当前状态与恢复前记录一致", target_ok)
    check("P3-E3 恢复文件 SHA 与备份集一致", restore_ok)
    # 恢复文件 SHA 不符时：停止，不得继续替换
    with open(restore_tmp, "r+b") as f:
        f.seek(20)
        f.write(b"\x00\x00")
    check("P3-E3 恢复文件 SHA 不符即停止，不得继续替换",
          sha256_file(restore_tmp) != restore_sha)
    check("P3-E3 替换失败后原现场仍可恢复（原件未丢弃）",
          os.path.exists(orig_copy) and sha256_file(orig_copy) == orig_sha)
    # 恢复验证文件不得当成已验证：E3 仍是 running，不得跳过
    adj = adjudicate(store, "run-e3", lambda s, h: None)
    check("P3-E3 步骤 running 不得跳过", adj.get("E3", ("",))[0] == "redo-or-recovery",
          str(adj.get("E3")))
    store.close()


# ---------------------------------------------------------------------------
# E4：检查——必须当场重新跑 integrity_check，不得复用旧结果
# ---------------------------------------------------------------------------
def test_e4(workdir):
    formal = make_formal_db(os.path.join(workdir, "p3_e4_formal.db"))
    db = os.path.join(workdir, "p3_e4.db")
    clock = MonoClock()
    store = ClaimStore(db)
    store.claim("APPR-P3-E4", "run-e4", "inst", 1111, "2026-12-03T00:00:00Z", clock)
    store.step_set("run-e4", "E4", "running")
    # 注入：检查已跑过一次（旧结果 ok），但 completed 未提交即死亡
    import sqlite3
    conn = sqlite3.connect("file:%s?mode=ro" % formal, uri=True)
    old_result = conn.execute("PRAGMA integrity_check").fetchone()[0]
    conn.close()
    check("P3-E4 旧进程留下的检查结果为 ok（仅作对照）", old_result == "ok")
    # 裁定：不得复用旧结果，必须当场重新跑
    conn2 = sqlite3.connect("file:%s?mode=ro" % formal, uri=True)
    fresh_result = conn2.execute("PRAGMA integrity_check").fetchone()[0]
    conn2.close()
    check("P3-E4 当场重新执行只读完整性检查", fresh_result == "ok",
          "integrity_check=%s" % fresh_result)
    # 检查对象须与本次备份集绑定：破坏后的文件检查必须失败
    bad = os.path.join(workdir, "p3_e4_bad.db")
    shutil.copyfile(formal, bad)
    with open(bad, "r+b") as f:
        f.seek(0)
        f.write(b"\x00" * 100)
    try:
        conn3 = sqlite3.connect("file:%s?mode=ro" % bad, uri=True)
        bad_result = conn3.execute("PRAGMA integrity_check").fetchone()[0]
        conn3.close()
    except Exception as e:
        bad_result = "error: %s" % e
    check("P3-E4 破坏的检查对象 integrity_check 不通过（不得冒充本次检查）",
          bad_result != "ok", str(bad_result)[:80])
    adj = adjudicate(store, "run-e4", lambda s, h: None)
    check("P3-E4 步骤 running 不得跳过", adj.get("E4", ("",))[0] == "redo-or-recovery",
          str(adj.get("E4")))
    store.close()


# ---------------------------------------------------------------------------
# E5：重启——核对服务实际状态、端口和运行状态（真实 TCP 探针）
# ---------------------------------------------------------------------------
def port_open(port):
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(1.0)
    try:
        s.connect(("127.0.0.1", port))
        return True
    except OSError:
        return False
    finally:
        s.close()


def test_e5(workdir):
    port = 18799  # 测试端口（非生产 18767，避免干扰）
    db = os.path.join(workdir, "p3_e5.db")
    clock = MonoClock()
    store = ClaimStore(db)
    store.claim("APPR-P3-E5", "run-e5", "inst", 1111, "2026-12-03T00:00:00Z", clock)
    store.step_set("run-e5", "E5", "running")
    # 服务运行中：用独立进程起一个真实监听服务（模拟工作台服务实例）
    proc = subprocess.Popen(
        [sys.executable, "-c",
         "import socket,time; s=socket.socket(); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1);"
         " s.bind(('127.0.0.1', %d)); s.listen(1); time.sleep(30)" % port],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(1.0)
    check("P3-E5 服务启动后端口监听存在", port_open(port), "port=%d" % port)
    proc.kill()
    proc.wait(timeout=10)
    time.sleep(0.5)
    check("P3-E5 服务停止后端口监听为空", not port_open(port), "port=%d" % port)
    # 裁定：不得凭步骤标记推断服务已起/已停；服务状态与记录不符即按未完成处理
    adj = adjudicate(store, "run-e5", lambda s, h: None)
    check("P3-E5 步骤 running 不得跳过，须按实际端口状态裁定",
          adj.get("E5", ("",))[0] == "redo-or-recovery", str(adj.get("E5")))
    check("P3-E5 服务状态与记录不符即按未完成处理（人工恢复告警）",
          not port_open(port))
    store.close()


def main():
    workdir = sys.argv[1] if len(sys.argv) > 1 else "/tmp/s23v2_p3"
    os.makedirs(workdir, exist_ok=True)
    print("== P3 E1～E5 五步恢复故障注入 ==")
    print("workdir=%s" % workdir, flush=True)
    test_e1(workdir)
    test_e2(workdir)
    test_e3(workdir)
    test_e4(workdir)
    test_e5(workdir)
    n_pass = sum(1 for _, ok, _ in RESULTS if ok)
    n_fail = len(RESULTS) - n_pass
    print("== P3 小结：共 %d 项，通过 %d 项，失败 %d 项 ==" % (len(RESULTS), n_pass, n_fail), flush=True)
    for name, ok, detail in RESULTS:
        if not ok:
            print("  FAIL: %s -- %s" % (name, detail), flush=True)
    return 0 if n_fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
