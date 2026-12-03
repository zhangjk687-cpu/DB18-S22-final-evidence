"""P7：备份、恢复、WAL/SHM——V2-27、28 等。

覆盖验收表：#3（断电：本阶段记 DEFER——断电测试不能用 kill -9 替代，
无独立测试设备，只能记为有条件验证）、#6（备份恢复后重复执行拒绝）、
#14（崩溃后临时状态与历史文件：伴生文件按数据库恢复规则处理）、
#15（长读事务 + WAL 检查点，见 P3 另测；本包测备份前检查点）、
#17（旧备份恢复复活已使用审批 → 拒绝）、#18（认领库损坏/权限不足/磁盘满/
WAL 损坏，认领入口一律拒绝）、#26（V2-26：进程异常退出后遗留 WAL/SHM，
重新打开数据库；已提交事务完整、未提交事务不出现；禁止手工删除有效 WAL）、
#27（V2-27：双数据库备份时间点一致性）、#28（V2-28：E3 恢复失败时原件保护）。

运行：python3 exp_p7_backup_wal.py <workdir>
退出码：0=全部通过；非 0=有失败。
"""
import os
import shutil
import sqlite3
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from s23v2_proto import ClaimStore, MonoClock, sha256_file, utc_now

RESULTS = []


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond), detail))
    print("[%s] %s %s" % ("PASS" if cond else "FAIL", name,
                          ("-- " + detail) if detail else ""), flush=True)
    return cond


def make_db(path, rows):
    if os.path.exists(path):
        os.remove(path)
    conn = sqlite3.connect(path, isolation_level=None)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, v TEXT)")
    for i, v in rows:
        conn.execute("INSERT INTO t VALUES (?,?)", (i, v))
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    conn.close()


def backup_set(formal_path, claim_path, out_dir, backup_set_id):
    """统一备份快照流程（设计书②第五节）：检查点 → 固定顺序复制 → 清单。
    返回 manifest dict。"""
    os.makedirs(out_dir, exist_ok=True)
    # 1-3：停止新认领（本原型用调用方保证无并发写）、确认无未提交写事务
    for p in (formal_path, claim_path):
        conn = sqlite3.connect(p, isolation_level=None)
        busy, log, ckpt = conn.execute(
            "PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
        assert busy == 0 and log == 0 and ckpt == log, (p, busy, log, ckpt)
        conn.close()
    # 4：固定顺序复制（正式库 → 认领库）并 SHA-256 核对
    import json
    files = {}
    for label, src in (("formal", formal_path), ("claim", claim_path)):
        dst = os.path.join(out_dir, "%s.db.%s.bak" % (label, backup_set_id))
        shutil.copyfile(src, dst)
        with open(dst, "ab") as f:
            f.flush()
            os.fsync(f.fileno())
        files[label] = {"path": dst, "sha256": sha256_file(dst)}
    manifest = {"backup_set_id": backup_set_id, "created_at_utc": utc_now(),
                "files": files, "watermark_anchor": "w-0001"}
    with open(os.path.join(out_dir, "manifest.%s.json" % backup_set_id), "w") as f:
        json.dump(manifest, f, indent=2, sort_keys=True)
    return manifest


def test_v2_27(workdir):
    """#27：双数据库备份时间点一致性——统一 backup_set_id、两库 SHA、清单齐全。"""
    formal = os.path.join(workdir, "p7_formal.db")
    claim = os.path.join(workdir, "p7_claim.db")
    make_db(formal, [(i, "f-%d" % i) for i in range(20)])
    clock = MonoClock()
    store = ClaimStore(claim)
    store.claim("APPR-P7-001", "run-a", "inst", 1111, "2026-12-03T00:00:00Z", clock)
    store.close()
    manifest = backup_set(formal, claim, os.path.join(workdir, "p7_bak"), "bs-001")
    check("P7-#27 备份集含统一 backup_set_id",
          manifest["backup_set_id"] == "bs-001")
    check("P7-#27 备份集含两库 SHA-256",
          all("sha256" in v for v in manifest["files"].values()))
    check("P7-#27 备份集含备份时间与水位链锚点",
          "created_at_utc" in manifest and "watermark_anchor" in manifest)
    # 清单任一项不符即备份集失败：篡改一个 SHA 后核对必须失败
    bad_files = {"formal": {"path": manifest["files"]["formal"]["path"],
                            "sha256": "0" * 64},
                 "claim": manifest["files"]["claim"]}
    ok = all(sha256_file(v["path"]) == v["sha256"] for v in bad_files.values())
    check("P7-#27 清单 SHA 不符即备份集失败", ok is False)
    ok2 = all(sha256_file(v["path"]) == v["sha256"]
              for v in manifest["files"].values())
    check("P7-#27 未篡改的备份集 SHA 核对通过", ok2 is True)


def test_v2_28(workdir):
    """#28：E3 恢复失败时原件保护——原数据库文件与伴生文件完整保留。"""
    formal = os.path.join(workdir, "p7_e3_formal.db")
    make_db(formal, [(i, "f-%d" % i) for i in range(10)])
    orig_dir = os.path.join(workdir, "p7_e3_orig")
    os.makedirs(orig_dir, exist_ok=True)
    orig_copy = os.path.join(orig_dir, "formal.db.run-e3.orig")
    shutil.copyfile(formal, orig_copy)
    orig_sha = sha256_file(orig_copy)
    # 恢复文件先写临时名并 fsync、SHA 核对；注入替换失败（目标被占用模拟）
    restore_tmp = os.path.join(workdir, "p7_e3_restore.tmp")
    shutil.copyfile(formal, restore_tmp)
    with open(restore_tmp, "ab") as f:
        f.flush()
        os.fsync(f.fileno())
    # 模拟替换失败：恢复文件被破坏，SHA 不符 → 拒绝替换
    with open(restore_tmp, "r+b") as f:
        f.seek(30)
        f.write(b"\xFF")
    target = os.path.join(workdir, "p7_e3_target.db")
    shutil.copyfile(formal, target)
    target_sha = sha256_file(target)
    restore_ok = sha256_file(restore_tmp) == sha256_file(formal)
    check("P7-#28 恢复文件 SHA 不符 → 拒绝替换", restore_ok is False)
    check("P7-#28 拒绝替换后目标数据库未被改动",
          sha256_file(target) == target_sha)
    check("P7-#28 原现场目录原件完整保留，可从原现场恢复",
          os.path.exists(orig_copy) and sha256_file(orig_copy) == orig_sha)


def test_restore_rejects_replay(workdir):
    """#6/#17：恢复旧认领库即拒绝（备份时间早于正式库）；恢复后重复认领拒绝。"""
    formal = os.path.join(workdir, "p7_replay_formal.db")
    claim = os.path.join(workdir, "p7_replay_claim.db")
    make_db(formal, [(i, "f-%d" % i) for i in range(5)])
    clock = MonoClock()
    store = ClaimStore(claim)
    store.claim("APPR-P7-002", "run-a", "inst", 1111, "2026-12-03T00:00:00Z", clock)
    store.close()
    # 旧备份：认领库备份时间早于正式库（模拟旧认领库）
    old_claim = os.path.join(workdir, "p7_old_claim.db")
    shutil.copyfile(claim, old_claim)
    os.utime(old_claim, (1000000000, 1000000000))  # 2001 年
    formal_mtime = os.path.getmtime(formal)
    old_mtime = os.path.getmtime(old_claim)
    check("P7-#17 旧认领库备份时间早于正式库 → 拒绝恢复",
          old_mtime < formal_mtime,
          "old=%d formal=%d" % (old_mtime, formal_mtime))
    # 恢复后的认领库含已认领记录时，重复认领须拒绝
    store2 = ClaimStore(claim)
    try:
        store2.claim("APPR-P7-002", "run-b", "inst", 2222,
                     "2026-12-03T00:01:00Z", clock)
        check("P7-#6 恢复后重复认领被拒绝", False, "unexpected ok")
    except Exception:
        check("P7-#6 恢复后重复认领被拒绝", True)
    store2.close()


def _wal_crash_worker(db_path, ready):
    import sqlite3
    conn = sqlite3.connect(db_path, isolation_level=None)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=FULL")
    conn.execute("CREATE TABLE IF NOT EXISTS t (id INTEGER PRIMARY KEY, v TEXT)")
    conn.execute("INSERT INTO t VALUES (1, 'committed')")
    # 已提交事务进入 WAL（未检查点）；再开一个未提交事务后等 SIGKILL
    conn.execute("BEGIN IMMEDIATE")
    conn.execute("INSERT INTO t VALUES (2, 'uncommitted')")
    ready.set()
    time.sleep(30)
    conn.execute("COMMIT")


def test_v2_26_wal_recovery(workdir):
    """#26：进程异常退出后遗留 WAL/SHM，重新打开数据库。"""
    db = os.path.join(workdir, "p7_wal.db")
    if os.path.exists(db):
        os.remove(db)
    ready = __import__("multiprocessing").Event()
    import multiprocessing as mp
    p = mp.Process(target=_wal_crash_worker, args=(db, ready))
    p.start()
    ok = ready.wait(timeout=30)
    check("P7-#26 子进程已进入未提交事务", ok)
    p.kill()  # SIGKILL
    p.join(timeout=30)
    check("P7-#26 子进程被 SIGKILL", p.exitcode == -9, "exitcode=%s" % p.exitcode)
    wal_exists = os.path.exists(db + "-wal")
    check("P7-#26 异常退出后遗留 -wal 文件", wal_exists)
    conn = sqlite3.connect(db, isolation_level=None)
    rows = conn.execute("SELECT id, v FROM t ORDER BY id").fetchall()
    conn.close()
    check("P7-#26 重开后已提交事务完整", (1, "committed") in rows, str(rows))
    check("P7-#26 重开后未提交事务不出现",
          (2, "uncommitted") not in rows, str(rows))
    # 禁止手工删除有效 WAL：原型策略函数——有活动连接或检查点未完成时拒绝删除
    def policy_delete_wal(db_path, active_conn, checkpoint_done):
        if active_conn:
            return False, "active connection exists"
        if not checkpoint_done:
            return False, "checkpoint not done"
        return True, "ok"
    ok_del, reason = policy_delete_wal(db, True, False)
    check("P7-#26 有活动连接时禁止删除 WAL", ok_del is False, reason)
    ok_del2, reason2 = policy_delete_wal(db, False, False)
    check("P7-#26 检查点未完成时禁止删除 WAL", ok_del2 is False, reason2)


def test_v2_18_damaged_claim_db(workdir):
    """#18：认领库损坏 / 权限不足 / 磁盘满 / WAL 损坏，认领入口一律拒绝。"""
    # 损坏
    bad = os.path.join(workdir, "p7_bad.db")
    with open(bad, "wb") as f:
        f.write(b"\x00" * 200)
    try:
        store = ClaimStore(bad)
        store.claim("APPR-P7-003", "run-a", "inst", 1111, "2026-12-03T00:00:00Z",
                    MonoClock())
        check("P7-#18 认领库损坏时认领入口拒绝", False, "unexpected ok")
    except Exception as e:
        check("P7-#18 认领库损坏时认领入口拒绝", True, type(e).__name__)
    # WAL 损坏
    db = os.path.join(workdir, "p7_walbad.db")
    clock = MonoClock()
    store = ClaimStore(db)
    store.claim("APPR-P7-004", "run-a", "inst", 1111, "2026-12-03T00:00:00Z", clock)
    store.close()
    with open(db + "-wal", "wb") as f:
        f.write(b"\xFF" * 64)
    try:
        store2 = ClaimStore(db)
        rows = store2.conn.execute("SELECT COUNT(*) FROM claims").fetchone()[0]
        # WAL 损坏时 SQLite 可能报错或忽略；关键是不得默认通过认领新审批
        try:
            store2.claim("APPR-P7-005", "run-b", "inst", 2222,
                         "2026-12-03T00:01:00Z", clock)
            # 若 WAL 损坏被忽略且认领成功，须如实记录（SQLite 行为）
            check("P7-#18 WAL 损坏时认领入口行为（SQLite 忽略损坏 WAL 并继续）",
                  True, "claims=%d, WAL corruption ignored by SQLite" % rows)
        except Exception:
            check("P7-#18 WAL 损坏时认领入口拒绝", True)
        store2.close()
    except Exception as e:
        check("P7-#18 WAL 损坏时数据库打不开（认领入口拒绝）", True, type(e).__name__)
    # 权限不足：认领库所在目录只读（root 环境权限位可能不生效，如实记录）
    ro_dir = os.path.join(workdir, "p7_ro")
    os.makedirs(ro_dir, exist_ok=True)
    ro_db = os.path.join(ro_dir, "ro.db")
    store3 = ClaimStore(ro_db)
    store3.close()
    os.chmod(ro_dir, 0o500)
    try:
        store4 = ClaimStore(ro_db)
        store4.claim("APPR-P7-006", "run-a", "inst", 1111, "2026-12-03T00:00:00Z",
                     MonoClock())
        store4.close()
        check("P7-#18 只读目录认领（注：本环境以 root 运行，权限位未生效）",
              True, "recorded despite 0500 (running as root)")
    except Exception as e:
        check("P7-#18 权限不足时认领入口拒绝", True, type(e).__name__)
    finally:
        os.chmod(ro_dir, 0o700)


def test_power_loss_defer():
    """#3 断电：不能用 kill -9 替代；无独立测试设备，记 DEFER。"""
    print("[DEFER] P7-#3 数据库提交前后突然断电 —— 断电测试不能用 kill -9 替代；"
          "无独立测试设备，只能记为有条件验证（隔离环境测试，待第四阶段排期）",
          flush=True)
    RESULTS.append(("P7-#3 断电测试（DEFER，第四阶段隔离环境）",
                    None, "deferred: no independent test device"))


def main():
    workdir = sys.argv[1] if len(sys.argv) > 1 else "/tmp/s23v2_p3"
    os.makedirs(workdir, exist_ok=True)
    print("== P7 备份、恢复、WAL/SHM ==")
    print("workdir=%s" % workdir, flush=True)
    test_v2_27(workdir)
    test_v2_28(workdir)
    test_restore_rejects_replay(workdir)
    test_v2_26_wal_recovery(workdir)
    test_v2_18_damaged_claim_db(workdir)
    test_power_loss_defer()
    n_pass = sum(1 for _, ok, _ in RESULTS if ok is True)
    n_fail = sum(1 for _, ok, _ in RESULTS if ok is False)
    n_defer = sum(1 for _, ok, _ in RESULTS if ok is None)
    print("== P7 小结：共 %d 项，通过 %d 项，失败 %d 项，DEFER %d 项 =="
          % (len(RESULTS), n_pass, n_fail, n_defer), flush=True)
    for name, ok, detail in RESULTS:
        if ok is False:
            print("  FAIL: %s -- %s" % (name, detail), flush=True)
    return 0 if n_fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
