"""实验1：8 进程并发认领同一 approval_id（BEGIN IMMEDIATE + PRIMARY KEY）。
环境：Linux，本机 Python sqlite3。"""
import os, sqlite3, sys, multiprocessing as mp

DB = "/tmp/s23v2_sqlite_exp/race.db"
APPROVAL = "E-APPROVAL-TEST-001"

def worker(i, q):
    try:
        conn = sqlite3.connect(DB, timeout=30.0, isolation_level=None)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=30000")
        try:
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute("SELECT approval_id FROM claims WHERE approval_id=?", (APPROVAL,)).fetchone()
                if row is not None:
                    raise Exception("already-claimed")
                conn.execute("INSERT INTO claims (approval_id, run_id, instance, claimant_pid, claimed_at, fencing) VALUES (?,?,?,?,?,?)",
                             (APPROVAL, "RUN-%d" % i, "INST", os.getpid(), "2026-12-03T00:00:00+08:00", 1))
                conn.execute("INSERT OR IGNORE INTO consumed (approval_id) VALUES (?)", (APPROVAL,))
                conn.execute("COMMIT")
                q.put(("claimed", i))
            except BaseException:
                try: conn.execute("ROLLBACK")
                except sqlite3.Error: pass
                raise
        except Exception as e:
            q.put(("refused", i, str(e)))
        finally:
            conn.close()
    except Exception as e:
        q.put(("error", i, repr(e)))

if __name__ == "__main__":
    if os.path.exists(DB): os.remove(DB)
    for suf in ("-wal", "-shm"):
        if os.path.exists(DB + suf): os.remove(DB + suf)
    seed = sqlite3.connect(DB, timeout=30.0, isolation_level=None)
    seed.execute("PRAGMA journal_mode=WAL")
    seed.execute("CREATE TABLE IF NOT EXISTS claims (approval_id TEXT PRIMARY KEY, run_id TEXT NOT NULL, instance TEXT NOT NULL, claimant_pid INTEGER NOT NULL, claimed_at TEXT NOT NULL, fencing INTEGER NOT NULL)")
    seed.execute("CREATE TABLE IF NOT EXISTS consumed (approval_id TEXT PRIMARY KEY)")
    seed.close()
    print("journal_mode check:", sqlite3.connect(DB).execute("PRAGMA journal_mode").fetchone())
    q = mp.Queue()
    procs = [mp.Process(target=worker, args=(i, q)) for i in range(1, 9)]
    for p in procs: p.start()
    for p in procs: p.join(timeout=30)
    outs = [q.get(timeout=10) for _ in range(8)]
    claimed = [o for o in outs if o[0] == "claimed"]
    refused = [o for o in outs if o[0] == "refused"]
    errors = [o for o in outs if o[0] == "error"]
    print("claimed:", claimed, "refused:", len(refused), "errors:", errors)
    chk = sqlite3.connect(DB)
    print("claims rows:", chk.execute("SELECT approval_id, run_id FROM claims").fetchall())
    print("consumed rows:", chk.execute("SELECT approval_id FROM consumed").fetchall())
    chk.close()
